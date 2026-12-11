# SPDX-License-Identifier: AGPL-3.0-or-later
"""Research and people: contacts kept with each job, calendar files (.ics), company research by code.

Tiago's choices (27 Nov 2026): calendar = .ics files (one click adds an event to any calendar, no account);
company research = the ad + the company's own site + a web search, summarised by the AI only from those pages,
with the source of each fact (ai/research.py); contacts with each job (my default).
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import date, datetime, time as dtime, timedelta, timezone
from html import unescape
from urllib.parse import urljoin, urlsplit

from . import store

CONTACT_FIELDS = ["name", "role", "email", "phone", "link", "notes"]


# -- contacts ---------------------------------------------------------------------------------------

def contacts(db, application_id: int | None = None) -> list[dict]:
    if application_id is None:
        return db.rows("SELECT * FROM contacts ORDER BY name")
    return db.rows("SELECT * FROM contacts WHERE application_id = ? ORDER BY id", (application_id,))


def save_contact(db, data: dict, contact_id: int | None = None) -> dict:
    vals = {k: str(data.get(k, "")).strip()[:500 if k == "notes" else 200] for k in CONTACT_FIELDS}
    if not vals["name"]:
        raise store.StoreError("name: write the person's name.")
    if vals["email"] and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", vals["email"]):
        raise store.StoreError("email: that isn't an email address.")
    app_id = data.get("application_id")
    if app_id not in (None, ""):
        app_id = int(app_id)
        store.get_application(db, app_id)
    else:
        app_id = None
    last = str(data.get("last_contact", "")).strip()[:10]
    if last:
        date.fromisoformat(last)
    if contact_id is None:
        cid = db.write("INSERT INTO contacts (application_id, name, role, email, phone, link, notes, last_contact) "
                       "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (app_id, *[vals[k] for k in CONTACT_FIELDS], last))
    else:
        if not db.row("SELECT id FROM contacts WHERE id = ?", (contact_id,)):
            raise KeyError(contact_id)
        db.write("UPDATE contacts SET application_id = ?, name = ?, role = ?, email = ?, phone = ?, link = ?, notes = ?, "
                 "last_contact = ? WHERE id = ?", (app_id, *[vals[k] for k in CONTACT_FIELDS], last, contact_id))
        cid = contact_id
    return db.row("SELECT * FROM contacts WHERE id = ?", (cid,))


def delete_contact(db, contact_id: int) -> None:
    db.write("DELETE FROM contacts WHERE id = ?", (contact_id,))


# -- calendar files --------------------------------------------------------------------------------

def _ics_text(s: str) -> str:
    return s.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _fold(line: str) -> str:
    """iCalendar lines are at most 75 octets; longer ones continue on the next line after a space."""
    out, raw = [], line.encode("utf-8")
    while len(raw) > 75:
        cut = 75
        while (raw[cut] & 0xC0) == 0x80:  # don't split a UTF-8 character
            cut -= 1
        out.append(raw[:cut].decode())
        raw = b" " + raw[cut:]
    out.append(raw.decode())
    return "\r\n".join(out)


def ics(title: str, day: str, start: str = "", minutes: int = 60, location: str = "", notes: str = "",
        now: datetime | None = None) -> str:
    """One event. With a start time: local ("floating") time, so it shows at that hour wherever the user is;
    without: an all-day event."""
    d = date.fromisoformat(day)
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//J.O.B.S.//Job Opportunity Builder System//EN", "CALSCALE:GREGORIAN",
             "BEGIN:VEVENT", f"UID:{uuid.uuid4()}@jobs.local", f"DTSTAMP:{stamp}"]
    if start:
        h, m = (int(x) for x in start.split(":"))
        begin = datetime.combine(d, dtime(h, m))
        end = begin + timedelta(minutes=max(5, min(minutes, 24 * 60)))
        lines += [f"DTSTART:{begin:%Y%m%dT%H%M%S}", f"DTEND:{end:%Y%m%dT%H%M%S}"]
    else:
        lines += [f"DTSTART;VALUE=DATE:{d:%Y%m%d}", f"DTEND;VALUE=DATE:{d + timedelta(days=1):%Y%m%d}"]
    lines.append(f"SUMMARY:{_ics_text(title)}")
    if location:
        lines.append(f"LOCATION:{_ics_text(location)}")
    if notes:
        lines.append(f"DESCRIPTION:{_ics_text(notes)}")
    lines += ["BEGIN:VALARM", "ACTION:DISPLAY", f"DESCRIPTION:{_ics_text(title)}", "TRIGGER:-PT1H" if start else "TRIGGER:-PT12H",
              "END:VALARM", "END:VEVENT", "END:VCALENDAR"]
    return "\r\n".join(_fold(x) for x in lines) + "\r\n"


def ics_name(title: str, day: str) -> str:
    import unicodedata
    plain = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode()
    return f"{re.sub(r'[^A-Za-z0-9]+', '-', plain).strip('-')[:50] or 'event'}-{day}.ics"


# -- company research: what code gathers (the AI summarises it in ai/research.py) ---------------------

JOB_HOSTS = ("linkedin.", "indeed.", "glassdoor.", "net-empregos.", "itjobs.", "greenhouse.io", "lever.co", "landing.jobs",
             "sapo.pt", "teamtailor", "recruitee", "workable", "smartrecruiters", "ashbyhq", "personio", "bamboohr")
ABOUT = re.compile(r"(?i)about|sobre|quem[- ]somos|a[- ]empresa|empresa|company|who[- ]we[- ]are|our[- ]story|historia|história")


def page_text(html: str) -> str:
    html = re.sub(r"(?is)<(script|style|noscript|svg|nav|footer|header).*?</\1>", " ", html)
    html = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>|</h\d>", "\n", html)
    text = unescape(re.sub(r"<[^>]+>", " ", html))
    lines = [" ".join(x.split()) for x in text.splitlines()]
    return "\n".join(x for x in lines if len(x) > 2)[:8000]


def guess_site(app: dict) -> str:
    url = app.get("url") or ""
    host = (urlsplit(url).hostname or "").lower()
    if host and not any(h in host for h in JOB_HOSTS):
        return f"https://{host}/"
    return ""


def _search(client, cfg: dict, query: str) -> list[dict]:
    from . import sources as src
    if cfg.get("provider") == "tavily":
        r = client.post("https://api.tavily.com/search", headers={"Authorization": f"Bearer {cfg['key']}", "User-Agent": src.UA},
                        json={"query": query, "max_results": 6, "topic": "general"}, timeout=src.TIMEOUT)
        if r.status_code >= 400:
            raise src.SourceError(f"The web search answered with an error ({r.status_code}).")
        return r.json().get("results", [])[:6]
    r = src._get(client, f"{cfg['url']}/search", own_server=True, params={"q": query, "format": "json"})
    try:
        return r.json().get("results", [])[:6]
    except ValueError:
        raise src.SourceError("SearXNG didn't answer in JSON: turn on the json format in its settings.yml.") from None


def gather(db, application_id: int, website: str, client) -> dict:
    """The pages about one company: the job ad, its own site (home and about page) and a web search.
    Each source: {id, title, url, text}. A page that can't be read is noted and the rest goes on."""
    from . import sources as src
    from .ai import service as ai_service
    a = store.get_application(db, application_id)
    company = (a["company"] or "").strip()
    out, errors = [], []
    row = ai_service.ad_read_for(db, application_id)
    if row and row["ad_text"].strip():
        out.append({"title": "ad", "url": a["url"] or "", "text": row["ad_text"][:4000]})
    if website:
        try:
            if not src._robots_ok(client, website):
                raise src.SourceError("The company's site asks apps not to read it (robots.txt).")
            home = src._get(client, website).text
            out.append({"title": company or website, "url": website, "text": page_text(home)})
            host = urlsplit(website).hostname
            about = ""
            for h, t in re.findall(r'<a\b[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', home, re.S | re.I):
                u = urljoin(website, h)
                if urlsplit(u).hostname == host and ABOUT.search(h + " " + re.sub(r"<[^>]+>", " ", t)) \
                        and u.split("#")[0].rstrip("/") != website.rstrip("/"):
                    about = u.split("#")[0]
                    break
            if about and src._robots_ok(client, about):
                out.append({"title": "about", "url": about, "text": page_text(src._get(client, about).text)})
        except Exception as exc:  # noqa: BLE001  (shown; research goes on with the rest)
            errors.append({"where": "site", "error": str(exc)[:200]})
    cfg = src.search_config(db)
    if company and cfg.get("provider") in ("tavily", "searxng"):
        try:
            for x in _search(client, cfg, f'"{company}"'):
                # Only web addresses: a search server could send back a "javascript:" link, which
                # the research page shows as a link to click.
                if re.match(r"https?://", str(x.get("url") or ""), re.I) and str(x.get("content", "")).strip():
                    out.append({"title": " ".join(str(x.get("title", "")).split())[:200], "url": x["url"],
                                "text": str(x.get("content", ""))[:1500]})
        except Exception as exc:  # noqa: BLE001
            errors.append({"where": "search", "error": str(exc)[:200]})
    for i, s in enumerate(out, 1):
        s["id"] = f"S{i}"
    return {"company": company, "website": website, "sources": out, "errors": errors,
            "search": cfg.get("provider") in ("tavily", "searxng")}


def save_research(db, application_id: int, data: dict) -> dict:
    """Saved per job. New pages drop an older AI summary (it was made from the old pages)."""
    data = dict(data, at=datetime.now().isoformat(timespec="seconds"))
    db.set(f"research.{application_id}", json.dumps(data))
    return data


def research(db, application_id: int) -> dict | None:
    return json.loads(db.get(f"research.{application_id}") or "null")
