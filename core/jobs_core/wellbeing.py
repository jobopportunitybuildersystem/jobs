# SPDX-License-Identifier: AGPL-3.0-or-later
"""Limits, time in the app, notifications and the weekly review (all by code).

Tiago's choices (27 Nov 2026): count the time the app is open and in use; a daily limit and rest days that the
app points out but never enforces; notifications inside the app always, desktop pop-ups and a weekly email
digest when the user turns them on; a weekly review (Sunday by default).
"""

from __future__ import annotations

import json
import threading
import time
from datetime import date, timedelta

from . import store

TICK_MIN_SECONDS = 50       # the window sends one tick a minute while in use; faster ticks don't count
KEEP_DAYS = 400
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
_last_tick = {"at": 0.0}
_lock = threading.Lock()


def _log(db) -> dict:
    return json.loads(db.get("time.log") or "{}")


def tick(db, now: float | None = None, on: date | None = None) -> dict:
    """One minute of use (the window decides "in use": visible and touched in the last 2 minutes)."""
    now = now or time.time()
    with _lock:
        if now - _last_tick["at"] < TICK_MIN_SECONDS:
            return today(db, on)
        _last_tick["at"] = now
        log = _log(db)
        day = (on or date.today()).isoformat()
        log[day] = log.get(day, 0) + 1
        if len(log) > KEEP_DAYS:
            for k in sorted(log)[:-KEEP_DAYS]:
                del log[k]
        db.set("time.log", json.dumps(log))
    return today(db, on)


def today(db, on: date | None = None) -> dict:
    on = on or date.today()
    s = store.get_settings(db)
    minutes = _log(db).get(on.isoformat(), 0)
    limit = s.get("daily_limit", 120)
    rest = DAYS[on.weekday()] in (s.get("rest_days") or [])
    return {"minutes": minutes, "limit": limit, "over": bool(limit) and minutes >= limit, "rest_day": rest,
            "notify": s.get("notify") or {"desktop": False, "digest": False}}


def week_start(day: date) -> date:
    return day - timedelta(days=day.weekday())


def review(db, on: date | None = None) -> dict:
    """The week so far (Monday to today) and the next one, with honest notes by fixed rules."""
    on = on or date.today()
    start = week_start(on)
    end = start + timedelta(days=6)
    counts = {k: 0 for k in ("applied", "replied", "interview", "offer", "rejected")}
    for e in db.rows("SELECT kind FROM events WHERE day BETWEEN ? AND ?", (start.isoformat(), end.isoformat())):
        k = "rejected" if e["kind"].startswith("closed") and "rejected" in e["kind"] else e["kind"]
        if k in counts and k != "replied":
            counts[k] += 1
    counts["replied"] = len(store.reply_days(db, start.isoformat(), end.isoformat()))   # straight to interview counts too
    leads = db.row("SELECT count(*) AS n FROM applications WHERE created_at >= ? AND created_at < ?",
                   (start.isoformat(), (end + timedelta(days=1)).isoformat()))["n"]
    log = _log(db)
    s = store.get_settings(db)
    limit = s.get("daily_limit", 120)
    days = [(start + timedelta(days=i)).isoformat() for i in range(7)]
    minutes = sum(log.get(d, 0) for d in days)
    over_days = sum(1 for d in days if limit and log.get(d, 0) >= limit)
    goals = store.list_goals(db, on)
    four = (start - timedelta(days=21)).isoformat()
    month = {r["kind"]: r["n"] for r in db.rows("SELECT kind, count(*) AS n FROM events WHERE day >= ? GROUP BY kind", (four,))}
    nxt = []
    for a in store.list_applications(db):
        if a["next_step_date"] and start.isoformat() <= a["next_step_date"] <= (end + timedelta(days=7)).isoformat():
            nxt.append({"id": a["id"], "company": a["company"], "role": a["role"], "step": a["next_step"], "day": a["next_step_date"]})
    nxt.sort(key=lambda x: x["day"])
    notes = []
    if counts["applied"] == 0:
        notes.append({"id": "no_applications"})
    if month.get("applied", 0) >= 10 and not (month.get("replied", 0) or month.get("interview", 0)):
        notes.append({"id": "no_replies", "n": month.get("applied", 0)})
    if counts["interview"]:
        notes.append({"id": "interviews", "n": counts["interview"]})
    if over_days >= 3:
        notes.append({"id": "over_limit", "n": over_days})
    unmet = [g for g in goals if g["target"] and g["done"] < g["target"]]
    if goals and not unmet:
        notes.append({"id": "goals_met"})
    elif unmet and on.weekday() >= 4:
        notes.append({"id": "goals_left", "n": len(unmet)})
    return {"week": start.isoformat(), "counts": counts, "new_jobs": leads, "minutes": minutes, "over_days": over_days,
            "goals": goals, "next": nxt[:10], "notes": notes}


def review_due(db, on: date | None = None) -> bool:
    on = on or date.today()
    s = store.get_settings(db)
    return DAYS[on.weekday()] == s.get("review_day", "sun")


def digest_text(r: dict, lang: str) -> tuple[str, str]:
    """The weekly review as a plain email to the user themself."""
    c = r["counts"]
    h, m = divmod(r["minutes"], 60)
    if lang == "pt":
        subject = f"J.O.B.S.: a sua semana ({r['week'][8:10]}/{r['week'][5:7]})"
        lines = [f"Candidaturas: {c['applied']} · Respostas: {c['replied']} · Entrevistas: {c['interview']} · "
                 f"Propostas: {c['offer']} · Recusas: {c['rejected']}", f"Empregos novos encontrados: {r['new_jobs']}",
                 f"Tempo na aplicação: {h} h {m} min"]
        if r["next"]:
            lines += ["", "Próximos passos:"] + [f"- {x['day'][8:10]}/{x['day'][5:7]}: {x['step']} ({x['company'] or x['role']})" for x in r["next"]]
        lines += ["", "Abra a aplicação para ver a revisão completa."]
    else:
        subject = f"J.O.B.S.: your week ({r['week'][8:10]}/{r['week'][5:7]})"
        lines = [f"Applied: {c['applied']} · Replies: {c['replied']} · Interviews: {c['interview']} · "
                 f"Offers: {c['offer']} · Rejections: {c['rejected']}", f"New jobs found: {r['new_jobs']}",
                 f"Time in the app: {h} h {m} min"]
        if r["next"]:
            lines += ["", "Next steps:"] + [f"- {x['day'][8:10]}/{x['day'][5:7]}: {x['step']} ({x['company'] or x['role']})" for x in r["next"]]
        lines += ["", "Open the app for the full review."]
    return subject, "\n".join(lines)


def send_digest(db, on: date | None = None, send=None) -> bool:
    """Sends the weekly digest once per week, on the review day, when the user turned it on."""
    from . import mail
    on = on or date.today()
    s = store.get_settings(db)
    if not (s.get("notify") or {}).get("digest") or not review_due(db, on) or not mail.account(db):
        return False
    week = week_start(on).isoformat()
    if db.get("review.digest_week") == week:
        return False
    subject, text = digest_text(review(db, on), "pt" if s.get("language") == "pt-PT" else "en")
    (send or mail.send)(db, mail.account(db)["address"], subject, text)
    db.set("review.digest_week", week)
    return True
