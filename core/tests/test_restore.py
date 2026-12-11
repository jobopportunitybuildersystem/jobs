# SPDX-License-Identifier: AGPL-3.0-or-later
"""Restore from the app's own export (there was no way to put an export back)."""

import base64
import io
import json
import zipfile

import pytest

from jobs_core import export
from test_api import setup


@pytest.fixture
def app_client(client):
    setup(client, "password")
    return client


def _zip(data: dict) -> str:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("jobs-export.json", json.dumps(data))
    return base64.b64encode(buf.getvalue()).decode()


def test_an_export_comes_back_whole(app_client, tmp_path, monkeypatch):
    c = app_client
    monkeypatch.setattr(export, "downloads_folder", lambda _f: tmp_path)
    job = c.post("/api/applications", json={"company": "Lusotech", "role": "SOC Analyst"}).json()
    c.post(f"/api/applications/{job['id']}/stage", json={"stage": "applied"})
    c.put("/api/profile", json={"name": "Ana Silva", "email": "ana@example.com"})
    c.put("/api/settings", json={"silence_days": 12})
    saved = c.post("/api/export", json={}).json()["path"]
    data = json.loads(zipfile.ZipFile(saved).read("jobs-export.json"))
    assert data["export_format"] == 2 and "secret" not in json.dumps(data["store"])   # no keys or passwords in it

    # Things change after the export...
    c.delete(f"/api/applications/{job['id']}")
    c.post("/api/applications", json={"company": "Other"})
    c.put("/api/profile", json={"name": "Someone else"})
    raw = base64.b64encode(open(saved, "rb").read()).decode()
    assert c.post("/api/restore/check", json={"data": raw}).json()["applications"] == 1
    r = c.post("/api/restore", json={"data": raw}).json()
    assert r["counts"]["applications"] == 1 and r["backup"].endswith(".zip")
    # ...and the export puts it back as it was.
    apps = c.get("/api/applications").json()
    apps = apps.get("applications", apps) if isinstance(apps, dict) else apps
    assert [a["company"] for a in apps] == ["Lusotech"]
    back = c.get(f"/api/applications/{job['id']}").json()
    assert back["stage"] == "applied" and [e["kind"] for e in back["events"]] == ["applied"]
    assert c.get("/api/profile").json()["name"] == "Ana Silva"
    assert c.get("/api/settings").json()["silence_days"] == 12


def test_a_file_cannot_set_the_login_or_secrets_and_bad_files_change_nothing(app_client, tmp_path, monkeypatch):
    c = app_client
    monkeypatch.setattr(export, "downloads_folder", lambda _f: tmp_path)
    c.post("/api/applications", json={"company": "Keep me"})
    evil = {"app": "J.O.B.S.", "export_format": 2, "applications": [],
            "store": {"login_mode": "\"key_only\"", "totp_secret": "AAAA", "secret.ai.openrouter": "sk-x", "mail.account": "{}"}}
    c.post("/api/restore", json={"data": _zip(evil)})
    assert c.get("/api/status").json().get("login_mode") != "key_only"
    for bad in ({"app": "Other"}, {"app": "J.O.B.S.", "export_format": 2, "applications": [{"id": 1, "company": ["x"]}]},
                {"app": "J.O.B.S.", "export_format": 2, "applications": [{"id": 1, "company": "A", "events": [{"kind": "applied"}]}]}):
        before = c.get("/api/applications").json()
        assert c.post("/api/restore", json={"data": _zip(bad)}).status_code == 400
        assert c.get("/api/applications").json() == before
    assert c.post("/api/restore/check", json={"data": "not base64!"}).status_code == 400
