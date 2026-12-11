# SPDX-License-Identifier: AGPL-3.0-or-later
"""The AI choices the user made, and running AI tasks with consent and usage records.

The AI configuration is one JSON value in the encrypted database ("ai.config").
API keys are stored apart ("secret.ai.<provider>") and never sent back to the UI.

Long tasks (a local model on a normal computer can take a few minutes) run as a
background job; the UI polls the job for its progress and result.
"""

from __future__ import annotations

import json
import re
import threading
import time
import uuid
from datetime import date, datetime, timedelta

from . import ask, catalog, chatgpt, cv_prompt, engine, fit_check, letter, mail_check, mock_coach, read_ad, read_cv, research, rewrite_cv, selftest, star, translate_cv, usage
from .providers import PROVIDERS, AIError, Target, Waiter, is_local_url, list_models, openrouter_free

CONFIG_KEY = "ai.config"
# Each task, and whether it sends the user's personal data (a CV, their profile...).
# Personal data never goes to a service that may train on it without a fresh "yes" each time.
TASK_INFO = {"read_ad": {"personal": False}, "read_cv": {"personal": True}, "rewrite_cv": {"personal": True}, "cv_prompt": {"personal": True},
             "translate_cv": {"personal": True},
             "fit_check": {"personal": True}, "ask": {"personal": True},
             "star": {"personal": True},
             "mock_coach": {"personal": True},
             "letter": {"personal": True},
             "mail_check": {"personal": True},
             "research": {"personal": False}}  # only the company's name and public pages
TASKS = list(TASK_INFO)
DEFAULTS = {
    "provider": "none",
    "models": {},                                  # provider -> chosen model id
    "local": {"model": "", "accel": "cpu"},
    "custom_url": "",
    "cloudflare_account": "",                      # Cloudflare account ID (part of its address)
    "consent": {"read_ad": "ask"},                 # "ask" = show what is sent and ask; "always"
    "selftest": {},                                # "provider|model" -> last verdict
    "speed": {},                                   # speed_key() -> seconds per step, for "time left"
    "card_check": None,                            # last graphics card check: devices and recommendation
}


class ConsentNeeded(AIError):
    def __init__(self, preview: dict):
        super().__init__("Check what will be sent before it goes to an online AI.", "consent")
        self.preview = preview


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

def get_config(db) -> dict:
    raw = db.get(CONFIG_KEY)
    cfg = json.loads(json.dumps(DEFAULTS))
    if raw:
        cfg.update(json.loads(raw))
    # Monthly limits were removed (Nov 2026): a warning on paid models replaces them.
    for old in ("limits_mode", "limit_usd", "limit_requests"):
        cfg.pop(old, None)
    return cfg


def _save(db, cfg: dict) -> None:
    db.set(CONFIG_KEY, json.dumps(cfg))


def put_config(db, changes: dict) -> dict:
    """Validates and saves changes from the AI setup screen."""
    cfg = get_config(db)
    for key, value in changes.items():
        if key == "provider":
            if value != "none" and value not in PROVIDERS:
                raise AIError("Unknown AI option.")
            cfg["provider"] = value
        elif key == "model":  # the model for the chosen provider
            if not isinstance(value, str) or len(value) > 200:
                raise AIError("model: not a valid name.")
            cfg["models"][changes.get("provider", cfg["provider"])] = value.strip()
        elif key == "local":
            if not isinstance(value, dict) or value.get("model") not in catalog.MODEL_BY_ID \
                    or value.get("accel") not in ("cpu", "vulkan"):
                raise AIError("local: unknown model or engine.")
            cfg["local"] = {"model": value["model"], "accel": value["accel"]}
        elif key == "custom_url":
            if not isinstance(value, str) or not value.startswith(("http://", "https://")) or len(value) > 300:
                raise AIError("The address must start with https:// (or http:// for this computer).")
            if value.startswith("http://") and not is_local_url(value):
                raise AIError("Only addresses on this computer may use http://. Use https:// for others.")
            cfg["custom_url"] = value.rstrip("/")
        elif key == "cloudflare_account":
            if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{32}", value.strip().lower()):
                raise AIError("The Cloudflare account ID is 32 letters and digits (0-9, a-f).")
            cfg["cloudflare_account"] = value.strip().lower()
        elif key == "consent":  # "task" or "task|kind of service" (personal data to a service that may keep it)
            if not isinstance(value, dict) or any(k.split("|")[0] not in TASKS or v not in ("ask", "always")
                                                  for k, v in value.items()):
                raise AIError("consent: not allowed.")
            cfg["consent"].update(value)
        else:
            raise AIError(f"{key}: unknown setting.")
    _save(db, cfg)
    return public_config(db)


KEY_CHECK_CLIENT = None  # makes the httpx client a key is checked with (tests: a fake service)


def set_key(db, provider: str, key: str) -> dict:
    """Saves the key, then asks the service if it takes it, by listing the models with it: any
    text without spaces was "saved", and a wrong key only showed at the first task.
    check: "ok"; "refused" (kept all the same: a restricted OpenAI key may not list the models,
    yet do the tasks); or "unchecked" (no connection, or the address or account ID isn't in yet)."""
    if provider not in PROVIDERS or not PROVIDERS[provider]["key"]:
        raise AIError("This option doesn't use a key.")
    key = key.strip()
    if not key:   # it erased the saved key (removing one has its own route)
        raise AIError("Paste the key first.")
    if len(key) > 500 or any(c.isspace() for c in key):
        raise AIError("That doesn't look like a key.")
    db.set(f"secret.ai.{provider}", key)
    client = KEY_CHECK_CLIENT() if KEY_CHECK_CLIENT else None
    try:
        list_models(listing_target(db, get_config(db), provider), client=client)
    except AIError as exc:
        return {"ok": True, "check": "refused" if exc.code == "key" else "unchecked", "detail": exc.message}
    except Exception as exc:  # only a check: the key is saved whatever happens here
        return {"ok": True, "check": "unchecked", "detail": type(exc).__name__}
    finally:
        if client:
            client.close()
    return {"ok": True, "check": "ok"}


def _key(db, provider: str) -> str:
    return db.get(f"secret.ai.{provider}") or ""


def public_config(db) -> dict:
    """The configuration for the UI: never the keys themselves, only whether one is saved."""
    cfg = get_config(db)
    cfg["keys"] = {p: bool(_key(db, p)) for p, info in PROVIDERS.items() if info["key"]}
    cfg["chatgpt"] = chatgpt.summary(db)
    cfg["providers"] = PROVIDERS
    cfg["online"] = is_online(cfg)
    cfg["may_train"] = may_train(cfg)
    return cfg


def may_train(cfg: dict, provider: str | None = None) -> str:
    """Why the chosen service might keep or train on what it gets ("" when we know of no reason).
    From the services' own terms (Nov 2026): Mistral's free mode trains unless the user opts out;
    Google's free Gemini quota is used to improve its products; OpenRouter's free models are run by
    companies with their own data policies; an unknown online service could do anything."""
    provider = provider or cfg["provider"]
    if not is_online(cfg, provider):
        return ""
    model = cfg["models"].get(provider, "")
    if provider in ("mistral", "gemini"):
        return provider
    if provider == "openrouter" and openrouter_free(model):
        return "openrouter_free"
    if provider == "custom":
        return "custom"
    return ""


# ---------------------------------------------------------------------------
# Resolving the choice into something to call
# ---------------------------------------------------------------------------

def is_online(cfg: dict, provider: str | None = None) -> bool:
    provider = provider or cfg["provider"]
    info = PROVIDERS.get(provider)
    if not info:
        return False
    if info["online"] == "url":
        return not is_local_url(cfg["custom_url"] or "https://x")
    return bool(info["online"])


def target(db, cfg: dict, provider: str | None = None, start_local: bool = True) -> Target:
    provider = provider or cfg["provider"]
    if provider == "none" or provider not in PROVIDERS:
        raise AIError("No AI is set up. Open AI setup to pick one.", "no_ai")
    info = PROVIDERS[provider]
    online = is_online(cfg, provider)
    if provider == "local":
        model = cfg["local"]["model"]
        if not model:
            raise AIError("Pick a model for the AI on this computer in AI setup.", "no_model")
        if not start_local:
            return Target("local", "openai", "", model, "", False)
        base, key = engine.ENGINE.ensure(model, cfg["local"]["accel"])
        return Target("local", "openai", base, model, key, False)
    model = cfg["models"].get(provider, "")
    if provider == "chatgpt":
        if not model:
            _no_model()
        try:
            token = chatgpt.access_token(db)
        except chatgpt.SignInError as exc:
            raise AIError("Sign in with ChatGPT again in AI setup (" + str(exc) + ").", "key") from None
        return Target("chatgpt", "chatgpt", info["base_url"], model, token, True)
    key = _key(db, provider)
    if info["key"] is True and not key:
        raise AIError("Add your key for this AI service in AI setup.", "key")
    base = _base_url(cfg, provider)
    if not base:
        if provider == "cloudflare":
            raise AIError("Add your Cloudflare account ID in AI setup.", "account")
        raise AIError("Add the address of the AI service in AI setup.", "no_model")
    if not model:
        _no_model()
    return Target(provider, info["kind"], base, model, key, online)


def _base_url(cfg: dict, provider: str) -> str:
    """The service's address: typed by the user (custom), or with their Cloudflare account ID in it."""
    info = PROVIDERS[provider]
    if provider == "custom":
        return cfg["custom_url"]
    if "{account}" in info["base_url"]:
        acc = cfg.get("cloudflare_account") or ""
        return info["base_url"].replace("{account}", acc) if acc else ""
    return info["base_url"]


def _no_model():
    raise AIError("Pick a model in AI setup.", "no_model")


def listing_target(db, cfg: dict, provider: str) -> Target:
    """Like target(), but no model is needed yet (for listing the models)."""
    info = PROVIDERS[provider]
    if provider == "chatgpt":
        try:
            return Target("chatgpt", "chatgpt", info["base_url"], "", chatgpt.access_token(db), True)
        except chatgpt.SignInError:
            raise AIError("Sign in with ChatGPT first.", "key") from None
    base = _base_url(cfg, provider)
    if not base:
        if provider == "cloudflare":
            raise AIError("Add your Cloudflare account ID first.", "account")
        raise AIError("Add the address of the AI service first.", "no_model")
    key = _key(db, provider)
    if info["key"] is True and not key:
        raise AIError("Add your key first.", "no_key")
    return Target(provider, info["kind"], base, "", key, is_online(cfg, provider))


# ---------------------------------------------------------------------------
# Background jobs
# ---------------------------------------------------------------------------

class Jobs:
    """One AI job at a time (a local engine does one request at a time anyway)."""

    def __init__(self):
        self._lock = threading.Lock()
        self.jobs: dict[str, dict] = {}

    def busy(self) -> bool:
        return any(j["state"] == "running" for j in self.jobs.values())

    def running(self) -> dict | None:
        """The task still running, if any (a page reloaded meanwhile picks it up again)."""
        job = next((j for j in self.jobs.values() if j["state"] == "running"), None)
        return self.get(job["id"]) if job else None

    def start(self, kind: str, fn, about=None) -> dict:
        """about: what the task is for (a job's id), so a reloaded page can show its progress."""
        with self._lock:
            if self.busy():
                raise AIError("The AI is still busy with another task. Wait for it to finish.", "busy")
            job_id = uuid.uuid4().hex[:12]
            job = {"id": job_id, "kind": kind, "state": "running", "done": 0, "total": 0, "result": None,
                   "error": "", "code": "", "wait": 0, "started": time.time(), "about": about}
            # Keep only recent jobs.
            for old in [k for k, j in self.jobs.items() if j["state"] != "running"][:-10]:
                del self.jobs[old]
            self.jobs[job_id] = job

        def runner():
            try:
                result = fn(job)
                if not job.get("cancelled"):
                    job["result"], job["state"] = result, "done"
            except Cancelled:
                pass
            except AIError as exc:
                if job.get("cancelled"):
                    return
                job.update(state="error", error=str(exc), code=exc.code)
            except engine.EngineError as exc:
                job.update(state="error", error=str(exc), code="engine")
            except Exception as exc:  # e.g. the app was locked during the job
                if "closed database" in str(exc).lower():   # it was: say so, not "ProgrammingError: …"
                    job.update(state="error", error="The app was locked while this was running. Run it again.", code="locked")
                else:
                    job.update(state="error", error=f"{type(exc).__name__}: {exc}", code="error")

        threading.Thread(target=runner, daemon=True).start()
        return dict(job)

    def cancel(self, job_id: str) -> dict:
        """Stops waiting for a running task (there was no way to): it shows as cancelled at once and
        frees the AI for the next task; its work stops at the next answer, before anything is saved."""
        job = self.jobs.get(job_id)
        if job is None:
            raise KeyError(job_id)
        if job["state"] == "running":
            job.update(cancelled=True, state="cancelled")
        return dict(job)

    def get(self, job_id: str) -> dict:
        job = self.jobs.get(job_id)
        if job is None:
            raise KeyError(job_id)
        return dict(job) | timing(job)


JOBS = Jobs()


class Cancelled(BaseException):   # not an Exception: "except Exception" handlers let it through
    """The person pressed Cancel: the task stops at the next answer, before anything is saved."""


def _recorder(db, t: Target, task: str, job: dict | None = None):
    if job is not None:
        job["local"] = not t.online     # the "can take a few minutes on this computer" note is for local AI only
    def on_reply(_step, reply, ok):
        if reply is None:
            usage.record(db, t.provider, t.model, task, 0, 0, None, t.online, ok=False)
        else:
            usage.record(db, t.provider, t.model, task, reply.tokens_in, reply.tokens_out, reply.cost, t.online, ok)
        if job is not None and job.get("cancelled"):
            raise Cancelled()
    return on_reply


def consent_preview(cfg: dict, provider: str, ad_text: str) -> dict:
    text, cut = read_ad.prepare(ad_text, True)
    return {"provider": provider, "model": cfg["models"].get(provider, ""), "task": "read_ad",
            "sent": text, "cut": cut, "requests": len(read_ad.STEPS)}


def check_consent(db, cfg: dict, task: str, consent: str, preview) -> None:
    """Online only. consent: "" (use the saved choice), "once" or "always".

    Ask the first time, then the user decides: "once" asks again next time, "always" is saved
    (changeable in AI setup). Personal data going to a service that may keep or train on it is
    asked separately, with a warning, and its own saved choice per kind of service."""
    if not is_online(cfg):
        return
    risk = may_train(cfg)
    personal = TASK_INFO[task]["personal"] and bool(risk)
    key = f"{task}|{risk}" if personal else task
    if cfg["consent"].get(key) == "always" or consent in ("once", "always"):
        if consent == "always":
            cfg["consent"][key] = "always"
            _save(db, cfg)
        return
    raise ConsentNeeded(preview() | {"training": risk, "personal": personal})


def _waiter(job: dict) -> Waiter:
    """Shows "the service asked to wait: N s" in the job while waiting after a 429.
    "waited" counts those seconds, so they don't count as the AI being slow."""
    def on_wait(seconds):
        job["wait"] = seconds
        if seconds > 0:
            job["waited"] = job.get("waited", 0) + 1
    return Waiter(on_wait=on_wait)


# ---------------------------------------------------------------------------
# Progress and time left
# ---------------------------------------------------------------------------
# Each run measures how long each step took with this AI (on this computer, for the local AI)
# and keeps an average that follows the latest runs. The next run uses it to show "about
# 1 min 20 s left". The first run with a new AI only shows the time so far.

SPEED_WEIGHT = 0.4  # how much the newest run counts in the average


def speed_key(cfg: dict) -> str:
    """Speed is kept per AI: the model, and for the local AI also processor or graphics card."""
    p = cfg["provider"]
    if p == "local":
        return f"local|{cfg['local']['model']}|{cfg['local']['accel']}"
    return f"{p}|{cfg['models'].get(p, '')}"


def _engine_ready(cfg: dict) -> bool:
    """The local engine already runs with this model, so there is no start-up step."""
    e = engine.ENGINE
    return e.running() and e.model_id == cfg["local"]["model"] and e.accel == cfg["local"]["accel"]


def _step_names(cfg: dict, n_steps: int) -> list[str]:
    names = [f"read_ad:{i % len(read_ad.STEPS)}" for i in range(n_steps)]
    if cfg["provider"] == "local" and not _engine_ready(cfg):
        names.insert(0, "engine")
    return names


class Clock:
    """Times the steps of an AI job and puts what the progress bar needs into the job:
    step (now), step_at (when it began), plan (expected seconds per step, or None the first
    time), phase ("engine" or "work"), n and of (for "step n of of")."""

    def __init__(self, db, job: dict, key: str, names: list[str], size: int):
        self.db, self.job, self.key, self.names, self.size = db, job, key, names, size
        self.took: dict[str, list[float]] = {}
        known = get_config(db).get("speed", {}).get(key) or {}
        steps, chars = known.get("steps") or {}, known.get("chars") or 0
        # Longer ads take longer (more to read and more to write): roughly, not exactly.
        scale = min(3.0, max(0.6, 0.5 + 0.5 * size / chars)) if chars else 1.0
        plan = [steps[n] * (1.0 if n == "engine" else scale) if n in steps else None for n in names]
        job.update(total=len(names), plan=None if None in plan else plan)
        self._enter(0)

    def _enter(self, i: int) -> None:
        cur = min(i, len(self.names) - 1)
        work = sum(1 for n in self.names if n != "engine")
        self.job.update(done=i, step=cur, step_at=time.time(), waited_at=self.job.get("waited", 0),
                        phase="engine" if self.names[cur] == "engine" else "work",
                        n=max(1, min(work, sum(1 for n in self.names[:cur + 1] if n != "engine"))), of=work)

    def at(self, i: int) -> None:
        """Step i begins (i == len(names): all done). Only a step that ran to its end is timed."""
        prev = self.job["step"]
        if i == prev + 1:
            waited = self.job.get("waited", 0) - self.job["waited_at"]
            self.took.setdefault(self.names[prev], []).append(max(0.0, time.time() - self.job["step_at"] - waited))
        self._enter(i)

    def save(self) -> None:
        """Folds this run's times into the saved averages."""
        fresh = get_config(self.db)
        known = fresh.setdefault("speed", {}).setdefault(self.key, {"chars": 0, "steps": {}})
        saved = False
        for name, secs in self.took.items():
            s = sum(secs) / len(secs)
            if name == "engine" and s < 1:
                continue  # it was already running: not a real start-up time
            old = known["steps"].get(name)
            known["steps"][name] = round(s if old is None else old + SPEED_WEIGHT * (s - old), 1)
            saved = True
        if not saved:
            return
        c = known.get("chars") or 0
        known["chars"] = round(self.size if not c else c + SPEED_WEIGHT * (self.size - c))
        _save(self.db, fresh)


def ran_on(cfg: dict, t: Target) -> dict:
    """Where the AI ran: the online service and model, or (local) which chip, from llama.cpp's log."""
    if cfg["provider"] != "local":
        return {"service": t.provider, "model": t.model}
    return dict(engine.ENGINE.ran_on or {"accel": cfg["local"]["accel"], "vulkan": False, "devices": [], "layers": None})


def check_card(db) -> dict:
    """Looks for a graphics card with llama.cpp's own device list, and recommends processor or
    graphics card and a model size. Kept in the configuration so setup can show it again."""
    devices = engine.list_devices()
    result = {"devices": devices, "recommended": catalog.recommend_with_card(catalog.total_ram_bytes(), devices),
              "at": datetime.now().isoformat(timespec="minutes")}
    fresh = get_config(db)
    fresh["card_check"] = result
    _save(db, fresh)
    return result


def timing(job: dict) -> dict:
    """For the progress bar: seconds so far, about how many are left (None when this AI's
    speed isn't known yet), how far along it is (0 to 1), and whether it's slower than usual."""
    now = time.time()
    out = {"elapsed": int(now - job.get("started", now)), "left": None, "fraction": None, "slow": False}
    plan = job.get("plan")
    if job.get("state") != "running" or not plan or "step" not in job:
        return out
    i = job["step"]
    in_step = max(0.0, now - job["step_at"] - (job.get("waited", 0) - job.get("waited_at", 0)))
    cur = plan[i]
    out["left"] = int(max(cur - in_step, 0) + sum(plan[i + 1:]) + job.get("wait", 0) + 0.5)
    out["fraction"] = round(min(0.99, (sum(plan[:i]) + min(in_step, cur * 0.95)) / (sum(plan) or 1)), 3)
    out["slow"] = in_step > cur * 1.5 + 10
    return out


def start_read_ad(db, settings: dict, ad_text: str, consent: str = "", application_id: int | None = None) -> dict:
    """Starts reading an ad. consent: "" (use the saved choice), "once" or "always"."""
    cfg = get_config(db)
    ui_lang = settings.get("language", "en")
    if cfg["provider"] == "none":
        result = read_ad.code_only(ad_text, ui_lang)
        result["ad_read_id"] = save_ad_read(db, ad_text, result, application_id)
        return {"id": "", "kind": "read_ad", "state": "done", "done": 1, "total": 1, "result": result,
                "error": "", "code": ""}
    online = is_online(cfg)
    target(db, cfg, start_local=False)  # fail now (no model, no key...) rather than in the background,
    #                                     and before asking to send anything that couldn't be sent
    check_consent(db, cfg, "read_ad", consent, lambda: consent_preview(cfg, cfg["provider"], ad_text))

    def work(job):
        names = _step_names(cfg, len(read_ad.STEPS))
        clock = Clock(db, job, speed_key(cfg), names, len(read_ad.prepare(ad_text, online)[0]))
        t = target(db, cfg)  # may start the local engine: that's the first step
        base = 1 if names[0] == "engine" else 0
        clock.at(base)
        result = read_ad.run(t, ad_text, ui_lang, on_reply=_recorder(db, t, "read_ad", job),
                             on_step=lambda i: clock.at(base + i), waiter=_waiter(job))
        clock.at(len(names))
        clock.save()
        result["ad_read_id"] = save_ad_read(db, ad_text, result, application_id)
        return result
    return JOBS.start("read_ad", work, about=application_id)


def save_cv(db, text: str, filename: str, result: dict, info: dict | None = None) -> None:
    """The CV's text and its last reading, kept (encrypted, like everything) for the CV review."""
    db.set("cv.text", text)
    db.set("cv.read", json.dumps({"file": filename[:200], "at": datetime.now().isoformat(timespec="seconds"),
                                  "result": result, "info": info or {}}, ensure_ascii=False))


def start_read_cv(db, data: bytes, filename: str, consent: str = "") -> dict:
    """Reads the user's CV (PDF or Word) into a proposal for their profile. Nothing in the profile
    changes until the user picks what to keep. A CV is personal data: services that may keep or
    train on it get the warning and their own consent (TASK_INFO)."""
    text = read_cv.text_from_file(data, filename)
    info = read_cv.file_info(data, filename)
    cfg = get_config(db)
    if cfg["provider"] == "none":
        result = read_cv.code_only(text)
        save_cv(db, text, filename, result, info)
        return {"id": "", "kind": "read_cv", "state": "done", "done": 1, "total": 1, "result": result,
                "error": "", "code": ""}
    online = is_online(cfg)
    target(db, cfg, start_local=False)  # setup problems first, before asking to send anything
    sent, cut = read_ad.prepare(text, True)
    check_consent(db, cfg, "read_cv", consent, lambda: {
        "provider": cfg["provider"], "model": cfg["models"].get(cfg["provider"], ""), "task": "read_cv",
        "sent": sent, "cut": cut, "requests": len(read_cv.STEPS)})

    def work(job):
        names = [f"read_cv:{i}" for i in range(len(read_cv.STEPS))]
        if cfg["provider"] == "local" and not _engine_ready(cfg):
            names.insert(0, "engine")
        clock = Clock(db, job, speed_key(cfg), names, len(read_ad.prepare(text, online)[0]))
        t = target(db, cfg)
        base = 1 if names[0] == "engine" else 0
        clock.at(base)
        result = read_cv.run(t, text, on_reply=_recorder(db, t, "read_cv", job),
                             on_step=lambda i: clock.at(base + i), waiter=_waiter(job))
        clock.at(len(names))
        clock.save()
        # Suggested skills the user already said no to never come back (playbook).
        rejected = {s.lower() for s in json.loads(db.get("pref.cv_rejected_skills") or "[]")}
        result["suggested_skills"] = [s for s in result["suggested_skills"] if s["text"].lower() not in rejected]
        save_cv(db, text, filename, result, info)
        return result
    return JOBS.start("read_cv", work)


def start_translate_cv(db, lines: list[str], to: str, consent: str = "") -> dict:
    """CV builder: the CV's own lines in the other language, each one checked by code."""
    lines = [str(x).strip()[:600] for x in lines if str(x).strip()][:translate_cv.MAX_LINES]
    if not lines:
        raise AIError("No lines to translate.", "too_short")
    if to not in translate_cv.LANGS:
        raise AIError("Choose the language to translate into.", "too_short")
    cfg = get_config(db)
    if cfg["provider"] == "none":
        raise AIError("This needs an AI: set one up in AI setup.", "no_ai")
    target(db, cfg, start_local=False)
    sent = "\n".join(lines)
    batches = (len(lines) + translate_cv.BATCH - 1) // translate_cv.BATCH
    check_consent(db, cfg, "translate_cv", consent, lambda: {
        "provider": cfg["provider"], "model": cfg["models"].get(cfg["provider"], ""), "task": "translate_cv",
        "sent": sent, "cut": False, "requests": batches})

    def work(job):
        names = ["translate"] * batches
        if cfg["provider"] == "local" and not _engine_ready(cfg):
            names.insert(0, "engine")
        clock = Clock(db, job, speed_key(cfg), names, len(sent) // batches)
        t = target(db, cfg)
        base = 1 if names[0] == "engine" else 0
        clock.at(base)
        result = translate_cv.run(t, lines, to, on_reply=_recorder(db, t, "translate_cv", job),
                                  on_step=lambda i: clock.at(base + i), waiter=_waiter(job))
        clock.at(len(names))
        clock.save()
        return result
    return JOBS.start("translate_cv", work)


def start_rewrite_cv(db, lines: list[str], consent: str = "") -> dict:
    """CV review, "results": a suggested result-style version of each duty line (at most 5)."""
    lines = [str(x).strip()[:400] for x in lines if str(x).strip()][:rewrite_cv.MAX_LINES]
    if not lines:
        raise AIError("No lines to improve.", "too_short")
    cfg = get_config(db)
    if cfg["provider"] == "none":
        raise AIError("This needs an AI: set one up in AI setup.", "no_ai")
    target(db, cfg, start_local=False)
    sent = "\n".join(lines)
    check_consent(db, cfg, "rewrite_cv", consent, lambda: {
        "provider": cfg["provider"], "model": cfg["models"].get(cfg["provider"], ""), "task": "rewrite_cv",
        "sent": sent, "cut": False, "requests": len(lines)})

    def work(job):
        names = ["rewrite"] * len(lines)
        if cfg["provider"] == "local" and not _engine_ready(cfg):
            names.insert(0, "engine")
        clock = Clock(db, job, speed_key(cfg), names, len(sent) // len(lines))
        t = target(db, cfg)
        base = 1 if names[0] == "engine" else 0
        clock.at(base)
        result = rewrite_cv.run(t, lines, on_reply=_recorder(db, t, "rewrite_cv", job),
                                on_step=lambda i: clock.at(base + i), waiter=_waiter(job))
        clock.at(len(names))
        clock.save()
        return result
    return JOBS.start("rewrite_cv", work)


def can_prompt(cfg: dict) -> bool:
    """"Write my CV from a prompt" is only for capable models: self-test "good", and online or the big local one."""
    p = cfg["provider"]
    name = cfg["local"]["model"] if p == "local" else cfg["models"].get(p, "")
    test = cfg["selftest"].get(f"{p}|{name}") or {}
    return test.get("level") == "good" and (is_online(cfg) or "9b" in (name or ""))


def start_cv_prompt(db, model: dict, wish: str, source: str, allowed: bool, consent: str = "") -> dict:
    """"Write my CV from a prompt" (capable models only: `allowed` comes from the builder's check)."""
    if not allowed:
        raise AIError("This needs a capable AI: one whose self-test says good, online or the big local model.", "no_ai")
    if not wish.strip():
        raise AIError("Write what CV you want.", "too_short")
    cfg = get_config(db)
    target(db, cfg, start_local=False)
    sent = cv_prompt.listing(model) + "\n\n" + wish.strip()[:1500]
    check_consent(db, cfg, "cv_prompt", consent, lambda: {
        "provider": cfg["provider"], "model": cfg["models"].get(cfg["provider"], ""), "task": "cv_prompt",
        "sent": sent, "cut": False, "requests": 1})

    def work(job):
        names = ["cv_prompt"]
        if cfg["provider"] == "local" and not _engine_ready(cfg):
            names.insert(0, "engine")
        clock = Clock(db, job, speed_key(cfg), names, len(sent))
        t = target(db, cfg)
        clock.at(1 if names[0] == "engine" else 0)
        result = cv_prompt.run(t, model, wish, source, on_reply=_recorder(db, t, "cv_prompt", job), waiter=_waiter(job))
        clock.at(len(names))
        clock.save()
        return result
    return JOBS.start("cv_prompt", work)


def _simple_job(db, cfg: dict, task: str, step: str, size: int, work_fn) -> dict:
    """One-request tasks: engine start (local) then the request, with progress and time left."""
    def work(job):
        names = [step]
        if cfg["provider"] == "local" and not _engine_ready(cfg):
            names.insert(0, "engine")
        clock = Clock(db, job, speed_key(cfg), names, size)
        t = target(db, cfg)
        clock.at(1 if names[0] == "engine" else 0)
        result = work_fn(t, _recorder(db, t, task, job), _waiter(job))
        clock.at(len(names))
        clock.save()
        return result
    return JOBS.start(task, work)


def start_fit_check(db, application_id: int, consent: str = "") -> dict:
    """Fit check with AI: code's checklist first, then the AI may confirm "missing"/"unclear"
    requirements with a line of the user's CV (code checks the line is really there)."""
    from .. import fit, store
    cfg = get_config(db)
    if cfg["provider"] == "none":
        raise AIError("This needs an AI: set one up in AI setup.", "no_ai")
    app = store.get_application(db, application_id)
    profile = store.get_profile(db)
    cv_text = db.get("cv.text") or ""
    result = fit.check(profile, cv_text, app, ad_read_for(db, application_id), store.get_settings(db).get("dealbreakers"))
    lines = fit._source(profile, cv_text)
    items = fit_check.to_check(result)
    if not items:
        return {"done_now": True, "result": save_fit(db, application_id, dict(result, ai={"checked": 0, "met": 0, "related": 0}))}
    target(db, cfg, start_local=False)
    sent = fit_check.user_text(items, lines)
    check_consent(db, cfg, "fit_check", consent, lambda: {
        "provider": cfg["provider"], "model": cfg["models"].get(cfg["provider"], ""), "task": "fit_check",
        "sent": sent, "cut": False, "requests": 1})
    return _simple_job(db, cfg, "fit_check", "fit_check", len(sent), lambda t, rec, wait: {
        "result": save_fit(db, application_id, fit_check.run(t, result, lines, on_reply=rec, waiter=wait))})


def save_fit(db, application_id: int, result: dict) -> dict:
    db.set(f"fit.{application_id}", json.dumps({"at": datetime.now().isoformat(timespec="seconds"), "result": result}))
    return result


def start_ask(db, question: str, consent: str = "") -> dict:
    """Ask the AI about your own job search: code picks the records, the AI answers from them only."""
    from .. import store
    question = (question or "").strip()
    if len(question) < 3:
        raise AIError("Write a question.", "too_short")
    if len(question) > 2000:   # anything longer went to the AI as it was (cost, and the model's room)
        raise AIError("That question is too long: 2000 characters at most.", "too_long")
    cfg = get_config(db)
    if cfg["provider"] == "none":
        raise AIError("This needs an AI: set one up in AI setup.", "no_ai")
    target(db, cfg, start_local=False)
    settings = store.get_settings(db)
    today = date.today()
    recs = ask.records(db, question, today, ask.MAX_CONTEXT["online" if is_online(cfg) else "local"])
    sent = ask.context_text(recs) + "\n\n" + question[:ask.MAX_QUESTION]
    check_consent(db, cfg, "ask", consent, lambda: {
        "provider": cfg["provider"], "model": cfg["models"].get(cfg["provider"], ""), "task": "ask",
        "sent": sent, "cut": False, "requests": 1})
    lang = read_ad.LANG_NAMES.get(settings["language"], "English")
    return _simple_job(db, cfg, "ask", "ask", len(sent), lambda t, rec, wait: ask.run(
        t, db, question, lang, settings.get("ask_style") or "short", today, on_reply=rec, waiter=wait, recs=recs))


def start_star(db, question: str, base: str, notes: str, consent: str = "") -> dict:
    """Interview prep: the user's own words in STAR order (code drops anything new)."""
    from .. import store
    base, notes = str(base or "").strip()[:400], str(notes or "").strip()[:1500]
    if len((base + " " + notes).split()) < 5:
        raise AIError("Write a few lines about what happened first.", "too_short")
    cfg = get_config(db)
    if cfg["provider"] == "none":
        raise AIError("This needs an AI: set one up in AI setup.", "no_ai")
    target(db, cfg, start_local=False)
    sent = f"{star.QUESTION_TEXT.get(question, question)}\n{base}\n{notes}"
    check_consent(db, cfg, "star", consent, lambda: {
        "provider": cfg["provider"], "model": cfg["models"].get(cfg["provider"], ""), "task": "star",
        "sent": sent, "cut": False, "requests": 1})
    lang = read_ad.LANG_NAMES.get(store.get_settings(db)["language"], "English")
    return _simple_job(db, cfg, "star", "star", len(sent), lambda t, rec, wait: star.run(
        t, question, base, notes, lang, on_reply=rec, waiter=wait))


def start_mock_coach(db, session_id: str, qid: str, consent: str = "") -> dict:
    """Mock interview: one honest tip for an answer, and the follow-up worded (when code asked for one)."""
    from .. import mock
    cfg = get_config(db)
    if cfg["provider"] == "none":
        raise AIError("This needs an AI: set one up in AI setup.", "no_ai")
    s = mock.get(db, session_id)
    q = next(x for x in s["questions"] if x["id"] == qid)
    rec = s["answers"].get(qid) or {}
    if not rec.get("answer"):
        raise AIError("Answer the question first.", "too_short")
    failed = [c["id"] for c in rec.get("checks", []) if not c["ok"]]
    follow = rec.get("follow_kind") if not rec.get("follow_answer") else None
    source = mock.user_source(db)
    target(db, cfg, start_local=False)
    sent = f"{source[:3000]}\n\n{q['text']}\n\n{rec['answer']}"
    check_consent(db, cfg, "mock_coach", consent, lambda: {
        "provider": cfg["provider"], "model": cfg["models"].get(cfg["provider"], ""), "task": "mock_coach",
        "sent": sent, "cut": len(source) > 3000, "requests": 1})
    lang = read_ad.LANG_NAMES.get("pt-PT" if s["lang"] == "pt" else "en", "English")

    def work(t, rec_, wait):
        out = mock_coach.run(t, q["text"], rec["answer"], failed, follow, source, lang, on_reply=rec_, waiter=wait)
        return mock.set_coach(db, session_id, qid, out["tip"], out["tip_dropped"], out["follow_text"] or None)
    return _simple_job(db, cfg, "mock_coach", "mock_coach", len(sent), work)


def start_letter(db, application_id: int, lang: str, gap_mode: str, consent: str = "") -> dict:
    """Cover letter worded by the AI from the facts code picked (code's letter is the fallback per part)."""
    from .. import letters
    cfg = get_config(db)
    if cfg["provider"] == "none":
        raise AIError("This needs an AI: set one up in AI setup.", "no_ai")
    f = letters.facts(db, application_id, lang, gap_mode)
    draft = letters.template(f)
    target(db, cfg, start_local=False)
    sent = letter.facts_text(f) + "\n\n" + json.dumps(draft, ensure_ascii=False)
    check_consent(db, cfg, "letter", consent, lambda: {
        "provider": cfg["provider"], "model": cfg["models"].get(cfg["provider"], ""), "task": "letter",
        "sent": sent, "cut": False, "requests": 1})

    def work(t, rec, wait):
        out = letter.run(t, f, draft, on_reply=rec, waiter=wait)
        # "Worded by the AI" only if the AI's wording was kept somewhere: with nothing usable back,
        # it is the app's own letter (it was labelled as the AI's).
        saved = letters.save(db, application_id, {"lang": lang, "gap_mode": gap_mode, "parts": out["parts"],
                                                  "by": "ai" if out.get("worded") else "code"})
        return {"letter": saved, "dropped": out["dropped"], "warnings": letters.warnings(out["parts"], lang, letters.names(db, application_id))}
    return _simple_job(db, cfg, "letter", "letter", len(sent), work)


def start_mail_check(db, email_id: int, consent: str = "") -> dict:
    """One email the rules couldn't place: what kind of reply it is (code checks the AI's quote)."""
    from .. import mail
    cfg = get_config(db)
    if cfg["provider"] == "none":
        raise AIError("This needs an AI: set one up in AI setup.", "no_ai")
    e = db.row("SELECT * FROM emails WHERE id = ?", (email_id,))
    if not e:
        raise AIError("That email isn't kept by the app.", "too_short")
    target(db, cfg, start_local=False)
    sent = mail_check.text_for(e)
    check_consent(db, cfg, "mail_check", consent, lambda: {
        "provider": cfg["provider"], "model": cfg["models"].get(cfg["provider"], ""), "task": "mail_check",
        "sent": sent, "cut": len(e["body"]) > 2500, "requests": 1})

    def work(t, rec, wait):
        out = mail_check.run(t, e, on_reply=rec, waiter=wait)
        db.write("UPDATE emails SET kind = ?, kind_by = 'ai', quote = ? WHERE id = ?", (out["kind"], out["quote"], email_id))
        if mail.choices(db)["replies"] == "auto_update" and out["kind"] in ("info", "interview", "offer", "rejection"):
            mail.apply(db, email_id)
        return {**out, "email": db.row("SELECT id, kind, quote, status, action FROM emails WHERE id = ?", (email_id,))}
    return _simple_job(db, cfg, "mail_check", "mail_check", len(sent), work)


def start_research(db, application_id: int, consent: str = "") -> dict:
    """Company research summary: from the pages code gathered for this job, nothing else."""
    from .. import people, store
    cfg = get_config(db)
    if cfg["provider"] == "none":
        raise AIError("This needs an AI: set one up in AI setup.", "no_ai")
    data = people.research(db, application_id)
    if not data or not data.get("sources"):
        raise AIError("There's nothing to summarise yet: gather the pages first.", "too_short")
    target(db, cfg, start_local=False)
    sent = research.sources_text(data)
    check_consent(db, cfg, "research", consent, lambda: {
        "provider": cfg["provider"], "model": cfg["models"].get(cfg["provider"], ""), "task": "research",
        "sent": sent, "cut": len(sent) >= research.TOTAL, "requests": 1})
    lang = "pt-PT" if store.get_settings(db).get("language") == "pt-PT" else "en"

    def work(t, rec, wait):
        out = research.run(t, data, lang, on_reply=rec, waiter=wait)
        return {"research": people.save_research(db, application_id, dict(data, summary=out))}
    return _simple_job(db, cfg, "research", "research", len(sent), work)


def start_selftest(db, settings: dict) -> dict:
    """Only the made-up ads are sent, so no consent is asked."""
    cfg = get_config(db)
    target(db, cfg, start_local=False)

    def work(job):
        # The self-test does the same steps as reading an ad, so it also teaches the app this AI's speed.
        names = _step_names(cfg, len(selftest.CASES) * len(read_ad.STEPS))
        size = sum(len(c["ad"]) for c in selftest.CASES) // len(selftest.CASES)
        clock = Clock(db, job, speed_key(cfg), names, size)
        t = target(db, cfg)
        base = 1 if names[0] == "engine" else 0
        clock.at(base)
        started = time.time()
        result = selftest.run_selftest(t, settings.get("language", "en"), on_reply=_recorder(db, t, "selftest", job),
                                       on_progress=lambda d, _n: clock.at(base + d), waiter=_waiter(job))
        clock.at(len(names))
        clock.save()
        # What ran it and how fast, in plain words in the report (users can't read btop or logs).
        result["seconds_per_ad"] = round((time.time() - started) / len(selftest.CASES))
        result["ran_on"] = ran_on(cfg, t)
        fresh = get_config(db)
        fresh["selftest"][f"{t.provider}|{t.model}"] = {k: result[k] for k in
                                                        ("score", "level", "passed", "total", "seconds_per_ad", "ran_on")} \
            | {"at": datetime.now().isoformat(timespec="minutes")}
        _save(db, fresh)
        return result
    return JOBS.start("selftest", work)


# ---------------------------------------------------------------------------
# Saved ad reads (kept with the job, for interviews)
# ---------------------------------------------------------------------------

def save_ad_read(db, ad_text: str, result: dict, application_id: int | None) -> int:
    # Ads read but never saved as a job are cleaned up after a week.
    week_ago = (datetime.now() - timedelta(days=7)).isoformat(timespec="seconds")
    db.write("DELETE FROM ad_reads WHERE application_id IS NULL AND created_at < ?", (week_ago,))
    return db.write("INSERT INTO ad_reads (application_id, created_at, provider, model, ad_text, result) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (application_id, datetime.now().isoformat(timespec="seconds"), result.get("provider", ""),
                     result.get("model", ""), ad_text, json.dumps(result)))


def link_ad_read(db, ad_read_id: int, application_id: int) -> None:
    db.write("UPDATE ad_reads SET application_id = ? WHERE id = ? AND (application_id IS NULL OR application_id = ?)",
             (application_id, ad_read_id, application_id))


def ad_read_for(db, application_id: int) -> dict | None:
    row = db.row("SELECT id, created_at, provider, model, ad_text, result FROM ad_reads "
                 "WHERE application_id = ? ORDER BY id DESC LIMIT 1", (application_id,))
    if not row:
        return None
    row["result"] = json.loads(row["result"])
    return row
