# SPDX-License-Identifier: AGPL-3.0-or-later
"""API for the AI layer. Every route needs the app to be unlocked (see routes.db())."""

from __future__ import annotations

import webbrowser

from fastapi import Body, FastAPI, HTTPException
from fastapi.responses import JSONResponse

from . import letters, speech, store
from .ai import catalog, chatgpt, engine, service, usage
from .ai.providers import PROVIDERS, AIError, list_models


def _fail(exc: Exception) -> JSONResponse:
    """AI problems go to the UI with a code it can translate and act on."""
    if isinstance(exc, service.ConsentNeeded):
        return JSONResponse({"detail": str(exc), "code": "consent", "preview": exc.preview}, status_code=428)
    code = getattr(exc, "code", "engine" if isinstance(exc, engine.EngineError) else "error")
    status = {"busy": 409, "key": 400, "no_ai": 400, "no_model": 400}.get(code, 400)
    return JSONResponse({"detail": str(exc), "code": code}, status_code=status)


def add_ai_routes(app: FastAPI, db) -> None:
    """db(): the open database, or an HTTP error when locked or expired (from routes.py)."""

    # AI problems become answers the UI understands (instead of a server error).
    app.add_exception_handler(AIError, lambda _request, exc: _fail(exc))
    app.add_exception_handler(engine.EngineError, lambda _request, exc: _fail(exc))

    @app.get("/api/ai")
    def ai_status():
        d = db()
        return {"config": service.public_config(d), "hardware": catalog.hardware(), "catalog": catalog.describe(),
                "installed": engine.installed(), "download": engine.DOWNLOADS.status(),
                "engine_running": engine.ENGINE.running(), "usage": usage.month(d)}

    @app.put("/api/ai")
    def ai_put(body: dict = Body(...)):
        return service.put_config(db(), body)

    @app.put("/api/ai/key")
    def ai_key(body: dict = Body(...)):
        return service.set_key(db(), str(body.get("provider", "")), str(body.get("key", "")))

    @app.delete("/api/ai/key/{provider}")
    def ai_key_delete(provider: str):
        if provider not in PROVIDERS:
            raise HTTPException(404, "Not found.")
        db().set(f"secret.ai.{provider}", "")
        return {"ok": True}

    @app.post("/api/ai/models")
    def ai_models(body: dict = Body(...)):
        d = db()
        provider = str(body.get("provider", ""))
        if provider == "local":
            return {"models": [{"id": m.id, "name": m.label} for m in catalog.MODELS]}
        if provider not in PROVIDERS:
            raise AIError("Unknown AI option.")
        return {"models": list_models(service.listing_target(d, service.get_config(d), provider))}

    # -- the AI on this computer --------------------------------------------------

    @app.post("/api/ai/local/download")
    def local_download(body: dict = Body(...)):
        db()
        model = body.get("model")  # none: only the engine (to check for a graphics card)
        return engine.DOWNLOADS.start(str(model) if model else None, str(body.get("accel", "cpu")))

    @app.post("/api/ai/local/check")
    def local_check():
        try:
            return service.check_card(db())
        except engine.EngineError as exc:
            raise HTTPException(400, str(exc)) from None

    @app.get("/api/ai/local/download")
    def local_download_status():
        db()
        return engine.DOWNLOADS.status()

    @app.post("/api/ai/local/cancel")
    def local_cancel():
        db()
        engine.DOWNLOADS.cancel()
        return engine.DOWNLOADS.status()

    @app.delete("/api/ai/local/model/{model_id}")
    def local_remove(model_id: str):
        db()
        if model_id not in catalog.MODEL_BY_ID:
            raise HTTPException(404, "Not found.")
        if engine.ENGINE.model_id == model_id:
            engine.ENGINE.stop()
        engine.remove_model(model_id)
        return engine.installed()

    @app.delete("/api/ai/local/engine")
    def local_remove_engine():
        db()
        engine.ENGINE.stop()
        engine.remove_engines()
        return engine.installed()

    # -- Continue with ChatGPT ------------------------------------------------------

    @app.post("/api/ai/chatgpt/start")
    def chatgpt_start():
        url = chatgpt.SIGN_IN.start(db())
        try:
            opened = webbrowser.open(url)  # the user's own browser
        except Exception:  # no browser found: the UI shows the address to copy
            opened = False
        return {"url": url, "opened": bool(opened)}

    @app.get("/api/ai/chatgpt/status")
    def chatgpt_status():
        d = db()
        return {**chatgpt.SIGN_IN.collect(d), **chatgpt.summary(d)}

    @app.post("/api/ai/chatgpt/cancel")
    def chatgpt_cancel():
        db()
        chatgpt.SIGN_IN.cancel()
        return {"ok": True}

    @app.delete("/api/ai/chatgpt")
    def chatgpt_sign_out():
        chatgpt.sign_out(db())
        return chatgpt.summary(db())

    # -- tasks -----------------------------------------------------------------------

    @app.post("/api/ai/selftest")
    def ai_selftest():
        d = db()
        return service.start_selftest(d, store.get_settings(d))

    @app.post("/api/ai/read-ad")
    def ai_read_ad(body: dict = Body(...)):
        d = db()
        text = str(body.get("text", ""))
        if len(text) > 200_000:
            raise AIError("That text is too long for a job ad.")
        app_id = body.get("application_id")
        if app_id is not None:
            store.get_application(d, int(app_id))  # must exist
        return service.start_read_ad(d, store.get_settings(d), text, str(body.get("consent", "")),
                                     int(app_id) if app_id is not None else None)

    @app.post("/api/ai/read-cv")
    def ai_read_cv(body: dict = Body(...)):
        """The user's CV (base64 PDF or .docx) read into a proposal for their profile."""
        import base64
        import binascii
        try:
            data = base64.b64decode(str(body.get("data", "")), validate=True)
        except (binascii.Error, ValueError):
            raise AIError("That file couldn't be read.", "file_type") from None
        return service.start_read_cv(db(), data, str(body.get("filename", "cv")), str(body.get("consent", "")))

    @app.post("/api/ai/cv-translation")
    def ai_cv_translation(body: dict = Body(...)):
        lines = body.get("lines")
        if not isinstance(lines, list):
            raise AIError("No lines to translate.", "too_short")
        return service.start_translate_cv(db(), lines, str(body.get("to", "")), str(body.get("consent", "")))

    @app.post("/api/ai/cv-rewrites")
    def ai_cv_rewrites(body: dict = Body(...)):
        lines = body.get("lines")
        if not isinstance(lines, list):
            raise AIError("Send the lines to improve.", "too_short")
        return service.start_rewrite_cv(db(), lines, str(body.get("consent", "")))

    @app.post("/api/ai/fit-check")
    def ai_fit_check(body: dict = Body(...)):
        d = db()
        try:
            app_id = int(body.get("application_id"))
            store.get_application(d, app_id)
        except (TypeError, ValueError, KeyError):
            raise HTTPException(404, "That job doesn't exist.") from None
        return service.start_fit_check(d, app_id, str(body.get("consent", "")))

    @app.post("/api/ai/star")
    def ai_star(body: dict = Body(...)):
        return service.start_star(db(), str(body.get("question", ""))[:200], str(body.get("base", "")),
                                  str(body.get("notes", "")), str(body.get("consent", "")))

    # -- speaking answers (speech to text on this computer) ----------------------------------------
    @app.get("/api/speech")
    def speech_status():
        return speech.status()

    @app.post("/api/speech/download")
    def speech_download(body: dict = Body(...)):
        return speech.DOWNLOADS.start(str(body.get("model", "")))

    @app.post("/api/speech/cancel")
    def speech_cancel():
        speech.DOWNLOADS.cancel()
        return speech.status()

    @app.delete("/api/speech/{model_id}")
    def speech_remove(model_id: str):
        if model_id in speech.MODELS:
            speech.remove(model_id)
        return speech.status()

    @app.post("/api/speech/transcribe")
    def speech_transcribe(body: dict = Body(...)):
        """A recorded answer (WAV, base64) to text, on this computer. The recording isn't kept."""
        import base64
        import binascii
        try:
            data = base64.b64decode(str(body.get("data", "")), validate=True)
        except (binascii.Error, ValueError):
            raise HTTPException(400, "That isn't a recording the app can read.") from None
        lang = "pt" if store.get_settings(db()).get("language") == "pt-PT" else "en"
        return {"text": speech.transcribe(data, lang)}

    @app.post("/api/ai/mock-coach")
    def ai_mock_coach(body: dict = Body(...)):
        try:
            return service.start_mock_coach(db(), str(body.get("session_id", "")), str(body.get("qid", "")),
                                            str(body.get("consent", "")))
        except (KeyError, StopIteration):
            raise HTTPException(404, "That practice interview doesn't exist.") from None

    @app.post("/api/ai/letter")
    def ai_letter(body: dict = Body(...)):
        d = db()
        try:
            app_id = int(body.get("application_id"))
            store.get_application(d, app_id)
        except (TypeError, ValueError, KeyError):
            raise HTTPException(404, "That job doesn't exist.") from None
        # No language given: the ad's language, else the app's (as the letter screen does).
        app_lang = "pt" if store.get_settings(d).get("language") == "pt-PT" else "en"
        lang = body.get("lang") if body.get("lang") in ("en", "pt") else letters.default_lang(d, app_id, app_lang)
        gap = body.get("gap_mode") if body.get("gap_mode") in ("closest", "skip") else "closest"
        return service.start_letter(d, app_id, lang, gap, str(body.get("consent", "")))

    @app.post("/api/ai/mail-check")
    def ai_mail_check(body: dict = Body(...)):
        try:
            email_id = int(body.get("email_id"))
        except (TypeError, ValueError):
            raise HTTPException(404, "That email doesn't exist.") from None
        return service.start_mail_check(db(), email_id, str(body.get("consent", "")))

    @app.post("/api/ai/research")
    def ai_research(body: dict = Body(...)):
        try:
            app_id = int(body.get("application_id"))
        except (TypeError, ValueError):
            raise HTTPException(404, "That job doesn't exist.") from None
        return service.start_research(db(), app_id, str(body.get("consent", "")))

    @app.post("/api/ai/ask")
    def ai_ask(body: dict = Body(...)):
        return service.start_ask(db(), str(body.get("question", "")), str(body.get("consent", "")))

    @app.post("/api/ai/cv-prompt")
    def ai_cv_prompt(body: dict = Body(...)):
        """The builder's model, plus what CV the user wants. The source for the honesty check is the
        user's CV text and profile, read here (never taken from the request)."""
        import json as _json
        d = db()
        model = body.get("model")
        if not isinstance(model, dict):
            raise AIError("Open the CV builder first.", "too_short")
        source = (d.get("cv.text") or "") + "\n" + _json.dumps(store.get_profile(d), ensure_ascii=False)
        allowed = service.can_prompt(service.get_config(d))
        return service.start_cv_prompt(d, model, str(body.get("wish", "")), source, allowed, str(body.get("consent", "")))

    @app.post("/api/ai/jobs/{job_id}/cancel")
    def ai_job_cancel(job_id: str):
        db()
        try:
            return service.JOBS.cancel(job_id)
        except KeyError:
            raise HTTPException(404, "Not found.") from None

    @app.get("/api/ai/running")
    def ai_running():
        """The AI task still running, if any: after a reload the page shows its progress again
        (it said "not read yet", and people ran the task, maybe paid, twice)."""
        db()
        return {"job": service.JOBS.running()}

    @app.get("/api/ai/jobs/{job_id}")
    def ai_job(job_id: str):
        db()
        try:
            return service.JOBS.get(job_id)
        except KeyError:
            raise HTTPException(404, "Not found.") from None

    @app.get("/api/applications/{app_id}/ad-read")
    def ad_read(app_id: int):
        d = db()
        try:
            store.get_application(d, app_id)
        except KeyError:
            raise HTTPException(404, "Not found.") from None
        return {"ad_read": service.ad_read_for(d, app_id)}

    @app.post("/api/ad-reads/{read_id}/link")
    def ad_read_link(read_id: int, body: dict = Body(...)):
        d = db()
        try:
            store.get_application(d, int(body.get("application_id", 0)))
        except (KeyError, ValueError):
            raise HTTPException(404, "Not found.") from None
        service.link_ad_read(d, read_id, int(body["application_id"]))
        return {"ok": True}
