# SPDX-License-Identifier: AGPL-3.0-or-later
"""API for the job-search data. Every route here needs the app to be unlocked."""

from __future__ import annotations

import base64
import binascii
import json
import time
import webbrowser

from fastapi import Body, FastAPI, HTTPException

from . import cv_build, cv_review, desktop, diagnostics, export, fit, imports, letters, mail, mock, people, prep, restore, sources, wellbeing, leads, prefs, store
from .routes_ai import add_ai_routes

REPO = "https://github.com/jobopportunitybuildersystem/jobs"
PROJECT_LINKS = {
    "sponsors": "https://github.com/sponsors/jobopportunitybuildersystem",
    "kofi": "https://ko-fi.com/jobsapp",
    "repo": REPO,
    "issues": REPO + "/issues/new/choose",
}


def add_data_routes(app: FastAPI, core) -> None:
    def db():
        if not core.unlocked:
            raise HTTPException(423, "The app is locked.")
        return core.db

    def run(fn, *args, **kwargs):
        """Calls a store function and turns its errors into HTTP answers."""
        try:
            return fn(*args, **kwargs)
        except store.StoreError as exc:
            raise HTTPException(400, str(exc)) from None
        except KeyError:
            raise HTTPException(404, "Not found.") from None

    # -- language and window mode, also before login (not secret: see prefs.py) ----

    @app.get("/api/prefs")
    def get_prefs():
        return prefs.read(core.folder)

    @app.put("/api/prefs")
    def put_prefs(body: dict = Body(...)):
        changes = {k: body[k] for k in ("language", "window", "lettering", "text_size") if k in body}
        before = prefs.read(core.folder)
        try:
            now = prefs.write(core.folder, changes)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        if "language" in changes and core.unlocked:
            store.put_settings(core.db, {"language": now["language"]})
            store.localise_default_goals(core.db, now["language"])
        if now["window"] != before["window"]:
            prefs.announce_window(now["window"])
        return now

    # -- settings and profile ------------------------------------------------------

    @app.get("/api/settings")
    def get_settings():
        return store.get_settings(db())

    @app.put("/api/settings")
    def put_settings(body: dict = Body(...)):
        return run(store.put_settings, db(), body)

    @app.get("/api/profile")
    def get_profile():
        return store.get_profile(db())

    @app.put("/api/profile")
    def put_profile(body: dict = Body(...)):
        return run(store.put_profile, db(), body)

    # -- applications and their history ------------------------------------------

    @app.get("/api/applications")
    def list_applications(stage: str | None = None):
        return run(store.list_applications, db(), stage)

    @app.post("/api/applications")
    def create_application(body: dict = Body(...)):
        return run(store.create_application, db(), body, body.get("stage", "lead"), body.get("day"))

    @app.get("/api/applications/{app_id}")
    def get_application(app_id: int):
        return run(store.get_application, db(), app_id)

    @app.patch("/api/applications/{app_id}")
    def update_application(app_id: int, body: dict = Body(...)):
        return run(store.update_application, db(), app_id, body)

    @app.delete("/api/applications/{app_id}")
    def delete_application(app_id: int):
        run(store.delete_application, db(), app_id)
        return {"deleted": app_id}

    @app.post("/api/applications/{app_id}/stage")
    def set_stage(app_id: int, body: dict = Body(...)):
        """The job after the move, with "undo": what puts it back (for the Undo button)."""
        job, undo = run(store.move, db(), app_id, body.get("stage"), body.get("day"), body.get("close_reason", ""))
        return {**job, "undo": undo}

    @app.post("/api/applications/undo-moves")
    def undo_moves(body: dict = Body(...)):
        return {"undone": run(store.undo_moves, db(), body.get("moves"))}

    @app.post("/api/applications/close-silent")
    def close_silent(body: dict = Body(...)):
        """Closes at once the jobs with no reply for a long time (Home lists them)."""
        undo = run(store.close_silent, db(), body.get("ids"))
        return {"closed": len(undo), "undo": undo}

    @app.patch("/api/events/{event_id}")
    def update_event(event_id: int, body: dict = Body(...)):
        return run(store.update_event, db(), event_id, body.get("day"))

    @app.delete("/api/events/{event_id}")
    def delete_event(event_id: int):
        return run(store.delete_event, db(), event_id)

    # -- dashboard -----------------------------------------------------------------

    @app.get("/api/dashboard")
    def dashboard(period: str = "weeks"):
        d = db()
        out = run(store.dashboard, d, period)
        # Your call: the user's dealbreakers each new job hits ("skip?"), by code.
        from .ai import service as ai_service
        profile, rules = store.get_profile(d), store.get_settings(d)["dealbreakers"]
        years = fit.user_years(profile)
        cv_text = d.get("cv.text") or ""
        for a in out["your_call"]:
            full = store.get_application(d, a["id"])
            row = ai_service.ad_read_for(d, a["id"])
            a["skip"] = fit.dealbreaker_hits(fit.job_facts(full, row), profile, rules, years)
            a["fit"] = fit.check(profile, cv_text, full, row, rules)["verdict"]["level"] if row else None
            a["source"] = full.get("source", "")
        # Emails that need a look: replies acted on (Undo), suggestions, unclear ones, ones with no job.
        apps = {a["id"]: a for a in store.list_applications(d)}
        out["emails"] = [dict(e, company=(apps.get(e["application_id"]) or {}).get("company", ""),
                              role=(apps.get(e["application_id"]) or {}).get("role", ""),
                              proposal=mail.proposal(d, e) if e["application_id"] and not e["action"] else None)
                         for e in mail.listing(d, only_new=True)
                         if not (e["kind"] in ("received", "other") and e["application_id"])][:20]
        last = d.get("mail.last_sync") or ""
        out["mail"] = {"set_up": mail.account(d) is not None, "last": last}
        out["sources_due"] = sources.due(d)
        out["wellbeing"] = wellbeing.today(d)
        out["review_due"] = wellbeing.review_due(d)
        if (out["wellbeing"]["notify"] or {}).get("digest"):
            import threading
            threading.Thread(target=lambda: _quiet(wellbeing.send_digest, d), daemon=True).start()
        return out

    @app.get("/api/stats")
    def stats(period: str = "weeks", count: int = 8):
        if not 1 <= count <= 104:
            raise HTTPException(400, "count: use 1 to 104.")
        return run(store.stats, db(), period, count)

    # -- goals and own dates ---------------------------------------------------------

    @app.get("/api/goals")
    def list_goals():
        return store.list_goals(db())

    @app.post("/api/goals")
    def create_goal(body: dict = Body(...)):
        return run(store.create_goal, db(), body)

    @app.patch("/api/goals/{goal_id}")
    def update_goal(goal_id: int, body: dict = Body(...)):
        return run(store.update_goal, db(), goal_id, body)

    @app.delete("/api/goals/{goal_id}")
    def delete_goal(goal_id: int):
        run(store.delete_goal, db(), goal_id)
        return {"deleted": goal_id}

    @app.post("/api/goals/{goal_id}/log")
    def log_goal(goal_id: int, body: dict = Body(...)):
        return run(store.log_goal, db(), goal_id, body.get("amount"), body.get("day"))

    @app.get("/api/dates")
    def list_dates():
        return store.list_dates(db())

    @app.post("/api/dates")
    def create_date(body: dict = Body(...)):
        return run(store.create_date, db(), body)

    @app.delete("/api/dates/{date_id}")
    def delete_date(date_id: int):
        run(store.delete_date, db(), date_id)
        return {"deleted": date_id}

    # -- reading a pasted job link -----------------------------------------------------

    @app.post("/api/leads/read")
    def read_lead(body: dict = Body(...)):
        d = db()
        if store.get_settings(d)["link_reading"] != "read":
            raise HTTPException(403, "Reading job pages is off. You can turn it on in Settings.")
        try:
            return leads.read_job_page(str(body.get("url", "")))
        except leads.LeadError as exc:
            raise HTTPException(400, str(exc)) from None

    # -- imports and export --------------------------------------------------------------

    def decode_file(body: dict) -> bytes:
        try:
            return base64.b64decode(body.get("data", ""), validate=True)
        except (binascii.Error, TypeError):
            raise HTTPException(400, "The file couldn't be read.") from None

    def importing(fn, *args):
        try:
            return run(fn, *args)
        except imports.ImportError_ as exc:
            raise HTTPException(400, str(exc)) from None

    # -- Links to the project (support, issues) ----------------------------------------------
    # The window only shows the app's own page, so these open in the user's own browser. Only the
    # fixed addresses below can be opened: the page can't ask to open any other address.
    @app.post("/api/open/{name}")
    def open_link(name: str):
        url = PROJECT_LINKS.get(name)
        if not url:
            raise HTTPException(404, "Unknown link.")
        try:
            opened = webbrowser.open(url)
        except Exception:  # noqa: BLE001  (no browser found: the page shows the address to copy)
            opened = False
        return {"url": url, "opened": bool(opened)}

    @app.post("/api/import/csv/preview")
    def csv_preview(body: dict = Body(...)):
        db()
        return importing(imports.preview_csv, str(body.get("text", "")))

    @app.post("/api/import/csv")
    def csv_import(body: dict = Body(...)):
        return importing(imports.import_csv, db(), str(body.get("text", "")), body.get("mapping") or {},
                         body.get("date_order", "dmy"))

    @app.post("/api/import/linkedin")
    def linkedin_read(body: dict = Body(...)):
        """Reads the export; changes nothing. The UI shows it, then saves what the user keeps."""
        db()
        return importing(imports.linkedin, decode_file(body))

    @app.post("/api/import/linkedin/applications")
    def linkedin_applications(body: dict = Body(...)):
        d = db()
        apps = importing(imports.linkedin, decode_file(body))["applications"]
        return importing(imports.import_rows, d, apps)

    @app.post("/api/import/europass")
    def europass_read(body: dict = Body(...)):
        db()
        return importing(imports.europass, decode_file(body))

    # -- Linux app menu entry (AppImage or toolbx installs) ---------------------------

    @app.get("/api/desktop")
    def desktop_status():
        db()
        return desktop.status()

    @app.post("/api/desktop")
    def desktop_install():
        db()
        try:
            return desktop.install()
        except (ValueError, OSError) as exc:
            raise HTTPException(400, str(exc)) from None

    @app.delete("/api/desktop")
    def desktop_remove():
        db()
        return desktop.remove()

    @app.post("/api/export")
    def export_data():
        path = export.export_all(db(), core.folder)
        return {"path": str(path)}

    def _restore_file(body: dict) -> dict:
        try:
            raw = base64.b64decode(str(body.get("data", "")), validate=True)
        except (binascii.Error, ValueError):
            raise HTTPException(400, "That file couldn't be read.") from None
        try:
            return restore.read(raw)
        except restore.RestoreError as exc:
            raise HTTPException(400, str(exc)) from None

    @app.post("/api/restore/check")
    def restore_check(body: dict = Body(...)):
        """What an export holds, shown before anything is replaced."""
        return restore.summary(_restore_file(body))

    @app.post("/api/restore")
    def restore_data(body: dict = Body(...)):
        """Replaces everything with the export's data; the current data is exported first."""
        data = _restore_file(body)
        d = db()
        backup = export.export_all(d, core.folder)
        try:
            counts = restore.apply(d, data)
        except restore.RestoreError as exc:
            raise HTTPException(400, str(exc)) from None
        return {"counts": counts, "backup": str(backup)}

    @app.get("/api/cv")
    def cv_status():
        """Whether a CV was read, when, and what the file said about itself (pages, pictures)."""
        d = db()
        saved = json.loads(d.get("cv.read") or "null")
        return {"has_cv": bool(d.get("cv.text")), "file": saved and saved.get("file"), "at": saved and saved.get("at"),
                "info": saved and saved.get("info")}

    def _ad_for(d, application_id):
        if application_id is None:
            return None
        from .ai import service as ai_service
        row = ai_service.ad_read_for(d, int(application_id))
        if not row:
            raise HTTPException(409, "That job's ad hasn't been read yet.")
        return row["result"]

    @app.post("/api/cv/review")
    def cv_review_now(body: dict = Body(default={})):
        """The honest review, by code (the same answer with any AI or none). With application_id:
        also against that job's ad, as the app read it."""
        d = db()
        text = d.get("cv.text")
        if not text:
            raise HTTPException(409, "Read a CV first.")
        s = store.get_settings(d)
        ad = _ad_for(d, body.get("application_id"))
        return cv_review.review(text, json.loads(d.get("cv.read") or "{}"), s["cv_prefs"], store.get_profile(d),
                                s["cv_answers"], ad)

    @app.get("/api/applications/{app_id}/fit")
    def fit_saved(app_id: int):
        d = db()
        run(store.get_application, d, app_id)
        return {"fit": json.loads(d.get(f"fit.{app_id}") or "null")}

    @app.post("/api/applications/{app_id}/fit")
    def fit_now(app_id: int):
        """The fit check by code (no AI): verdict, dealbreakers, checklist. Saved with the job."""
        from .ai import service as ai_service
        d = db()
        a = run(store.get_application, d, app_id)
        result = fit.check(store.get_profile(d), d.get("cv.text") or "", a, ai_service.ad_read_for(d, app_id),
                           store.get_settings(d)["dealbreakers"])
        ai_service.save_fit(d, app_id, result)
        return {"fit": json.loads(d.get(f"fit.{app_id}"))}

    @app.get("/api/prep")
    def prep_all():
        """Interview prep: results, stories, gaps and changes, weak spots, jobs coming up (by code)."""
        return prep.gather(db())

    @app.put("/api/prep/story")
    def prep_story(body: dict = Body(...)):
        return run(prep.save_story, db(), body)

    @app.delete("/api/prep/story/{story_id}")
    def prep_story_delete(story_id: str):
        prep.delete_story(db(), story_id)
        return {"ok": True}

    @app.put("/api/prep/answer")
    def prep_answer(body: dict = Body(...)):
        return run(prep.save_answer, db(), body.get("key"), body.get("text"))

    # -- cover letters (code first; AI wording in routes_ai) ------------------------------------------
    def _letter_lang(d, app_id: int, lang) -> str:
        app_lang = "pt" if store.get_settings(d).get("language") == "pt-PT" else "en"
        return lang if lang in ("en", "pt") else letters.default_lang(d, app_id, app_lang)

    @app.get("/api/applications/{app_id}/letter")
    def letter_get(app_id: int):
        d = db()
        run(store.get_application, d, app_id)
        f = letters.facts(d, app_id, _letter_lang(d, app_id, None))
        saved = letters.saved(d, app_id)
        return {"saved": saved, "lang": saved["lang"] if saved else f["lang"], "missing": f["missing"],
                "has_results": bool(f["results"]), "warnings": letters.warnings(saved["parts"], saved["lang"], letters.names(d, app_id)) if saved else []}

    @app.post("/api/applications/{app_id}/letter")
    def letter_write(app_id: int, body: dict = Body(default={})):
        """The letter from fixed sentences and the user's facts (no AI)."""
        d = db()
        run(store.get_application, d, app_id)
        lang = _letter_lang(d, app_id, body.get("lang"))
        gap = body.get("gap_mode") if body.get("gap_mode") in letters.GAP_MODES else "closest"
        parts = letters.template(letters.facts(d, app_id, lang, gap))
        saved = letters.save(d, app_id, {"lang": lang, "gap_mode": gap, "parts": parts, "by": "code"})
        return {"letter": saved, "warnings": letters.warnings(parts, lang, letters.names(d, app_id)), "dropped": []}

    @app.put("/api/applications/{app_id}/letter")
    def letter_edit(app_id: int, body: dict = Body(...)):
        d = db()
        saved = run(letters.save, d, app_id, {**body, "by": "user"})
        return {"letter": saved, "warnings": letters.warnings(saved["parts"], saved["lang"], letters.names(d, app_id))}

    @app.post("/api/applications/{app_id}/letter/files")
    def letter_files(app_id: int, body: dict = Body(default={})):
        d = db()
        saved = letters.saved(d, app_id)
        if not saved:
            raise HTTPException(400, "Write the letter first.")
        f = letters.facts(d, app_id, saved["lang"], saved["gap_mode"])
        folder = export.downloads_folder(core.folder / "exports")
        folder.mkdir(parents=True, exist_ok=True)
        out = []
        for fmt in [x for x in body.get("formats", ["pdf", "docx"]) if x in ("pdf", "docx")]:
            data = letters.pdf(saved["parts"], f) if fmt == "pdf" else letters.docx(saved["parts"], f)
            path = export.new_file(folder, letters.file_name(f["name"], f["company"], saved["lang"], fmt))
            path.write_bytes(data)
            out.append(str(path))
        return {"files": out}

    # -- research and people ------------------------------------------------------------------------
    def _people(fn, *args):
        try:
            return fn(*args)
        except store.StoreError as exc:
            raise HTTPException(400, str(exc)) from None
        except (KeyError, ValueError):
            raise HTTPException(404, "Not found, or a date isn't valid.") from None

    @app.get("/api/applications/{app_id}/people")
    def people_get(app_id: int):
        d = db()
        a = _people(store.get_application, d, app_id)
        r = people.research(d, app_id)
        return {"contacts": people.contacts(d, app_id), "research": r,
                "site": (r or {}).get("website") or people.guess_site(a),
                "search": sources.search_config(d).get("provider") in ("tavily", "searxng")}

    @app.post("/api/contacts")
    def contact_add(body: dict = Body(...)):
        return _people(people.save_contact, db(), body)

    @app.put("/api/contacts/{contact_id}")
    def contact_edit(contact_id: int, body: dict = Body(...)):
        return _people(people.save_contact, db(), body, contact_id)

    @app.delete("/api/contacts/{contact_id}")
    def contact_delete(contact_id: int):
        people.delete_contact(db(), contact_id)
        return {"ok": True}

    @app.post("/api/applications/{app_id}/research")
    def research_gather(app_id: int, body: dict = Body(default={})):
        """Code reads the pages (ad, the company's site, a web search). Nothing goes to an AI here."""
        import httpx
        from urllib.parse import urlsplit
        d = db()
        _people(store.get_application, d, app_id)
        site = str(body.get("website", "")).strip()
        if site and not site.startswith(("http://", "https://")):
            site = "https://" + site
        if site and not urlsplit(site).hostname:
            raise HTTPException(400, "website: that isn't a web address.")
        with httpx.Client() as client:
            data = people.gather(d, app_id, site, client)
        return people.save_research(d, app_id, data)

    @app.post("/api/calendar")
    def calendar_file(body: dict = Body(...)):
        """An .ics file in the Downloads folder: opening it adds the event to the user's own calendar."""
        title = " ".join(str(body.get("title", "")).split())[:200]
        day, start = str(body.get("day", "")), str(body.get("start", "")).strip()
        if not title:
            raise HTTPException(400, "title: write what the event is.")
        try:
            minutes = int(body.get("minutes") or 60)
            text = people.ics(title, day, start, minutes, str(body.get("location", ""))[:300], str(body.get("notes", ""))[:2000])
        except (ValueError, OverflowError):   # OverflowError: a year like 9999 (the day after it)
            raise HTTPException(400, "day: pick a valid day and time.") from None
        folder = export.downloads_folder(core.folder / "exports")
        folder.mkdir(parents=True, exist_ok=True)
        path = export.new_file(folder, people.ics_name(title, day))  # one per event: a second one replaced the first
        path.write_text(text, encoding="utf-8", newline="")
        return {"file": str(path)}

    # -- email --------------------------------------------------------------------------------------
    def _mail(fn, *args, **kw):
        try:
            return fn(*args, **kw)
        except mail.MailError as exc:
            raise HTTPException(400, str(exc)) from None

    @app.get("/api/mail")
    def mail_get():
        return mail.status(db())

    @app.post("/api/mail/test")
    def mail_test(body: dict = Body(...)):
        """Logs in with these details without saving them (an empty password keeps the saved one)."""
        d = db()
        box = mail.choices(d)["mailbox"]
        return _mail(lambda: mail.test(mail.clean_account(body, mail.account(d), box), box))

    @app.put("/api/mail/account")
    def mail_save(body: dict = Body(...)):
        d = db()
        acc = _mail(mail.clean_account, body, mail.account(d), mail.choices(d)["mailbox"])
        old = mail.account(d)
        d.set("mail.account", json.dumps(acc))
        if not old or old.get("address") != acc["address"]:
            d.set("mail.state", "{}")  # another mailbox: read it from the start
        return mail.status(d)

    @app.delete("/api/mail/account")
    def mail_remove():
        d = db()
        d.set("mail.account", "null")
        d.set("mail.state", "{}")
        return mail.status(d)

    @app.post("/api/mail/sync")
    def mail_sync():
        """Checks the mailbox in the background; poll GET /api/mail for the result."""
        import threading
        d = db()
        if not mail.account(d):
            raise HTTPException(400, "Set up your mailbox first.")
        if mail.STATUS.get("state") != "running":
            threading.Thread(target=lambda: _quiet(mail.sync, d), daemon=True).start()
            time.sleep(0.2)
        return mail.status(d)

    def _quiet(fn, *args):
        try:
            fn(*args)
        except Exception as exc:  # noqa: BLE001  (shown through mail.STATUS)
            mail.STATUS.update(state="error", error=str(exc)[:300])

    @app.get("/api/mail/emails")
    def mail_emails(application_id: int | None = None, new: bool = False):
        return {"emails": mail.listing(db(), application_id, only_new=new)}

    @app.get("/api/mail/emails/{email_id}")
    def mail_email(email_id: int):
        d = db()
        try:
            return {"body": mail.body(d, email_id)}
        except KeyError:
            raise HTTPException(404, "That email isn't kept by the app.") from None

    @app.patch("/api/mail/emails/{email_id}")
    def mail_email_set(email_id: int, body: dict = Body(...)):
        d = db()
        try:
            app_id = int(body["application_id"]) if body.get("application_id") not in (None, "") else None
            return _mail(mail.set_email, d, email_id, app_id, body.get("kind"), body.get("status"))
        except (KeyError, ValueError, TypeError):
            raise HTTPException(404, "Not found.") from None

    @app.post("/api/mail/emails/{email_id}/apply")
    def mail_email_apply(email_id: int):
        return {"action": mail.apply(db(), email_id)}

    @app.post("/api/mail/emails/{email_id}/undo")
    def mail_email_undo(email_id: int):
        return _mail(mail.undo, db(), email_id)

    @app.get("/api/applications/{app_id}/follow-up")
    def follow_up(app_id: int, lang: str = ""):
        d = db()
        run(store.get_application, d, app_id)
        lang = lang if lang in ("en", "pt") else ("pt" if store.get_settings(d).get("language") == "pt-PT" else "en")
        return {**mail.follow_up(d, app_id, lang), "sending": mail.choices(d)["sending"], "set_up": mail.account(d) is not None}

    @app.post("/api/mail/draft")
    def mail_draft(body: dict = Body(...)):
        return {"folder": _mail(mail.save_draft, db(), str(body.get("to", "")), str(body.get("subject", ""))[:300],
                                str(body.get("body", ""))[:20000])}

    @app.post("/api/mail/send")
    def mail_send(body: dict = Body(...)):
        """Sends one email the user has just read and approved in the app."""
        _mail(mail.send, db(), str(body.get("to", "")).strip(), str(body.get("subject", ""))[:300], str(body.get("body", ""))[:20000])
        return {"sent": True}

    # -- finding jobs ---------------------------------------------------------------------------------
    def _src(fn, *args):
        try:
            return fn(*args)
        except sources.SourceError as exc:
            raise HTTPException(400, str(exc)) from None
        except KeyError:
            raise HTTPException(404, "That source doesn't exist.") from None

    @app.get("/api/sources")
    def sources_get():
        d = db()
        s = store.get_settings(d)
        return {"sources": sources.listing(d), "search": sources.public_search(sources.search_config(d)),
                "alerts": sources.alerts_on(d), "scan_every": s.get("scan_every", "12h"),
                "last_scan": d.get("sources.last_scan") or "", "status": sources.STATUS,
                "suggestions": sources.suggestions(d), "mail_set_up": mail.account(d) is not None,
                "targets": store.get_profile(d).get("target_titles") or []}

    @app.post("/api/sources")
    def sources_add(body: dict = Body(...)):
        return _src(sources.add, db(), body)

    @app.patch("/api/sources/{source_id}")
    def sources_update(source_id: str, body: dict = Body(...)):
        return _src(sources.update, db(), source_id, body)

    @app.delete("/api/sources/{source_id}")
    def sources_remove(source_id: str):
        sources.remove(db(), source_id)
        return {"ok": True}

    @app.put("/api/sources/search")
    def sources_search(body: dict = Body(...)):
        return _src(sources.set_search, db(), body)

    @app.put("/api/sources/alerts")
    def sources_alerts(body: dict = Body(...)):
        d = db()
        d.set("sources.alerts", json.dumps(bool(body.get("on"))))
        return {"alerts": sources.alerts_on(d)}

    @app.post("/api/sources/scan")
    def sources_scan(body: dict = Body(default={})):
        """Checks the sources in the background; poll GET /api/sources for the result."""
        import threading
        d = db()
        if sources.STATUS.get("state") != "running":
            only = body.get("only")

            def go():
                try:
                    sources.scan(d, only=only)
                except Exception as exc:  # noqa: BLE001  (shown through STATUS)
                    sources.STATUS.update(state="error", error=str(exc)[:300])
            threading.Thread(target=go, daemon=True).start()
            time.sleep(0.2)
        return {"status": sources.STATUS}

    # -- limits, time, weekly review ---------------------------------------------------------------------
    @app.post("/api/time/tick")
    def time_tick():
        return wellbeing.tick(db())

    @app.get("/api/review")
    def review(day: str = ""):
        from datetime import date as _date
        try:
            on = _date.fromisoformat(day) if day else None
        except ValueError:
            raise HTTPException(400, "day: YYYY-MM-DD.") from None
        return wellbeing.review(db(), on)

    @app.get("/api/mock")
    def mock_list():
        return {"sessions": mock.listing(db()), "lengths": list(mock.LENGTHS)}

    @app.post("/api/mock")
    def mock_start(body: dict = Body(default={})):
        """A practice interview: questions picked by code (for a job, or general)."""
        app_id = body.get("application_id")
        try:
            app_id = int(app_id) if app_id not in (None, "") else None
        except (TypeError, ValueError):
            raise HTTPException(400, "Pick a job or none.") from None
        return run(mock.start, db(), app_id, body.get("length", 6))

    @app.get("/api/mock/{sid}")
    def mock_get(sid: str):
        s = run(mock.get, db(), sid)
        return {**s, "summary": mock.summary(s)}

    @app.post("/api/mock/{sid}/answer")
    def mock_answer(sid: str, body: dict = Body(...)):
        return run(mock.answer, db(), sid, str(body.get("qid", "")), body.get("text", ""), bool(body.get("follow")))

    @app.delete("/api/mock/{sid}")
    def mock_delete(sid: str):
        mock.delete(db(), sid)
        return {"ok": True}

    @app.get("/api/cv/build")
    def cv_build_content(application_id: int | None = None):
        """Everything the CV could show, pre-ticked with reasons, and the recommended template."""
        from .ai import service as ai_service
        d = db()
        s = store.get_settings(d)
        prefs_ = s["cv_prefs"] or {"country": "pt", "pages": 0, "language": "en", "personal": ["driving_licence", "city"]}
        model = cv_build.content(store.get_profile(d), json.loads(d.get("cv.read") or "{}"), prefs_, s["cv_answers"],
                                 _ad_for(d, application_id))
        model["can_prompt"] = ai_service.can_prompt(ai_service.get_config(d))
        model["has_ai"] = ai_service.get_config(d)["provider"] != "none"      # "Translate my lines"
        model["has_photo"] = bool(d.get("cv.photo"))
        model["language"] = prefs_["language"]
        return model

    @app.post("/api/cv/build/files")
    def cv_build_files(body: dict = Body(...)):
        """The CV as PDF and/or Word, in the Downloads folder. Only the ticked items."""
        import base64
        d = db()
        model = body.get("model")
        template = body.get("template")
        langs = {"pt": ["pt"], "en": ["en"], "both": ["pt", "en"]}.get(body.get("language"))
        formats = [f for f in body.get("formats", []) if f in ("pdf", "docx")]
        if not isinstance(model, dict) or template not in cv_build.TEMPLATES or not langs or not formats:
            raise HTTPException(400, "Choose a template, a language and a file type.")
        cv = cv_build.selected(model)
        if not cv["name"]:
            raise HTTPException(400, "Your name is missing: add it in your profile.")
        photo = base64.b64decode(d.get("cv.photo")) if cv["photo"] and d.get("cv.photo") else None
        folder = export.downloads_folder(core.folder / "exports")
        out, pages = [], {}
        for lang in langs:
            for fmt in formats:
                data = cv_build.pdf(cv, template, lang, photo) if fmt == "pdf" else cv_build.docx(cv, template, lang, photo)
                path = export.new_file(folder, cv_build.file_name(cv["name"], template, lang, fmt))
                path.write_bytes(data)
                out.append(str(path))
                if fmt == "pdf":
                    pages[str(path)] = cv_build.pdf_pages(data)
        # Headings follow the chosen language; the person's own lines stay as written. Say so when
        # they're in the other language ("Both" made a Portuguese CV full of English lines).
        written = cv_build.text_language(cv)
        mixed = [lang for lang in langs if written and written != lang]
        return {"files": out, "pages": pages, "limit": model.get("limit"), "text_language": written, "mixed": mixed}

    @app.put("/api/cv/photo")
    def cv_photo(body: dict = Body(...)):
        """The photo for the CV (only used when the user chose to show one). PNG or JPEG, 3 MB at most."""
        import base64
        import binascii
        try:
            data = base64.b64decode(str(body.get("data", "")), validate=True)
        except (binascii.Error, ValueError):
            raise HTTPException(400, "That picture couldn't be read.") from None
        if len(data) > 3_000_000 or not (data[:3] == b"\xff\xd8\xff" or data[:8] == b"\x89PNG\r\n\x1a\n"):
            raise HTTPException(400, "Use a PNG or JPEG picture of 3 MB at most.")
        db().set("cv.photo", base64.b64encode(data).decode())
        return {"has_photo": True}

    @app.delete("/api/cv/photo")
    def cv_photo_remove():
        db().set("cv.photo", "")
        return {"has_photo": False}

    @app.post("/api/diagnostics")
    def save_diagnostics():
        """A .zip with logs and app, system and AI info to attach to a bug report. Nothing
        personal (see diagnostics.py). Works locked and after expiry too (then less AI info)."""
        path = diagnostics.save(core.db if core.unlocked else None, core.folder)
        return {"path": str(path)}

    add_ai_routes(app, db)
