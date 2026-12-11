# SPDX-License-Identifier: AGPL-3.0-or-later
"""The HTTP API: guards, every login mode, recovery, TOTP and lock."""

from pathlib import Path

import pyotp
import pytest
from fastapi.testclient import TestClient

from conftest import PORT, TOKEN

PW = "correct horse battery"


def setup(client, mode, recovery=False, password=PW):
    r = client.post("/api/setup/begin", json={"login_mode": mode, "password": password})
    assert r.status_code == 200, r.text
    begin = r.json()
    if begin["next"] == "key":
        assert client.post("/api/setup/key", json={}).status_code == 200
    body = {"create_recovery": recovery}
    if mode == "password_totp":
        body["totp_code"] = pyotp.TOTP(begin["totp_secret"]).now()
    r = client.post("/api/setup/finish", json=body)
    assert r.status_code == 200, r.text
    return begin, r.json()


# -- guards -----------------------------------------------------------------

def test_api_needs_launch_token(client):
    r = client.get("/api/status", headers={"X-Jobs-Token": "wrong"})
    assert r.status_code == 401
    r = client.get("/api/status", headers={"X-Jobs-Token": "ção".encode("utf-8")})
    assert r.status_code == 401


def test_other_host_names_are_refused(client):
    # DNS rebinding: a page on evil.example resolving to 127.0.0.1
    r = client.get("/api/health", headers={"Host": f"evil.example:{PORT}"})
    assert r.status_code == 403


def test_ui_is_served_with_strict_headers(client):
    r = client.get("/")
    assert r.status_code == 200 and "J.O.B.S." in r.text
    assert "default-src 'self'" in r.headers["content-security-policy"]
    assert "access-control-allow-origin" not in r.headers


def test_short_password_refused(client):
    r = client.post("/api/setup/begin", json={"login_mode": "password", "password": "short"})
    assert r.status_code == 400


# -- login modes --------------------------------------------------------------

def test_password_mode_unlock_and_lock(client):
    setup(client, "password")
    assert client.get("/api/status").json()["unlocked"]
    client.post("/api/lock", json={})
    assert not client.get("/api/status").json()["unlocked"]
    assert client.post("/api/unlock", json={"password": "nope nope nope"}).status_code == 401
    # wait out the throttle, then the right password works
    client.app.state.core.retry_at = 0
    assert client.post("/api/unlock", json={"password": PW}).json()["unlocked"]
    status = client.get("/api/status").json()
    assert status["encryption"]["cipher_version"]


def test_failed_attempts_are_throttled(client):
    """Two slips are free (a typo, then retyping quickly); from the third wrong try on, a wait."""
    setup(client, "password")
    client.post("/api/lock", json={})
    for _ in range(3):
        assert client.post("/api/unlock", json={"password": "nope nope nope"}).status_code == 401
    assert client.post("/api/unlock", json={"password": PW}).status_code == 429


def test_recovery_key_survives_a_refresh_and_can_be_made_again(client):
    """Going Back or refreshing on the recovery-key screen lost the key; Settings can make a new one."""
    begin, fin = setup(client, "password", recovery=True)
    key = fin["recovery_key"]
    assert client.get("/api/status").json()["recovery_unseen"] is True
    assert client.get("/api/recovery").json()["recovery_key"] == key        # shown again after a refresh
    client.post("/api/recovery/seen", json={})
    assert client.get("/api/recovery").json()["recovery_key"] is None
    assert client.post("/api/recovery/new", json={"password": "wrong one"}).status_code == 401
    client.app.state.core.retry_at = 0
    new = client.post("/api/recovery/new", json={"password": PW}).json()["recovery_key"]
    client.post("/api/lock", json={})
    assert client.post("/api/unlock/recovery", json={"recovery_key": key}).status_code == 401   # the old one stopped working
    client.app.state.core.retry_at = 0
    assert client.post("/api/unlock/recovery", json={"recovery_key": new}).json()["unlocked"]


def test_totp_mode(client):
    begin, _ = setup(client, "password_totp")
    assert begin["totp_qr"].startswith("data:image/svg+xml")
    client.post("/api/lock", json={})
    r = client.post("/api/unlock", json={"password": PW}).json()
    assert r["totp_pending"] and not r["unlocked"]
    assert client.post("/api/unlock/totp", json={"code": "000000"}).status_code == 401
    code = pyotp.TOTP(begin["totp_secret"]).now()
    assert client.post("/api/unlock/totp", json={"code": code}).status_code == 200
    assert client.get("/api/status").json()["unlocked"]


def test_totp_locks_again_after_too_many_wrong_codes(client):
    setup(client, "password_totp")
    client.post("/api/lock", json={})
    client.post("/api/unlock", json={"password": PW})
    for _ in range(5):
        r = client.post("/api/unlock/totp", json={"code": "000000"})
    assert r.status_code == 401 and "locked again" in r.json()["detail"]
    assert not client.get("/api/status").json()["totp_pending"]


def test_totp_lockouts_make_the_next_try_wait_even_with_the_right_password(client):
    """Whoever knew the password got 5 codes, the app locked, the password again, 5 more codes: guessing
    without ever waiting, because the right password reset the count. Now each lockout makes the next
    try wait, doubling; only a full unlock starts again from the first wait."""
    import time

    setup(client, "password_totp")
    core = client.app.state.core
    client.post("/api/lock", json={})

    def lock_out() -> int:
        core.retry_at = 0  # wait out the previous lockout
        assert client.post("/api/unlock", json={"password": PW}).json()["totp_pending"]
        for _ in range(5):
            r = client.post("/api/unlock/totp", json={"code": "000000"})
        assert r.status_code == 401 and "locked again" in r.json()["detail"]
        assert client.post("/api/unlock", json={"password": PW}).status_code == 429  # the password can't skip it
        return round(core.retry_at - time.monotonic())

    assert [lock_out() for _ in range(3)] == [30, 60, 120]
    core.retry_at = 0
    client.post("/api/unlock", json={"password": PW})
    begin_secret = core.db.get("totp_secret")
    assert client.post("/api/unlock/totp", json={"code": pyotp.TOTP(begin_secret).now()}).status_code == 200
    client.post("/api/lock", json={})
    assert lock_out() == 30  # a full unlock forgave the earlier lockouts


def test_totp_code_cannot_be_used_again_in_the_next_step(client, monkeypatch):
    """A code is accepted for 30 s either side of its own step (a phone clock a little off). Only the
    current step was remembered, so the same code unlocked again during the next 30 s."""
    import time

    import jobs_core.app as app_module

    begin, _ = setup(client, "password_totp")
    totp = pyotp.TOTP(begin["totp_secret"])
    t = (int(time.time()) // 30 + 100) * 30 + 1  # early in a step, far from the setup code's
    monkeypatch.setattr(app_module, "clock", lambda: t)
    code = totp.at(t)
    client.post("/api/lock", json={})
    client.post("/api/unlock", json={"password": PW})
    assert client.post("/api/unlock/totp", json={"code": code}).status_code == 200
    client.post("/api/lock", json={})
    t += 30  # the next step: the old code is still inside the window a code is accepted in
    client.post("/api/unlock", json={"password": PW})
    r = client.post("/api/unlock/totp", json={"code": code})
    assert r.status_code == 401 and "used already" in r.json()["detail"]
    assert client.post("/api/unlock/totp", json={"code": totp.at(t)}).status_code == 200


def test_totp_codes_from_the_step_before_or_after_still_work(client, monkeypatch):
    """A phone clock up to 30 s off still works; further off doesn't."""
    import time

    import jobs_core.app as app_module

    begin, _ = setup(client, "password_totp")
    totp = pyotp.TOTP(begin["totp_secret"])
    t = (int(time.time()) // 30 + 200) * 30 + 1
    monkeypatch.setattr(app_module, "clock", lambda: t)
    client.post("/api/lock", json={})
    client.post("/api/unlock", json={"password": PW})
    assert client.post("/api/unlock/totp", json={"code": totp.at(t - 60)}).status_code == 401  # 2 steps off
    assert client.post("/api/unlock/totp", json={"code": totp.at(t - 30)}).status_code == 200  # 1 step behind
    client.post("/api/lock", json={})
    client.post("/api/unlock", json={"password": PW})
    assert client.post("/api/unlock/totp", json={"code": totp.at(t + 30)}).status_code == 200  # 1 step ahead


def test_totp_cannot_be_skipped_by_editing_vault(client, data_folder):
    """vault.json is not secret; the TOTP requirement is read from the encrypted DB."""
    import json

    setup(client, "password_totp")
    client.post("/api/lock", json={})
    path = data_folder / "vault.json"
    data = json.loads(path.read_text())
    data["login_mode"] = "password"
    path.write_text(json.dumps(data))
    client.app.state.core.vault.load()
    r = client.post("/api/unlock", json={"password": PW}).json()
    assert r["totp_pending"]


def test_password_plus_key_mode(client, fake_key):
    setup(client, "password_key")
    client.post("/api/lock", json={})
    assert client.post("/api/unlock", json={"password": PW}).json()["unlocked"]
    client.post("/api/lock", json={})
    # another key: refused even with the right password
    from conftest import FakeKey
    fake_key.key = FakeKey()
    assert client.post("/api/unlock", json={"password": PW}).status_code == 401


def test_key_only_mode(client, fake_key):
    r = client.post("/api/setup/begin", json={"login_mode": "key_only"})
    assert r.json()["next"] == "key"
    client.post("/api/setup/key", json={})
    client.post("/api/setup/finish", json={})
    client.post("/api/lock", json={})
    assert client.post("/api/unlock", json={}).json()["unlocked"]


def test_recovery_key_opens_and_skips_totp(client):
    _, finish = setup(client, "password_totp", recovery=True)
    rk = finish["recovery_key"]
    client.post("/api/lock", json={})
    assert client.post("/api/unlock/recovery", json={"recovery_key": "AAAA-BBBB"}).status_code == 401
    client.app.state.core.retry_at = 0
    assert client.post("/api/unlock/recovery", json={"recovery_key": rk}).json()["unlocked"]
    assert client.get("/api/status").json()["unlocked"]


def test_no_recovery_slot_when_not_chosen(client):
    _, finish = setup(client, "password", recovery=False)
    assert finish["recovery_key"] is None
    assert not client.get("/api/status").json()["has_recovery"]


def test_setup_only_once(client):
    setup(client, "password")
    r = client.post("/api/setup/begin", json={"login_mode": "password", "password": PW})
    assert r.status_code == 409


def test_data_survives_restart(client):
    """A new core process (new app object) opens the same data with the password."""
    from jobs_core.app import create_app

    setup(client, "password")
    with TestClient(create_app(TOKEN, PORT), base_url=f"http://127.0.0.1:{PORT}", headers={"X-Jobs-Token": TOKEN}) as c2:
        s = c2.get("/api/status").json()
        assert s["setup_done"] and not s["unlocked"]
        assert c2.post("/api/unlock", json={"password": PW}).json()["unlocked"]


def test_start_over_moves_the_old_data_and_allows_a_new_setup(client, data_folder):
    setup(client, "password")
    assert client.put("/api/profile", json={"name": "Old Me"}).status_code == 200
    (data_folder / "prefs.json").write_text('{"language": "pt-PT"}', encoding="utf-8")
    assert client.post("/api/start-over", json={"confirm": True}).status_code == 409   # unlocked: not allowed
    client.post("/api/lock", json={})
    assert client.post("/api/start-over", json={}).status_code == 400                   # not confirmed
    r = client.post("/api/start-over", json={"confirm": True})
    assert r.status_code == 200
    old = Path(r.json()["moved_to"])
    assert old.parent.name == "old-data" and (old / "vault.json").is_file() and (old / "jobs.db").is_file()
    assert not (data_folder / "vault.json").exists() and (data_folder / "prefs.json").is_file()  # prefs stay
    assert client.get("/api/status").json()["setup_done"] is False
    setup(client, "password", password="a brand new password")                          # a new J.O.B.S.
    assert client.get("/api/profile").json().get("name") in (None, "")
    assert client.post("/api/start-over", json={"confirm": True}).status_code == 409   # unlocked again


def test_suggested_goals_follow_the_language(client):
    """Setup saves its suggested goals in the language used then; switching later renames them,
    while the lock too (picked on the unlock screen); a goal the person renamed keeps its name."""
    setup(client, "password")
    for name in ("Applications", "Networking (messages or calls)", "My own goal"):
        assert client.post("/api/goals", json={"name": name, "target": 3}).status_code == 200
    assert client.put("/api/prefs", json={"language": "pt-PT"}).status_code == 200
    names = [g["name"] for g in client.get("/api/goals").json()]
    assert names == ["Candidaturas", "Contactos (mensagens ou chamadas)", "My own goal"]
    client.post("/api/lock", json={})
    assert client.put("/api/prefs", json={"language": "en"}).status_code == 200
    assert client.post("/api/unlock", json={"password": PW}).json()["unlocked"]
    assert [g["name"] for g in client.get("/api/goals").json()] == ["Applications", "Networking (messages or calls)", "My own goal"]


def test_open_project_link_only_fixed_addresses(client, monkeypatch):
    """Support/issue buttons open only the project's own fixed links, in the user's browser."""
    from jobs_core import routes
    opened = []
    monkeypatch.setattr(routes.webbrowser, "open", lambda url: opened.append(url) or True)
    setup(client, "password")
    r = client.post("/api/open/kofi", json={})
    assert r.status_code == 200, r.text
    assert r.json() == {"url": "https://ko-fi.com/jobsapp", "opened": True}
    assert client.post("/api/open/https%3A%2F%2Fevil.example", json={}).status_code == 404
    assert client.post("/api/open/nothing", json={}).status_code == 404
    assert opened == ["https://ko-fi.com/jobsapp"]
