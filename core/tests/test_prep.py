# SPDX-License-Identifier: AGPL-3.0-or-later
"""Interview prep: stories (STAR from the user's own words), results, gaps, weak spots."""

import json
import os

import pytest
from test_ai import app_client  # noqa: F401  (fixture)
from test_cv import CV, _profile
from test_fit import ad_read

from jobs_core import prep, store
from jobs_core.ai import service, star
from jobs_core.ai.providers import Target
from jobs_core.db import Database

T = Target("openrouter", "openai", "https://ai.example/v1", "vendor/big", "k", True)
WORDS = "Our packing line stopped every night. I found a worn sensor and changed the check routine. Stops went down."


def test_star_keeps_only_the_users_words(monkeypatch):
    assert star.check("Stops went down by [number?].", WORDS) is None
    assert star.check("Stops went down by 40%.", WORDS) == "new_number"
    assert star.check("I used Splunk to find it. Then I changed the routine.", WORDS) == "new_name"
    assert star.check("Then I changed the check routine. It worked.", WORDS) is None  # sentence starts aren't names
    monkeypatch.setattr(star, "complete_json", lambda *a, **k: ({
        "situation": "Our packing line stopped every night.", "task": "",
        "action": "I found a worn sensor and changed the check routine.", "result": "Stops went down 40%."}, None))
    res = star.run(T, "problem", "", WORDS, "English")
    assert res["star"] == {"situation": "Our packing line stopped every night.", "task": "",
                           "action": "I found a worn sensor and changed the check routine.", "result": ""}
    assert res["dropped"] == [{"part": "result", "text": "Stops went down 40%.", "reason": "new_number"}]


def test_gather_weak_spots_results_gaps(tmp_path):
    db = Database(tmp_path / "t.db", os.urandom(32))
    profile = dict(_profile(), target_titles=["SOC Analyst"])
    store.put_profile(db, profile)
    db.set("cv.text", CV)
    db.set("cv.read", json.dumps({"result": {"notes": {"achievements": ["Cut unplanned downtime by 20% in 2023"],
                                                       "gaps": [{"from": "2018-07", "to": "2019-02", "months": 8}]}}}))
    store.put_settings(db, {"cv_answers": {"explained_gaps": {"2018-07": "Electronics course"}, "words": []}})
    for company, stage in (("Minhotec", "applied"), ("Lusotech", "interview"), ("Gone", "closed")):
        a = store.create_application(db, {"company": company, "role": "SOC Analyst"}, stage="saved")
        if stage != "saved":
            store.set_stage(db, a["id"], stage, close_reason="rejected" if stage == "closed" else "")
        r = ad_read(work_mode="remote")
        service.save_ad_read(db, r["ad_text"], r["result"], a["id"])
    out = prep.gather(db)
    assert out["results"][0] == "Cut unplanned downtime by 20% in 2023"
    assert out["gaps"] == [{"from": "2018-07", "to": "2019-02", "months": 8, "text": "Electronics course"}]
    assert out["change"]["to"] == "SOC Analyst"                      # targets differ from the recent jobs
    splunk = next(w for w in out["weak_spots"] if w["text"] == "Splunk SIEM")
    assert sorted(j["name"] for j in splunk["jobs"]) == ["SOC Analyst · Lusotech", "SOC Analyst · Minhotec"]  # closed: left out
    assert [j["stage"] for j in out["jobs"]] == ["interview", "applied"]
    # "Check with AI" confirmed it for one job with a line of the CV: that job no longer counts it.
    lusotech = next(j["id"] for j in splunk["jobs"] if "Lusotech" in j["name"])
    db.set(f"fit.{lusotech}", json.dumps({"at": "2026-11-27T10:00:00", "result": {"items": [
        {"text": "Splunk SIEM", "quote": "", "reason": "ai_found", "status": "met"}]}}))
    again = next(w for w in prep.gather(db)["weak_spots"] if w["text"] == "Splunk SIEM")
    assert [j["name"] for j in again["jobs"]] == ["SOC Analyst · Minhotec"]
    prep.save_answer(db, f"weak:{splunk['key']}", "I use Linux logs daily; learning Splunk now.")
    assert next(w for w in prep.gather(db)["weak_spots"] if w["text"] == "Splunk SIEM")["answer"].startswith("I use Linux")


def test_story_routes(app_client):
    c = app_client
    assert c.put("/api/prep/story", json={"question": "problem"}).status_code == 400          # nothing written
    s = c.put("/api/prep/story", json={"question": "problem", "notes": WORDS}).json()
    s2 = c.put("/api/prep/story", json={"id": s["id"], "question": "Why do you want this job?", "situation": "x"}).json()
    got = c.get("/api/prep").json()
    assert [x["id"] for x in got["stories"]] == [s["id"]] and got["stories"][0]["situation"] == "x" and s2["id"] == s["id"]
    assert c.delete(f"/api/prep/story/{s['id']}").json() == {"ok": True} and c.get("/api/prep").json()["stories"] == []
    assert c.post("/api/ai/star", json={"question": "problem", "notes": "too short"}).json()["code"] == "too_short"
