# SPDX-License-Identifier: AGPL-3.0-or-later
"""Practice interview: questions by code, checks by code, one follow-up, the AI coach's tip checked."""

import json
import os
import time

from test_ai import app_client  # noqa: F401  (fixture)
from test_cv import CV, _profile
from test_fit import ad_read

from jobs_core import mock, prep, store
from jobs_core.ai import mock_coach, service
from jobs_core.ai.providers import Target
from jobs_core.db import Database

T = Target("openrouter", "openai", "https://ai.example/v1", "vendor/big", "k", True)
STORY = ("At Minhotec line 4 stopped every night. I had to find why. I checked the PLC logs each morning, "
         "found a worn sensor and changed the check routine with my manager. After that the stops went down "
         "and we cut unplanned downtime by 20% in 2023. I learned to read the logs first before changing parts.")


def _db(tmp_path):
    db = Database(tmp_path / "t.db", os.urandom(32))
    store.put_profile(db, dict(_profile(), target_titles=["SOC Analyst"]))
    db.set("cv.text", CV)
    db.set("cv.read", json.dumps({"result": {"notes": {"gaps": [{"from": "2018-07", "to": "2019-02", "months": 8}]}}}))
    return db


def test_plan_picks_questions_for_the_job(tmp_path):
    db = _db(tmp_path)
    a = store.create_application(db, {"company": "Minhotec", "role": "SOC Analyst"}, stage="applied")
    r = ad_read(work_mode="remote")
    r["result"]["duties"] = [{"text": "Monitor security alerts in the SIEM", "quote": "x"}]
    service.save_ad_read(db, r["ad_text"], r["result"], a["id"])
    prep.save_story(db, {"question": "mistake", "notes": "x y z"})
    qs, job = mock.plan(db, a["id"], 8)
    kinds = [q["kind"] for q in qs]
    assert kinds[0] == "opening" and kinds[1] == "why_job" and kinds[-1] == "closing" and len(qs) == 8
    assert "star_mistake" in kinds                                  # the user's own story gets practised
    assert "gap" in kinds and any(q["text"].startswith("I see a break from 07/2018") for q in qs)
    assert any(q["kind"] == "must" and "Python" in q["text"] for q in qs)
    assert any(q["kind"] == "weak" and "Splunk" in q["text"] for q in qs)
    assert job == {"id": a["id"], "role": "SOC Analyst", "company": "Minhotec"}
    short, _ = mock.plan(db, None, 6)
    assert len(short) == 6 and short[-1]["kind"] == "closing"


def test_checks_and_follow_up():
    src = CV
    good = mock.checks("star_problem", STORY, "en", src)
    assert {c["id"]: c["ok"] for c in good} == {"length": True, "i_we": True, "number": True}
    vague = "We fixed it together as a team and we were happy with it in the end, it went well for us."
    res = mock.checks("star_problem", vague, "en", src)
    assert mock.follow_up_kind("star_problem", vague, res) == "follow_detail"      # short first
    long_we = ("We " + "worked on the line and we checked things and our team fixed it " * 4).strip()
    assert mock.follow_up_kind("star_team", long_we, mock.checks("star_team", long_we, "en", src)) == "follow_action"
    assert {c["id"] for c in mock.checks("must", "I reduced alarms by 35% using basically like a new filter " * 4, "en", src)
            if not c["ok"]} == {"fillers", "new_numbers"}
    # Portuguese "nos" is mostly "in the": not "we".
    pt = "Trabalho há seis anos em automação. Resolvo avarias nas linhas e dou apoio aos colegas nos computadores da fábrica."
    assert {c["id"]: c["ok"] for c in mock.checks("opening", pt, "pt", src)}["i_we"] is True
    assert {c["id"]: c["ok"] for c in mock.checks("opening", "Nós resolvemos o problema com a nossa equipa.", "pt", src)}["i_we"] is False
    assert mock.checks("closing", "What would my first months look like?", "en", src) == [{"id": "asks", "ok": True, "vars": {}}]


def test_coach_tip_is_checked(monkeypatch):
    monkeypatch.setattr(mock_coach, "complete_json", lambda *a, **k: (
        {"tip": "Say you cut downtime by 45%.", "follow_up": "What exactly did you check in the PLC logs?"}, None))
    out = mock_coach.run(T, "Tell me about a time you solved a difficult problem.", STORY, [], "follow_action", CV, "English")
    assert out["tip"] == "" and out["tip_dropped"] == "new_number"
    assert out["follow_text"] == "What exactly did you check in the PLC logs?"
    monkeypatch.setattr(mock_coach, "complete_json", lambda *a, **k: (
        {"tip": "Start with the result: downtime fell 20% in 2023. Then explain the STAR steps.", "follow_up": "Did Siemens help you"}, None))
    out = mock_coach.run(T, "Q?", STORY, [], "follow_result", CV, "English")
    assert out["tip"].startswith("Start with the result") and out["follow_text"] == ""    # no "?" and a new name


def test_session_routes_and_coach_job(app_client, monkeypatch):
    c = app_client
    c.put("/api/profile", json=_profile())
    assert c.post("/api/mock", json={"length": 7}).status_code == 400
    s = c.post("/api/mock", json={"length": 6}).json()
    q = s["questions"][1]
    assert c.post(f"/api/mock/{s['id']}/answer", json={"qid": q["id"], "text": ""}).status_code == 400
    rec = c.post(f"/api/mock/{s['id']}/answer", json={"qid": q["id"], "text": "Because I want a change."}).json()
    assert rec["follow_kind"] == "follow_detail" and rec["follow_text"] == "Can you give me a concrete example?"
    c.put("/api/ai", json={"provider": "openrouter", "model": "vendor/big"})
    c.put("/api/ai/key", json={"provider": "openrouter", "key": "sk-or-123"})
    monkeypatch.setattr(mock_coach, "complete_json", lambda *a, **k: (
        {"tip": "Give one reason linked to the job you want.", "follow_up": "What change are you looking for?"}, None))
    j = c.post("/api/ai/mock-coach", json={"session_id": s["id"], "qid": q["id"], "consent": "once"}).json()
    for _ in range(600):  # up to 30 s: CI runners (Windows) can be slow
        j = c.get(f"/api/ai/jobs/{j['id']}").json()
        if j["state"] != "running":
            break
        time.sleep(0.05)
    assert j["state"] == "done", j
    assert j["result"]["tip"] == "Give one reason linked to the job you want." and j["result"]["follow_text"] == "What change are you looking for?"
    rec = c.post(f"/api/mock/{s['id']}/answer", json={"qid": q["id"], "text": "I want to move into security work.", "follow": True}).json()
    assert rec["follow_answer"].startswith("I want") and rec["follow_checks"]
    full = c.get(f"/api/mock/{s['id']}").json()
    assert full["summary"]["answered"] == 1 and c.get("/api/mock").json()["sessions"][0]["answered"] == 1
    assert c.delete(f"/api/mock/{s['id']}").json() == {"ok": True} and c.get(f"/api/mock/{s['id']}").status_code == 404
