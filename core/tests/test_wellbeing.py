# SPDX-License-Identifier: AGPL-3.0-or-later
"""Time in the app, limits, rest days, the weekly review and its email digest."""

import os
from datetime import date

from test_ai import app_client  # noqa: F401  (fixture)

from jobs_core import store, wellbeing
from jobs_core.db import Database

SUN = date(2026, 11, 29)


def test_ticks_limit_rest_and_review(tmp_path):
    db = Database(tmp_path / "t.db", os.urandom(32))
    store.put_settings(db, {"daily_limit": 60, "rest_days": ["sun"]})
    for i in range(70):
        wellbeing.tick(db, now=1000 + i * 60, on=SUN)
    wellbeing.tick(db, now=1000 + 69 * 60 + 5, on=SUN)                 # too soon after the last: not counted
    t = wellbeing.today(db, SUN)
    assert t["minutes"] == 70 and t["over"] and t["rest_day"]
    a = store.create_application(db, {"company": "Minhotec", "role": "SOC"}, stage="saved")
    store.set_stage(db, a["id"], "applied", "2026-11-24")
    store.set_stage(db, a["id"], "interview", "2026-11-26")
    store.update_application(db, a["id"], {"next_step": "Interview", "next_step_date": "2026-12-02"})
    r = wellbeing.review(db, SUN)
    assert r["week"] == "2026-11-23" and r["counts"]["applied"] == 1 and r["counts"]["interview"] == 1
    assert r["minutes"] == 70 and r["next"][0]["step"] == "Interview"
    assert {n["id"] for n in r["notes"]} == {"interviews"}
    assert wellbeing.review_due(db, SUN) and not wellbeing.review_due(db, date(2026, 11, 28))
    sent = []
    assert not wellbeing.send_digest(db, SUN, send=lambda *a: sent.append(a))   # digest off
    store.put_settings(db, {"notify": {"desktop": False, "digest": True}})
    assert not wellbeing.send_digest(db, SUN, send=lambda *a: sent.append(a))   # no mailbox yet
    db.set("mail.account", '{"address": "ana@example.com"}')
    assert wellbeing.send_digest(db, SUN, send=lambda *a: sent.append(a))
    assert not wellbeing.send_digest(db, SUN, send=lambda *a: sent.append(a))   # once a week
    _, to, subject, text = sent[0]
    assert to == "ana@example.com" and subject == "J.O.B.S.: your week (23/11)" and "Interviews: 1" in text


def test_routes(app_client):
    c = app_client
    assert c.put("/api/settings", json={"rest_days": ["someday"]}).status_code == 400
    assert c.put("/api/settings", json={"notify": {"desktop": "yes"}}).status_code == 400
    assert c.put("/api/settings", json={"rest_days": ["sat", "sun"], "daily_limit": 90, "review_day": "fri"}).status_code == 200
    assert c.post("/api/time/tick").json()["limit"] == 90
    d = c.get("/api/dashboard").json()
    assert set(d["wellbeing"]) >= {"minutes", "limit", "over", "rest_day"} and "review_due" in d
    assert c.get("/api/review?day=2026-11-29").json()["week"] == "2026-11-23"
