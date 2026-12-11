# SPDX-License-Identifier: AGPL-3.0-or-later
""""Continue with ChatGPT": use the AI included in the user's ChatGPT plan, with no API key.

This is OpenAI's official "Sign in with ChatGPT" for open-source and locally run apps
(developers.openai.com/siwc, token-sharing-open-source). It needs a ChatGPT Plus or Pro plan;
use counts against the plan's limits, which the user manages at chatgpt.com/settings/usage.

The flow (OAuth 2.0 with PKCE, as OpenAI's guide describes it):
1. The app opens auth.openai.com in the user's browser. The first time, it registers
   itself with client_id "dynamic_agent_client" and its name; OpenAI returns a client id
   for this installation.
2. The user signs in to ChatGPT there and allows J.O.B.S. to use the plan.
3. The browser comes back to a small one-time web server of the app on
   127.0.0.1:1455/auth/callback with a code, which the app exchanges for tokens.
4. The ID token is checked (signature, issuer, audience, expiry, nonce), and the plan
   permission "chatgpt.tokens.use.direct" must be in the granted scopes.
The tokens are kept only in the encrypted database. Signing out deletes them.
Nothing here can read the user's ChatGPT conversations: OpenAI doesn't grant that.
"""

from __future__ import annotations

import base64
import hashlib
import http.server
import json
import secrets
import sys
import threading
import time
import uuid
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import jwt

ISSUER = "https://auth.openai.com"
AUTHORIZE_URL = f"{ISSUER}/api/accounts/authorize"
TOKEN_URL = f"{ISSUER}/api/accounts/oauth/token"
DISCOVERY_URL = f"{ISSUER}/.well-known/openid-configuration"
RESOURCE = "https://api.openai.com/v1"
SCOPES = "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"
PLAN_SCOPE = "chatgpt.tokens.use.direct"
APP_NAME = "J.O.B.S."
CALLBACK_PORT = 1455          # OpenAI's example port; only the port may change between sign-ins
CALLBACK_PATH = "/auth/callback"
SIGN_IN_TIMEOUT = 1800        # seconds the one-time server waits for the browser: creating a
                              # new ChatGPT account (email code, name, birthday) can take a while
DB_RECORD = "secret.chatgpt"  # the credential record (in the encrypted database)
DB_HOST_ID = "chatgpt.host_id"
DB_CLIENT = "chatgpt.client_id"  # the client id OpenAI issued here, kept even when that sign-in failed
USAGE_URL = "https://chatgpt.com/settings/usage"


class SignInError(Exception):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(code)
        self.detail = detail  # OpenAI's own explanation, for the diagnostics file


# A refresh token OpenAI won't take any more (OpenAI's "Errors and recovery" page).
UNUSABLE_REFRESH = {"invalid_grant", "invalid_refresh_token", "token_expired", "refresh_token_expired",
                    "refresh_token_invalidated", "refresh_token_reused"}


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def host_id(db) -> str:
    """One id per installation, kept across sign-ins (OpenAI's "ext_agent_host_id")."""
    value = db.get(DB_HOST_ID)
    if not value:
        value = f"urn:uuid:{uuid.uuid4()}"
        db.set(DB_HOST_ID, value)
    return value


def load(db) -> dict | None:
    raw = db.get(DB_RECORD)
    return json.loads(raw) if raw else None


def summary(db) -> dict:
    rec = load(db)
    return {"signed_in": bool(rec), "email": rec.get("email", "") if rec else "", "usage_url": USAGE_URL}


class _Server(http.server.HTTPServer):
    # With "reuse address" on, Windows lets a second program listen on a port that is already in
    # use, and then either one may get the browser's answer (Microsoft calls it "indeterminate").
    # Off on Windows: a taken port fails, and another free port is used, as OpenAI allows.
    allow_reuse_address = sys.platform != "win32"


class _Callback(http.server.BaseHTTPRequestHandler):
    """Answers the one browser request that comes back from auth.openai.com."""

    def do_GET(self):  # noqa: N802 (the name is set by http.server)
        parts = urlsplit(self.path)
        if parts.path != CALLBACK_PATH:
            self.server.other_requests += 1
            self.send_error(404)
            return
        self.server.answers += 1
        result = {k: v[0] for k, v in parse_qs(parts.query).items()}
        # The code is exchanged before the browser gets its page, so the page says how it really
        # went (a Windows tester read "Signed in" while J.O.B.S. showed an error).
        ended, go_to = self.server.complete(result)
        self.server.result = result
        if go_to:  # OpenAI's recovery: a fresh sign-in, in this same browser tab
            self.send_response(302)
            self.send_header("Location", go_to)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        page = ("<!doctype html><meta charset=utf-8><title>J.O.B.S.</title>"
                "<body style='font-family:sans-serif;padding:3em'><h1>J.O.B.S.</h1><p>"
                + ("Signed in. You can close this window and go back to J.O.B.S." if ended == "done" else
                   "The sign-in didn't finish. Go back to J.O.B.S. to see why, and try again there.")
                + "</p></body>").encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(page)))
        self.end_headers()
        self.wfile.write(page)

    def log_message(self, *args):  # keep codes out of the logs
        pass


class SignIn:
    """One sign-in attempt at a time. start() gives the address to open; the UI polls state."""

    def __init__(self):
        self.state = {"state": "idle"}
        self._lock = threading.Lock()
        self._pending: dict | None = None   # the checked record, waiting to be saved by the API thread
        self._client: str | None = None     # an issued client id to keep ("" = forget it), same thread
        self._attempt = 0
        # The last sign-ins, for the diagnostics file: how each ended, never codes, tokens or emails.
        self.history: list[dict] = []

    def start(self, db, client_factory=httpx.Client) -> str:
        with self._lock:
            if self.state.get("state") == "waiting":
                return self.state["url"]
            self._store(db)
            saved = load(db)
            # OpenAI's guide: "dynamic_agent_client" registers this installation once; after that,
            # always the client id OpenAI issued, even when the sign-in that issued it failed.
            issued = saved["client_id"] if saved else (db.get(DB_CLIENT) or None)
            return self._begin(issued, host_id(db), saved.get("email", "") if saved else "",
                               client_factory, again=False)

    def _begin(self, issued: str | None, host: str, email: str, client_factory, again: bool) -> str:
        """A new attempt: its own one-time server, codes and address. It uses no database, because
        the automatic second try starts it from the waiting thread. Called with the lock held."""
        verifier = _b64(secrets.token_bytes(48))
        st, nonce = _b64(secrets.token_bytes(24)), _b64(secrets.token_bytes(24))
        server = self._listen()
        redirect = f"http://127.0.0.1:{server.server_address[1]}{CALLBACK_PATH}"
        params = {
            "client_id": issued or "dynamic_agent_client", "ext_agent_host_id": host,
            "response_type": "code", "redirect_uri": redirect, "scope": SCOPES, "resource": RESOURCE,
            "state": st, "nonce": nonce, "code_challenge_method": "S256",
            "code_challenge": _b64(hashlib.sha256(verifier.encode("ascii")).digest()),
        }
        if email:
            params["login_hint"] = email
        if not issued:
            params["agent_name_hint"] = APP_NAME
        url = f"{AUTHORIZE_URL}?{urlencode(params)}"
        self._attempt += 1
        note = {"started": time.strftime("%Y-%m-%d %H:%M:%S"), "port": server.server_address[1],
                "registering": not issued, "again": again, "ended": "waiting"}
        self.history = [*self.history[-4:], note]
        ctx = {"server": server, "verifier": verifier, "state": st, "nonce": nonce, "redirect": redirect,
               "client_id": params["client_id"], "host_id": host, "saved_client": issued, "email": email,
               "attempt": self._attempt, "again": again, "note": note, "factory": client_factory}
        server.complete = lambda result: self._complete(ctx, result)
        self.state = {"state": "waiting", "url": url, "attempt": self._attempt, "again": again}
        threading.Thread(target=self._wait, args=(ctx,), daemon=True).start()
        return url

    @staticmethod
    def _listen() -> http.server.HTTPServer:
        try:
            server = _Server(("127.0.0.1", CALLBACK_PORT), _Callback)
        except OSError:  # port in use: another port is allowed, the rest of the address must stay
            server = _Server(("127.0.0.1", 0), _Callback)
        server.timeout = 1
        server.result = None
        server.answers = server.other_requests = 0
        return server

    def _current(self, ctx: dict) -> bool:
        """The app still waits for this attempt (it wasn't cancelled, and no newer one started)."""
        return self.state.get("state") == "waiting" and self.state.get("attempt") == ctx["attempt"]

    def _end(self, ctx: dict, ended: str, email: str = "") -> None:
        """Notes how the attempt ended, and shows it if the app still waits for this attempt."""
        ctx["note"]["ended"] = ended
        if self._current(ctx):
            self.state = {"state": "done", "email": email} if ended == "done" else {"state": "error", "error": ended}

    def _wait(self, ctx: dict) -> None:
        server = ctx["server"]
        started = time.monotonic()
        deadline = started + SIGN_IN_TIMEOUT
        ended = None
        try:
            while server.result is None and time.monotonic() < deadline and self._current(ctx):
                server.handle_request()
        except Exception as exc:  # noqa: BLE001  (written down; the browser can no longer come back)
            ended = f"callback: {type(exc).__name__}"
        finally:
            server.server_close()
            ctx["note"].update(seconds=round(time.monotonic() - started), browser_came_back=server.answers > 0,
                               other_requests=server.other_requests)
        if server.result is None:  # with an answer, _complete has already said how it ended
            self._end(ctx, ended or ("timeout" if self._current(ctx) else "cancelled"))

    def _complete(self, ctx: dict, result: dict) -> tuple[str, str | None]:
        """The browser came back: checks its answer and exchanges the code. Gives how it ended, and
        the address of a fresh sign-in when OpenAI's guide calls for one (the browser goes there)."""
        ctx["note"]["browser_came_back"] = True  # before "ended", which readers wait for
        if not self._current(ctx):
            self._end(ctx, "cancelled")
            return "cancelled", None
        new_id = ""
        if not ctx["saved_client"] and secrets.compare_digest(result.get("state", ""), ctx["state"]):
            new_id = result.get("client_id", "")
            if new_id and new_id != "dynamic_agent_client":
                self._client = new_id  # kept even if the exchange below fails (OpenAI: save the issued id)
            else:
                new_id = ""
        client_id = ctx["saved_client"] or new_id
        try:
            with ctx["factory"](timeout=20) as client:
                record = finish(ctx, result, client)
        except SignInError as exc:
            ended = str(exc)
            if exc.detail:  # OpenAI's own words, never the code itself
                ctx["note"]["detail"] = exc.detail.replace(result.get("code") or "\0", "[code]")[:200]
        except httpx.HTTPError as exc:
            ended = f"network: {type(exc).__name__}"
        except Exception as exc:  # noqa: BLE001  (the browser must still get a page)
            ended = f"failed: {type(exc).__name__}"
        else:
            self._pending = record
            self._end(ctx, "done", record.get("email", ""))
            return "done", None
        if ended == "invalid_client":
            self._client = ""  # OpenAI doesn't know that id: the next sign-in registers again
        if ended == "invalid_grant" and client_id and not ctx["again"]:
            # OpenAI's guide: on invalid_grant, discard that code and start a fresh authorization
            # with the issued client id. Done once, by itself, in the same browser tab.
            with self._lock:
                if self._current(ctx):
                    ctx["note"]["ended"] = "invalid_grant, signing in again"
                    return ended, self._begin(client_id, ctx["host_id"], ctx["email"], ctx["factory"], again=True)
        self._end(ctx, ended)
        return ended, None

    def cancel(self) -> None:
        self.state = {"state": "idle"}

    def collect(self, db) -> dict:
        """Called by the status route: saves what finished (in the API's thread)."""
        self._store(db)
        return dict(self.state)

    def _store(self, db) -> None:
        if self._client is not None:
            db.set(DB_CLIENT, self._client)
            self._client = None
        if self._pending is not None:
            save(db, self._pending)
            self._pending = None


def _oauth_error(resp: httpx.Response) -> tuple[str, str]:
    """The error code of a refused request, and OpenAI's explanation (cut short)."""
    try:
        body = resp.json()
    except ValueError:
        body = {}
    err = body.get("error") if isinstance(body, dict) else None
    if isinstance(err, dict):  # {"error": {"code", "message"}}
        return str(err.get("code") or err.get("type") or ""), str(err.get("message") or "")[:200]
    detail = body.get("error_description") if isinstance(body, dict) else ""
    return str(err or ""), str(detail or "")[:200]


def finish(ctx: dict, result: dict, client: httpx.Client) -> dict:
    """Checks the browser's answer, exchanges the code, validates the ID token."""
    if not secrets.compare_digest(result.get("state", ""), ctx["state"]):
        raise SignInError("state_mismatch")
    if result.get("error"):
        raise SignInError("denied" if result["error"] == "access_denied" else result["error"],
                          result.get("error_description", ""))
    client_id = result.get("client_id") or ctx["saved_client"]
    if not client_id or client_id == "dynamic_agent_client":
        raise SignInError("registration_incomplete")
    if ctx["saved_client"] and result.get("client_id") and result["client_id"] != ctx["saved_client"]:
        raise SignInError("client_changed")
    resp = client.post(TOKEN_URL, data={
        "grant_type": "authorization_code", "client_id": client_id, "code": result.get("code", ""),
        "code_verifier": ctx["verifier"], "redirect_uri": ctx["redirect"], "resource": RESOURCE})
    if resp.status_code >= 400:
        error, detail = _oauth_error(resp)
        if error not in ("invalid_grant", "invalid_client"):
            error = "invalid_grant" if "invalid_grant" in resp.text else f"token_{resp.status_code}"
        raise SignInError(error, detail)
    tokens = resp.json()
    claims = check_id_token(tokens.get("id_token", ""), client_id, ctx["nonce"], client)
    scopes = (tokens.get("scope") or result.get("scope") or "").split()
    if PLAN_SCOPE not in scopes:
        raise SignInError("plan_not_enabled")
    return _record(tokens, claims, client_id, ctx["host_id"], scopes)


def check_id_token(id_token: str, client_id: str, nonce: str | None, client: httpx.Client) -> dict:
    conf = client.get(DISCOVERY_URL).json()
    if conf.get("issuer", "").rstrip("/") != ISSUER:
        raise SignInError("wrong_issuer")
    keys = client.get(conf["jwks_uri"]).json()
    try:
        kid = jwt.get_unverified_header(id_token).get("kid")
        jwk = next(k for k in keys.get("keys", []) if k.get("kid") == kid)
        key = jwt.PyJWK(jwk).key
        claims = jwt.decode(id_token, key, algorithms=["RS256", "ES256"], audience=client_id,
                            issuer=conf["issuer"], options={"require": ["exp", "iss", "aud", "sub"]})
    except (StopIteration, jwt.PyJWTError, KeyError, ValueError) as exc:
        raise SignInError(f"bad_id_token: {type(exc).__name__}") from None
    if nonce is not None and not secrets.compare_digest(str(claims.get("nonce", "")), nonce):
        raise SignInError("nonce_mismatch")
    return claims


def _record(tokens: dict, claims: dict, client_id: str, host: str, scopes: list[str]) -> dict:
    return {"email": claims.get("email", ""), "issuer": claims.get("iss", ISSUER), "subject": claims["sub"],
            "client_id": client_id, "ext_agent_host_id": host, "id_token": tokens.get("id_token", ""),
            "access_token": tokens["access_token"], "refresh_token": tokens.get("refresh_token", ""),
            "token_type": tokens.get("token_type", "Bearer"),
            "expires_at": time.time() + int(tokens.get("expires_in") or 3600),
            "scopes": scopes, "saved_at": int(time.time())}


def save(db, record: dict) -> None:
    db.set(DB_RECORD, json.dumps(record))


_refresh_lock = threading.Lock()  # a rotating refresh token must never be used twice


def access_token(db, client: httpx.Client | None = None) -> str:
    """A valid access token, refreshed when it expires within two minutes."""
    with _refresh_lock:
        rec = load(db)
        if not rec:
            raise SignInError("not_signed_in")
        if rec["expires_at"] - time.time() > 120:
            return rec["access_token"]
        own = client is None
        client = client or httpx.Client(timeout=20)
        try:
            resp = client.post(TOKEN_URL, data={"grant_type": "refresh_token", "client_id": rec["client_id"],
                                                "refresh_token": rec["refresh_token"], "resource": RESOURCE})
        finally:
            if own:
                client.close()
        if resp.status_code >= 400:
            if resp.status_code < 500 and _oauth_error(resp)[0] in UNUSABLE_REFRESH:
                # OpenAI's guide: clear unusable tokens and sign in again with the saved issued client
                # id. AI setup then offers "Continue with ChatGPT" again, instead of "signed in".
                db.set(DB_CLIENT, rec["client_id"])
                db.set(DB_RECORD, "")
            raise SignInError("refresh_failed")
        tokens = resp.json()
        # Replace the access token, expiry, scopes and the rotating refresh token together.
        rec.update(access_token=tokens["access_token"],
                   refresh_token=tokens.get("refresh_token", rec["refresh_token"]),
                   expires_at=time.time() + int(tokens.get("expires_in") or 3600),
                   scopes=(tokens.get("scope") or " ".join(rec["scopes"])).split(), saved_at=int(time.time()))
        if PLAN_SCOPE not in rec["scopes"]:
            raise SignInError("plan_not_enabled")
        save(db, rec)
        return rec["access_token"]


def sign_out(db, client: httpx.Client | None = None) -> None:
    """Forgets the tokens here, and asks OpenAI to cancel the refresh token (best effort)."""
    rec = load(db)
    db.set(DB_RECORD, "")
    db.set(DB_CLIENT, "")  # as before: after signing out, the next sign-in registers again
    if not rec or not rec.get("refresh_token"):
        return
    try:
        with (client or httpx.Client(timeout=10)) as c:
            endpoint = c.get(DISCOVERY_URL).json().get("revocation_endpoint")
            if endpoint:
                c.post(endpoint, data={"token": rec["refresh_token"], "token_type_hint": "refresh_token",
                                       "client_id": rec["client_id"]})
    except (httpx.HTTPError, ValueError):
        pass  # offline: the tokens are gone from this computer anyway


SIGN_IN = SignIn()
