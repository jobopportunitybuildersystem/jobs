# SPDX-License-Identifier: AGPL-3.0-or-later
"""Cover letters (code first, AI wording checked) and the answer bank."""

import json
import os
import time

from test_ai import app_client  # noqa: F401  (fixture)
from test_cv import CV, _profile
from test_fit import ad_read

from jobs_core import letters, prep, store
from jobs_core.ai import letter, service
from jobs_core.ai.providers import Target
from jobs_core.db import Database

T = Target("openrouter", "openai", "https://ai.example/v1", "vendor/big", "k", True)


def _db(tmp_path):
    db = Database(tmp_path / "t.db", os.urandom(32))
    store.put_profile(db, dict(_profile(), notice_period="in 30 days", email="ana@example.com"))
    db.set("cv.text", CV)
    db.set("cv.read", json.dumps({"result": {"notes": {"achievements": ["Cut unplanned downtime by 20% in 2023"]}}}))
    a = store.create_application(db, {"company": "Minhotec", "role": "SOC Analyst", "contact": "Rita Lopes"}, stage="saved")
    r = ad_read(work_mode="remote")
    r["result"]["duties"] = [{"text": "Monitor Linux servers and alerts", "quote": "x"}]
    r["result"]["ad_language"] = "pt"
    service.save_ad_read(db, r["ad_text"], r["result"], a["id"])
    return db, a["id"]


def test_code_letter_uses_only_the_users_facts(tmp_path):
    db, aid = _db(tmp_path)
    assert letters.default_lang(db, aid, "en") == "pt"
    f = letters.facts(db, aid, "en")
    assert f["results"][0] == "Cut unplanned downtime by 20% in 2023" and f["musts"] == ["Python", "Fluent English"][:len(f["musts"])]
    assert f["gap"] is None and "Splunk SIEM" in f["missing"]          # no closest experience known yet: not mentioned
    p = letters.template(f)
    assert p["greeting"] == "Dear Rita Lopes," and p["opening"].startswith("I'm applying for the SOC Analyst role at Minhotec.")
    assert "cut unplanned downtime by 20% in 2023" in p["proof"] and p["gap"] == ""
    assert p["closing"].startswith("I can start in 30 days.") and "Splunk" not in letters.letter_text(p, f["name"])
    # With the closest experience the AI found in the CV (fit check), and the user's choice to mention it:
    db.set(f"fit.{aid}", json.dumps({"at": "x", "result": {"items": [
        {"text": "Splunk SIEM", "quote": "", "related": "Maintained PLC systems on 4 production lines"}]}}))
    assert "the closest I have done is: maintained PLC" in letters.template(letters.facts(db, aid, "en", "closest"))["gap"]
    assert letters.template(letters.facts(db, aid, "en", "skip"))["gap"] == ""
    pt = letters.template(letters.facts(db, aid, "pt"))
    assert pt["opening"].startswith("Candidato-me à função de SOC Analyst na Minhotec.") and pt["signoff"] == "Com os melhores cumprimentos,"
    assert letters.warnings({"opening": "I am a passionate team player."}, "en") == [{"id": "cliches", "words": "passionate, team player"}]
    # A Portuguese letter naming an English job title or employer is not "in another language".
    pt = {"opening": "Candidato-me à vaga de Head of Data and Analytics na Bring Global.",
          "closing": "Na Head of IT and Operations da Bank of America aprendi muito."}
    assert letters.warnings(pt, "pt") == [{"id": "other_language"}]
    assert letters.warnings(pt, "pt", ["Head of Data and Analytics", "Bring Global", "Head of IT and Operations",
                                       "Bank of America"]) == []
    pt["proof"] = "Cut downtime by 20% with the team and the night shift."   # a CV line left in English
    assert letters.warnings(pt, "pt", ["Head of Data and Analytics", "Bank of America"]) == [{"id": "other_language"}]
    assert letters.pdf(p, f)[:4] == b"%PDF" and letters.docx(p, f)[:2] == b"PK"


def test_ai_wording_is_checked(tmp_path, monkeypatch):
    db, aid = _db(tmp_path)
    f = letters.facts(db, aid, "en")
    draft = letters.template(f)
    monkeypatch.setattr(letter, "complete_json", lambda *a, **k: ({
        "opening": "I'd like to join Minhotec as a SOC Analyst.",
        "proof": "At Siemens I cut downtime by 45%.",
        "gap": "I am learning Splunk.", "closing": "I can start in 30 days and would welcome a talk.",
        "email": "Hello, I'm applying for the SOC Analyst role; my CV is attached."}, None))
    out = letter.run(T, f, draft)
    assert out["parts"]["opening"] == "I'd like to join Minhotec as a SOC Analyst."
    assert out["parts"]["proof"] == draft["proof"] and out["parts"]["gap"] == ""   # invented: dropped; no gap: stays empty
    assert {d["part"] for d in out["dropped"]} == {"proof", "email"}   # the email left out the draft's result


def test_routes_and_answer_bank(app_client, monkeypatch):
    c = app_client
    c.put("/api/profile", json=dict(_profile(), salary_min="1300", currency="€", salary_period="month", notice_period="in 30 days"))
    job = c.post("/api/applications", json={"company": "Minhotec", "role": "SOC Analyst"}).json()
    g = c.get(f"/api/applications/{job['id']}/letter").json()
    assert g["saved"] is None and g["lang"] == "en"
    w = c.post(f"/api/applications/{job['id']}/letter", json={"lang": "pt"}).json()
    assert w["letter"]["by"] == "code" and w["letter"]["parts"]["opening"].startswith("Candidato-me")
    parts = dict(w["letter"]["parts"], opening="Sou dinâmico e quero esta função.")
    e = c.put(f"/api/applications/{job['id']}/letter", json={"lang": "pt", "gap_mode": "skip", "parts": parts}).json()
    assert e["letter"]["by"] == "user" and e["warnings"][0]["id"] == "cliches"
    files = c.post(f"/api/applications/{job['id']}/letter/files", json={"formats": ["pdf"]}).json()["files"]
    assert files[0].endswith("Carta-Ana-Testerson-Minhotec.pdf")
    bank = {b["id"]: b for b in c.get("/api/prep").json()["bank"]}
    assert bank["salary"]["suggested"] == "1300 €/month" and bank["notice"]["suggested"] == "in 30 days"
    c.put("/api/prep/answer", json={"key": "bank:salary", "text": "1300 to 1500 € a month"})
    assert {b["id"]: b for b in c.get("/api/prep").json()["bank"]}["salary"]["answer"] == "1300 to 1500 € a month"
    # The AI letter job, with a fake AI
    c.put("/api/ai", json={"provider": "openrouter", "model": "vendor/big"})
    c.put("/api/ai/key", json={"provider": "openrouter", "key": "sk-or-123"})
    monkeypatch.setattr(letter, "complete_json", lambda *a, **k: ({k2: "" for k2 in letter.LIMITS}, None))
    j = c.post("/api/ai/letter", json={"application_id": job["id"], "lang": "en", "consent": "once"}).json()
    for _ in range(600):  # up to 30 s: CI runners (Windows) can be slow
        j = c.get(f"/api/ai/jobs/{j['id']}").json()
        if j["state"] != "running":
            break
        time.sleep(0.05)
    # Empty AI parts: the code's letter stays, and it isn't labelled as worded by the AI.
    assert j["state"] == "done" and j["result"]["letter"]["by"] == "code"
    assert j["result"]["letter"]["parts"]["opening"].startswith("I'm applying")
