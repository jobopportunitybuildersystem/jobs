# SPDX-License-Identifier: AGPL-3.0-or-later
"""The local HTTP API and the web UI.

Who can talk to the core:
  * It listens on 127.0.0.1 only, so nothing outside this computer can reach it.
  * Every /api call must carry the launch token (header X-Jobs-Token). The desktop
    shell creates a fresh random token at each start and hands it to the window.
    Other programs and web pages open in your browser don't have it.
  * The Host header must be 127.0.0.1 or localhost. This blocks "DNS rebinding",
    where a web page tricks the browser into calling a local service by name.
  * No CORS headers are sent, so other websites can't read any answer.

Login flow (one login mode, picked at setup):
  setup:   /api/setup/begin -> (/api/setup/key) -> /api/setup/finish
  unlock:  /api/unlock (or /api/unlock/recovery) -> (/api/unlock/totp) -> unlocked
"""

from __future__ import annotations

import secrets
import shutil
import time
from datetime import datetime
from importlib.resources import files
from pathlib import Path
from threading import Lock

import pyotp
import segno
from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel

from . import __version__, build_info, fido, prefs, store
from .db import DB_FILE_NAME, Database, DatabaseError
from .paths import data_dir
from .routes import add_data_routes
from .vault import LOGIN_MODES, Vault, VaultError, new_data_key, new_recovery_key

MIN_PASSWORD_LEN = 12  # long passphrases beat complex short ones; no other rules
TOTP_MAX_TRIES = 5  # wrong codes in a row before the app locks again
# After the app locks again on wrong codes, the next try waits this long, doubling each time
# up to TOTP_MAX_WAIT; only a full unlock (every step passed) starts it again from the beginning.
TOTP_LOCKOUT_WAIT = 30
TOTP_MAX_WAIT = 15 * 60
clock = time.time  # the wall clock the authenticator codes follow (tests move it)


def totp_step(secret: str, code: str, now: float) -> int | None:
    """The time step (30-second window) whose code this is: this one, or the one before or
    after it for a phone clock that is a little off. None when it's none of them."""
    totp = pyotp.TOTP(secret)
    code = (code or "").strip()
    step = int(now) // totp.interval
    for s in (step, step - 1, step + 1):
        if pyotp.utils.strings_equal(code, totp.at(s * totp.interval)):
            return s
    return None


# Files in jobs_core/ui are served by name; only these types, nothing else.
UI_TYPES = {".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".json": "application/json",
            ".svg": "image/svg+xml", ".png": "image/png", ".woff2": "font/woff2", ".ttf": "font/ttf", ".txt": "text/plain"}
SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


# ---------------------------------------------------------------------------
# Request bodies
# ---------------------------------------------------------------------------

class SetupBegin(BaseModel):
    login_mode: str
    password: str | None = None


class KeyRequest(BaseModel):
    pin: str | None = None


class SetupFinish(BaseModel):
    totp_code: str | None = None
    create_recovery: bool = False


class UnlockRequest(BaseModel):
    password: str | None = None
    pin: str | None = None


class RecoveryRequest(BaseModel):
    recovery_key: str


class TotpRequest(BaseModel):
    code: str


# ---------------------------------------------------------------------------
# Core state
# ---------------------------------------------------------------------------

class Core:
    """Everything the running core knows. One instance per process."""

    def __init__(self):
        self.folder = data_dir()
        self.vault = Vault(self.folder)
        if self.vault.exists():
            self.vault.load()
        self.db: Database | None = None
        self.totp_pending = False  # data decrypted, but the TOTP code is still required
        self.totp_tries = 0
        self.totp_lockouts = 0  # times wrong codes locked the app again since the last full unlock
        self.last_totp_step: int | None = None  # blocks reusing a code (the step it was for)
        self.pending_setup: dict | None = None
        # A recovery key shown at the end of the login step, kept in memory (never on disk) until
        # the person says they saved it: going Back or refreshing on that screen lost it for good.
        self.recovery_unseen: str | None = None
        self.failures = 0
        self.retry_at = 0.0
        self.lock = Lock()  # one login/setup step at a time

    @property
    def unlocked(self) -> bool:
        return self.db is not None and not self.totp_pending

    def start_over(self) -> Path:
        """Forgotten login: a new, empty J.O.B.S. Nothing is deleted. The login file and the
        encrypted database (with its journal files) move to old-data/<date and time>; still
        encrypted, so they stay unreadable without the old login, and can be put back if it
        turns up. Window preferences and the AI downloads stay."""
        self.lock_now()
        dest = self.folder / "old-data" / datetime.now().strftime("%Y-%m-%d-%H%M%S")
        dest.mkdir(parents=True)
        for f in list(self.folder.iterdir()):
            if f.is_file() and (f.name == Vault.FILE_NAME or f.name.startswith(DB_FILE_NAME)):
                shutil.move(str(f), str(dest / f.name))
        self.vault = Vault(self.folder)
        return dest

    # -- slowing down guessing --------------------------------------------
    # Argon2id is the real protection against guessing (it works even on a stolen
    # file). This in-app delay only stops someone hammering the login screen.

    def check_throttle(self) -> None:
        wait = self.retry_at - time.monotonic()
        if wait > 0:
            raise HTTPException(429, f"Too many attempts. Try again in {int(wait) + 1} s.")

    def failed(self) -> None:
        # The first two slips are free (a typo, then retyping quickly said "Too many attempts");
        # from the third on, the wait doubles up to a minute.
        self.failures += 1
        self.retry_at = time.monotonic() + (min(2 ** (self.failures - 2), 60) if self.failures >= 3 else 0)

    # -- opening and closing ----------------------------------------------

    def unlocked_fully(self) -> None:
        """Every step of the login passed: the slips so far are forgiven."""
        self.failures = 0
        self.totp_lockouts = 0

    def open_db(self, data_key: bytes) -> None:
        self.db = Database(self.folder / DB_FILE_NAME, data_key)
        lang = prefs.read(self.folder)["language"]
        if lang:  # the language may have changed while locked (it can be picked on the unlock screen)
            # The language picked before the login exists (setup's step 1, the unlock screen) is the
            # one to use: the encrypted settings started as English, and a refresh or reopen during
            # setup switched a Portuguese user to English for good.
            if store.get_settings(self.db).get("language") != lang:
                store.put_settings(self.db, {"language": lang})
            store.localise_default_goals(self.db, lang)
        # The login mode is read back from INSIDE the encrypted database, so editing
        # vault.json can't switch the TOTP step off.
        self.totp_pending = self.db.get("login_mode") == "password_totp"
        self.totp_tries = 0
        # With the code still to come, the right password alone forgives nothing: it used to, so
        # whoever knew the password could guess codes without ever waiting (5 a time, forever).
        if not self.totp_pending:
            self.unlocked_fully()

    def lock_now(self) -> None:
        # The local AI engine holds the model in memory: free it, and stop any sign-in in progress.
        from .ai import chatgpt, engine
        engine.ENGINE.stop()
        chatgpt.SIGN_IN.cancel()
        self.recovery_unseen = None
        if self.db is not None:
            self.db.close()
        self.db = None
        self.totp_pending = False


# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------

def create_app(launch_token: str, port: int) -> FastAPI:
    app = FastAPI(title="J.O.B.S. core", version=__version__, docs_url=None, redoc_url=None, openapi_url=None)
    core = Core()
    app.state.core = core
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if request.headers.get("host") not in allowed_hosts:
            return JSONResponse({"detail": "Host not allowed."}, status_code=403)
        path = request.url.path
        if path.startswith("/api/") and path != "/api/health":
            token = request.headers.get("x-jobs-token", "")
            # Bytes: a header with non-ASCII letters made compare_digest raise (a 500, not a 401).
            if not secrets.compare_digest(token.encode("utf-8", "replace"), launch_token.encode("utf-8")):
                return JSONResponse({"detail": "Missing or wrong launch token."}, status_code=401)
        response = await call_next(request)
        for name, value in SECURITY_HEADERS.items():
            response.headers[name] = value
        return response

    # -- UI -------------------------------------------------------------------

    def ui_route(item, media: str):
        def endpoint() -> Response:
            return Response(item.read_bytes(), media_type=media)

        return endpoint

    def add_ui(folder, prefix: str) -> None:
        # One fixed route per file that ships with the app, so no path from a request
        # is ever joined to a folder (no "../" tricks possible).
        for item in folder.iterdir():
            if item.is_dir():
                add_ui(item, f"{prefix}{item.name}/")
                continue
            media = UI_TYPES.get("." + item.name.rsplit(".", 1)[-1].lower())
            if media:
                path = "/" if prefix == "/" and item.name == "index.html" else prefix + item.name
                app.add_api_route(path, ui_route(item, media), methods=["GET"], include_in_schema=False)

    add_ui(files("jobs_core") / "ui", "/")

    # -- status ---------------------------------------------------------------

    @app.get("/api/health")
    def health():
        return {"ok": True, "app": "jobs-core", "version": __version__}

    @app.get("/api/status")
    def status():
        out = {
            "setup_done": core.vault.exists(),
            "login_mode": core.vault.login_mode,
            "has_recovery": core.vault.exists() and core.vault.has("recovery"),
            "recovery_unseen": core.unlocked and core.recovery_unseen is not None,
            "unlocked": core.unlocked,
            "totp_pending": core.totp_pending,
            "login_modes": LOGIN_MODES,
            "min_password_len": MIN_PASSWORD_LEN,
            "security_key": fido.available(),
            "build": {**build_info.info(), "version": __version__},   # Settings -> About (bug reports ask for it)
        }
        if core.unlocked:
            # Proof for the tester that the database really is SQLCipher-encrypted.
            out["encryption"] = {"cipher_version": core.db.cipher_version(), "data_folder": str(core.folder)}
        return out

    # -- setup ----------------------------------------------------------------

    def require_no_vault():
        if core.vault.exists():
            raise HTTPException(409, "Setup is already done.")

    @app.post("/api/setup/begin")
    def setup_begin(body: SetupBegin):
        with core.lock:
            require_no_vault()
            if body.login_mode not in LOGIN_MODES:
                raise HTTPException(400, "Unknown login mode.")
            needs_password = body.login_mode != "key_only"
            if needs_password and len(body.password or "") < MIN_PASSWORD_LEN:
                raise HTTPException(400, f"The password must have at least {MIN_PASSWORD_LEN} characters.")
            core.pending_setup = {
                "login_mode": body.login_mode,
                "password": body.password if needs_password else None,
                "data_key": new_data_key(),
            }
            out = {"next": "key" if body.login_mode in ("password_key", "key_only") else "finish"}
            if body.login_mode == "password_totp":
                secret = pyotp.random_base32()
                core.pending_setup["totp_secret"] = secret
                out["totp_secret"] = secret
                uri = pyotp.TOTP(secret).provisioning_uri(name="J.O.B.S.", issuer_name="Job Opportunity Builder System")
                out["totp_uri"] = uri
                out["totp_qr"] = segno.make(uri, error="m").svg_data_uri(scale=5)
            return out

    @app.post("/api/setup/key")
    def setup_key(body: KeyRequest):
        with core.lock:
            require_no_vault()
            p = core.pending_setup
            if not p or p["login_mode"] not in ("password_key", "key_only"):
                raise HTTPException(400, "Start setup first.")
            try:
                credential, prf_output = fido.enroll(require_uv=p["login_mode"] == "key_only", pin=body.pin)
            except fido.SecurityKeyError as exc:
                raise HTTPException(400, str(exc))
            p["credential"], p["prf_output"] = credential, prf_output
            return {"next": "finish"}

    @app.post("/api/setup/finish")
    def setup_finish(body: SetupFinish):
        with core.lock:
            require_no_vault()
            p = core.pending_setup
            if not p:
                raise HTTPException(400, "Start setup first.")
            mode = p["login_mode"]
            if mode in ("password_key", "key_only") and "prf_output" not in p:
                raise HTTPException(400, "Register the security key first.")
            if mode == "password_totp" and not pyotp.TOTP(p["totp_secret"]).verify(body.totp_code or "", valid_window=1):
                raise HTTPException(400, "That authenticator code is wrong. Check the time on this computer and try again.")

            data_key = p["data_key"]
            # Build the vault: which slots exist decides what can unlock the data.
            vault = Vault(core.folder)
            vault.login_mode = mode
            if mode in ("password", "password_totp"):
                vault.add_password_slot(data_key, p["password"])
            elif mode == "password_key":
                vault.add_key_slot(data_key, p["prf_output"], p["credential"], password=p["password"])
            else:  # key_only
                vault.add_key_slot(data_key, p["prf_output"], p["credential"])
            recovery_key = None
            if body.create_recovery:
                recovery_key = new_recovery_key()
                vault.add_recovery_slot(data_key, recovery_key)

            # Create the encrypted database first, then the vault, so a crash in
            # between never leaves a vault pointing at nothing.
            db = Database(core.folder / DB_FILE_NAME, data_key)
            db.set("login_mode", mode)
            if mode == "password_totp":
                db.set("totp_secret", p["totp_secret"])
            db.close()
            vault.save()
            core.vault = vault
            core.pending_setup = None
            core.open_db(data_key)
            core.totp_pending = False  # the code was just checked
            # The recovery key is never stored in the clear; it stays in memory until the person
            # confirms they saved it (/api/recovery/seen), so a refresh can show it again.
            core.recovery_unseen = recovery_key
            return {"recovery_key": recovery_key, "unlocked": True}

    # -- unlock ---------------------------------------------------------------

    def require_vault():
        if not core.vault.exists():
            raise HTTPException(409, "Run setup first.")

    @app.post("/api/unlock")
    def unlock(body: UnlockRequest):
        with core.lock:
            require_vault()
            core.check_throttle()
            mode = core.vault.login_mode
            try:
                if mode in ("password", "password_totp"):
                    data_key = core.vault.open_password(body.password or "")
                elif mode == "password_key":
                    if not body.password:
                        raise HTTPException(400, "Enter your password, then touch the key.")
                    cred = core.vault.slot("password+key").credential
                    data_key = core.vault.open_key(fido.evaluate(cred, body.pin), password=body.password)
                else:
                    cred = core.vault.slot("key").credential
                    data_key = core.vault.open_key(fido.evaluate(cred, body.pin))
                core.open_db(data_key)
            except (VaultError, DatabaseError) as exc:
                core.failed()
                raise HTTPException(401, str(exc))
            except fido.SecurityKeyError as exc:
                raise HTTPException(400, str(exc))
            return {"unlocked": core.unlocked, "totp_pending": core.totp_pending}

    @app.get("/api/recovery")
    def recovery_show():
        """The recovery key made last, while it hasn't been confirmed as saved."""
        with core.lock:
            if not core.unlocked:
                raise HTTPException(423, "The app is locked.")
            return {"recovery_key": core.recovery_unseen}

    @app.post("/api/recovery/seen")
    def recovery_seen():
        with core.lock:
            core.recovery_unseen = None
            return {"ok": True}

    @app.post("/api/recovery/new")
    def recovery_new(body: dict = Body(...)):
        """A new recovery key (the old one stops working). Needs the password: the data key is
        never kept in memory, so it is unwrapped again here."""
        with core.lock:
            if not core.unlocked:
                raise HTTPException(423, "The app is locked.")
            if core.vault.login_mode not in ("password", "password_totp"):
                raise HTTPException(400, "A new recovery key can be made here only with a password login.")
            core.check_throttle()
            try:
                data_key = core.vault.open_password(str(body.get("password") or ""))
            except VaultError:
                core.failed()
                raise HTTPException(401, "Wrong password.") from None
            core.failures = 0
            key = new_recovery_key()
            core.vault.slots = [s for s in core.vault.slots if s.kind != "recovery"]
            core.vault.add_recovery_slot(data_key, key)
            core.vault.save()
            core.recovery_unseen = key
            return {"recovery_key": key}

    @app.post("/api/unlock/recovery")
    def unlock_recovery(body: RecoveryRequest):
        with core.lock:
            require_vault()
            core.check_throttle()
            try:
                core.open_db(core.vault.open_recovery(body.recovery_key))
            except (VaultError, DatabaseError) as exc:
                core.failed()
                raise HTTPException(401, str(exc))
            # The recovery key replaces every other factor, TOTP included: it is the
            # way back in when the phone or the security key is lost.
            core.totp_pending = False
            core.unlocked_fully()
            return {"unlocked": True}

    @app.post("/api/unlock/totp")
    def unlock_totp(body: TotpRequest):
        with core.lock:
            if not core.totp_pending:
                raise HTTPException(400, "No authenticator code is needed now.")
            # The step the code belongs to, not the current one: a code is accepted for 30 s either
            # side (a phone clock a little off), so comparing the current step let the same code
            # in again during the next 30 s.
            step = totp_step(core.db.get("totp_secret"), body.code, clock())
            if step is not None and core.last_totp_step is not None and step <= core.last_totp_step:
                # The right code, used already (unlocking twice within 30 s): say so, and it isn't
                # a wrong try (it was called "Wrong code" and counted towards locking again).
                raise HTTPException(401, "That code was used already: wait for the next one on your phone.")
            if step is None:
                core.totp_tries += 1
                if core.totp_tries >= TOTP_MAX_TRIES:
                    core.lock_now()
                    core.totp_lockouts += 1
                    wait = min(TOTP_LOCKOUT_WAIT * 2 ** (core.totp_lockouts - 1), TOTP_MAX_WAIT)
                    core.retry_at = max(core.retry_at, time.monotonic() + wait)
                    raise HTTPException(401, f"Too many wrong codes. The app locked again: try again in {wait} s.")
                raise HTTPException(401, "Wrong code.")
            core.last_totp_step = step
            core.totp_pending = False
            core.unlocked_fully()
            return {"unlocked": True}

    @app.post("/api/lock")
    def lock():
        with core.lock:
            core.lock_now()
            return {"unlocked": False}

    @app.post("/api/start-over")
    def start_over(body: dict = Body(...)):
        """From the unlock screen, when the login is lost: see Core.start_over."""
        if body.get("confirm") is not True:
            raise HTTPException(400, "Confirm first.")
        with core.lock:
            if core.unlocked:
                raise HTTPException(409, "The app is unlocked: lock it first.")
            if not core.vault.exists():
                raise HTTPException(409, "There is nothing to start over from.")
            return {"moved_to": str(core.start_over())}

    add_data_routes(app, core)
    return app
