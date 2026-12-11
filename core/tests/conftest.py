# SPDX-License-Identifier: AGPL-3.0-or-later
"""Shared test setup: a throwaway data folder, cheap Argon2, and a fake security key."""

import hashlib
import hmac
import os
import secrets
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from jobs_core import fido, vault

PORT = 51234
TOKEN = "test-launch-token"


@pytest.fixture(autouse=True)
def data_folder(tmp_path, tmp_path_factory, monkeypatch):
    """Every test gets its own empty data folder, never the real one; and its own home folder, so
    what the app saves to Downloads (calendar files, exports, letters) never lands in the real one
    (each test run left an .ics and a letter PDF there). Only in this process: HOME itself stays,
    because a browser the tests start (Playwright) finds itself through it."""
    monkeypatch.setenv("JOBS_DATA_DIR", str(tmp_path))
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    return tmp_path


@pytest.fixture(autouse=True)
def no_key_check_online(monkeypatch):
    """Saving a key asks the AI service if it takes it: in tests, never the real service (as if
    there were no connection). Tests of the check put a fake service in its place."""
    import httpx

    from jobs_core.ai import service

    def offline(request):
        raise httpx.ConnectError("no network in tests", request=request)
    monkeypatch.setattr(service, "KEY_CHECK_CLIENT", lambda: httpx.Client(transport=httpx.MockTransport(offline)))


@pytest.fixture(autouse=True)
def fast_argon2(monkeypatch):
    """Argon2 at full cost takes ~0.5 s per call; tests use a light setting.
    test_vault.py checks the real setting separately."""
    monkeypatch.setattr(vault, "ARGON2_PARAMS", {"time_cost": 1, "memory_cost": 8 * 1024, "parallelism": 1})


class FakeKey:
    """Behaves like a FIDO2 key with hmac-secret: same salt + UV in, same 32 bytes out."""

    def __init__(self):
        self.secret = secrets.token_bytes(32)
        self.touches = 0

    def prf(self, salt: bytes, uv: str) -> bytes:
        self.touches += 1
        return hmac.new(self.secret, salt + uv.encode(), hashlib.sha256).digest()


@pytest.fixture
def fake_key(monkeypatch):
    """Replace the real USB/Windows calls with FakeKey. Returns a holder whose .key
    can be swapped to simulate plugging in a different key."""
    from fido2.utils import websafe_decode, websafe_encode

    holder = type("Holder", (), {})()
    holder.key = FakeKey()

    def enroll(require_uv, pin=None):
        cred = {"id": websafe_encode(os.urandom(16)), "prf_salt": websafe_encode(os.urandom(32)),
                "uv": "required" if require_uv else "discouraged"}
        return cred, holder.key.prf(websafe_decode(cred["prf_salt"]), cred["uv"])

    def evaluate(cred, pin=None):
        return holder.key.prf(websafe_decode(cred["prf_salt"]), cred["uv"])

    monkeypatch.setattr(fido, "enroll", enroll)
    monkeypatch.setattr(fido, "evaluate", evaluate)
    monkeypatch.setattr(fido, "available", lambda: {"windows_api": False, "usb_keys": 1})
    return holder


@pytest.fixture
def client():
    from jobs_core.app import create_app

    app = create_app(TOKEN, PORT)
    with TestClient(app, base_url=f"http://127.0.0.1:{PORT}", headers={"X-Jobs-Token": TOKEN}) as c:
        yield c
