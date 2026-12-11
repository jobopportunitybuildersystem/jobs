# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the app keeps about a job search, and the numbers the dashboard shows.

Everything here is plain code over the encrypted database: no AI is involved, so the
counts, dates and stages are always exact ("framework first" rule in the spec).

Stages of a job, in order:
    lead       pasted or found, the user hasn't decided yet ("Your call")
    saved      the user wants it, hasn't applied yet
    applied -> replied -> interview -> offer
    closed     finished, with a reason (rejected, withdrew, no reply, accepted, skipped)

Every move into applied/replied/interview/offer/closed is stored as an event with the
day it happened. The progress chart and the goals count those events, so changing
the day of an event (or deleting a wrong one) fixes the chart too.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta, timezone
from importlib.resources import files

STAGES = ["lead", "saved", "applied", "replied", "interview", "offer", "closed"]
ACTIVE = ["saved", "applied", "replied", "interview", "offer"]
CLOSE_REASONS = ["rejected", "withdrew", "no_reply", "accepted", "skipped"]
EVENT_STAGES = ["applied", "replied", "interview", "offer"]  # stages that get an event
CHART_SERIES = ["applied", "replied", "interview", "offer", "rejected"]
WORK_TYPES = ["", "remote", "hybrid", "onsite"]

FIELDS = ["company", "role", "url", "source", "location", "work_type", "salary", "deadline",
          "description", "contact", "notes", "next_step", "next_step_date"]
DATE_FIELDS = {"deadline", "next_step_date"}
MAX_LEN = {"description": 50_000, "notes": 20_000}
DEFAULT_MAX_LEN = 2_000

# Settings the UI may read and change, with what each may hold.
SETTINGS = {
    "language": ["en", "pt-PT"],
    "animation": ["every", "daily", "once", "off"],
    "link_reading": ["read", "link_only"],
    "preset": ["max_privacy", "balanced", "hands_off"],
    "silence_days": range(3, 61),          # "no reply for N days" goes to Needs you (a follow-up is suggested)
    "close_days": range(7, 91),            # ...and after this many, closing as "no reply" is suggested
    "scan_every": ["6h", "12h", "24h", "manual"],  # how often sources are checked while the app is open
    "daily_limit": range(0, 601),          # minutes in the app a day before a gentle reminder (0 = off)
    "rest_days": "days",                   # days the app reminds you to rest
    "review_day": ["mon", "tue", "wed", "thu", "fri", "sat", "sun"],
    "notify": "notify",                    # desktop pop-ups and the weekly email digest (in-app is always on)
    "animation_last": "day",                # last day the boot animation played
    "setup_step": range(0, 20),            # where the setup wizard is
    "setup_complete": [True, False],
    "preset_choices": "object",             # the per-line choices under "Customise"
    "cv_prefs": "cv_prefs",                 # the CV playbook's questions (see CV_PREFS)
    "cv_rejected_skills": "texts",          # suggested skills the user said no to: never suggested again
    "cv_answers": "object",                 # the review's questions answered: explained gaps, right words
    "dealbreakers": "dealbreakers",         # the user's own reasons to skip a job (see fit.py)
    "ask_style": ["", "short", "detailed", "bullets"],  # Ask the AI: chosen on first use
}
# The user's CV preferences (playbook): each becomes a rule the review and the builder follow.
CV_PREFS = {"country": ["pt", "eu", "uk", "us"], "pages": [0, 1, 2],  # 0: from years of experience
            "language": ["pt", "en", "both"]}
CV_PERSONAL = ["photo", "birth_date", "nationality", "driving_licence", "city"]
SETTING_DEFAULTS = {"language": "en", "animation": "every", "link_reading": "link_only", "preset": "balanced",
                    "silence_days": 7, "close_days": 21, "scan_every": "12h", "daily_limit": 120,
                    "rest_days": [], "review_day": "sun", "notify": {"desktop": False, "digest": False}, "animation_last": "", "setup_step": 0, "setup_complete": False,
                    "preset_choices": {}, "cv_prefs": None, "cv_rejected_skills": [],
                    "cv_answers": {"explained_gaps": {}, "words": []},
                    "dealbreakers": {"on": [], "places": [], "words": [], "years_over": 3}, "ask_style": ""}

PROFILE_TEXT = ["name", "email", "phone", "region", "max_commute", "salary_min", "salary_max", "currency",
                "salary_period", "notice_period", "headline", "summary"]
PROFILE_LISTS = ["target_titles", "work_types", "skills", "certifications", "links"]
PROFILE_RECORDS = ["languages", "experience", "education"]  # lists of small {field: text} records
MAX_LIST = 300


class StoreError(ValueError):
    """Bad input from the UI. The message is shown to the user."""


def today() -> date:
    return date.today()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _day(value, field: str = "date") -> str:
    """'' or a valid YYYY-MM-DD, else StoreError."""
    if value in (None, ""):
        return ""
    try:
        return date.fromisoformat(str(value)).isoformat()
    except ValueError:
        raise StoreError(f"{field}: use a date like 2026-11-25.") from None


def _event_day(value) -> str:
    """The day of a step in a job's history (applied, replied…): today when not given; never in
    the future or before 2000. A mistyped year (2006, 2062, 1926) was saved without a word and the
    dashboard then said "week 5219 of your search"."""
    day = _day(value) or today().isoformat()
    if day > today().isoformat():
        raise StoreError("A step can't be dated in the future.")
    if day < "2000-01-01":
        raise StoreError("Use a date from the year 2000 on.")
    return day


_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def plain(text: str) -> str:
    """Without invisible control characters (text copied from a PDF often has some). Word files
    can't hold them: making the Word CV stopped with a server error."""
    return _CONTROL.sub("", text)


def _text(value, field: str, limit: str | None = None) -> str:
    """limit: whose length limit applies, when it isn't the field's own (the profile's summary
    has the notes' limit; the message must still name the summary, not "notes")."""
    text = "" if value is None else plain(str(value)).strip()
    most = MAX_LEN.get(limit or field, DEFAULT_MAX_LEN)
    if len(text) > most:
        raise StoreError(f"{field}: too long (at most {most} characters).")
    return text


# ---------------------------------------------------------------------------
# Applications
# ---------------------------------------------------------------------------

def clean_fields(data: dict) -> dict:
    """Keeps only known fields and checks each one. Unknown keys are ignored."""
    out = {}
    for field in FIELDS:
        if field not in data:
            continue
        value = data[field]
        if field in DATE_FIELDS:
            out[field] = _day(value, field)
        else:
            out[field] = _text(value, field)
    if out.get("work_type", "") not in WORK_TYPES:
        raise StoreError("work_type: use remote, hybrid or onsite.")
    url = out.get("url", "")
    if url and not url.lower().startswith(("http://", "https://")):
        raise StoreError("url: a web address must start with http:// or https://")
    return out


def _event_kind(stage: str, close_reason: str) -> str | None:
    if stage in EVENT_STAGES:
        return stage
    if stage == "closed":
        return f"closed_{close_reason}"
    return None  # lead and saved are not counted anywhere


def create_application(db, data: dict, stage: str = "lead", day: str | None = None) -> dict:
    fields = clean_fields(data)
    if not any(fields.get(k) for k in ("company", "role", "url")):   # an empty form was saved as "(no title)"
        raise StoreError("Write at least the job title, the company or the link.")
    if stage not in STAGES or stage == "closed":
        raise StoreError("stage: unknown stage.")
    when = _event_day(day)
    now = _now()
    cols = list(fields)
    with db.transaction() as conn:
        app_id = conn.execute(
            f"INSERT INTO applications ({', '.join(cols + ['stage', 'created_at', 'updated_at'])}) "
            f"VALUES ({', '.join('?' * (len(cols) + 3))})",
            [fields[c] for c in cols] + [stage, now, now]).lastrowid
        kind = _event_kind(stage, "")
        if kind:
            conn.execute("INSERT INTO events (application_id, kind, day) VALUES (?, ?, ?)", (app_id, kind, when))
    return get_application(db, app_id)


def get_application(db, app_id: int) -> dict:
    app = db.row("SELECT * FROM applications WHERE id = ?", (app_id,))
    if app is None:
        raise KeyError(app_id)
    app["events"] = db.rows("SELECT id, kind, day FROM events WHERE application_id = ? ORDER BY day, id", (app_id,))
    return app


def list_applications(db, stage: str | None = None) -> list[dict]:
    """Newest first, without the long description (the list doesn't need it)."""
    cols = ", ".join(["id", "stage", "close_reason", "created_at", "updated_at"] + [f for f in FIELDS if f != "description"])
    if stage:
        if stage not in STAGES:
            raise StoreError("stage: unknown stage.")
        return db.rows(f"SELECT {cols} FROM applications WHERE stage = ? ORDER BY updated_at DESC, id DESC", (stage,))
    return db.rows(f"SELECT {cols} FROM applications ORDER BY updated_at DESC, id DESC")


def update_application(db, app_id: int, data: dict) -> dict:
    fields = clean_fields(data)
    get_application(db, app_id)  # KeyError if it doesn't exist
    if fields:
        sets = ", ".join(f"{c} = ?" for c in fields)
        db.write(f"UPDATE applications SET {sets}, updated_at = ? WHERE id = ?", [*fields.values(), _now(), app_id])
    return get_application(db, app_id)


def delete_application(db, app_id: int) -> None:
    get_application(db, app_id)
    db.write("DELETE FROM applications WHERE id = ?", (app_id,))
    for key in ("fit", "letter", "research"):  # what was kept about this job goes with it
        db.delete(f"{key}.{app_id}")


def set_stage(db, app_id: int, stage: str, day: str | None = None, close_reason: str = "") -> dict:
    """Moves a job to a stage and records the day. Moving back (e.g. to saved) adds no
    event; wrong events are removed with delete_event."""
    return move(db, app_id, stage, day, close_reason)[0]


def move(db, app_id: int, stage: str, day: str | None = None, close_reason: str = "") -> tuple[dict, dict]:
    """set_stage, also giving what undoes it: {id, stage, close_reason, event_id} for undo_moves."""
    before = get_application(db, app_id)
    if stage not in STAGES:
        raise StoreError("stage: unknown stage.")
    if stage == "closed":
        if close_reason not in CLOSE_REASONS:
            raise StoreError("close_reason: pick why it closed.")
    else:
        close_reason = ""
    when = _event_day(day)
    with db.transaction() as conn:
        conn.execute("UPDATE applications SET stage = ?, close_reason = ?, updated_at = ? WHERE id = ?",
                     (stage, close_reason, _now(), app_id))
        kind = _event_kind(stage, close_reason)
        event_id = None
        if kind:
            event_id = conn.execute("INSERT INTO events (application_id, kind, day) VALUES (?, ?, ?)",
                                    (app_id, kind, when)).lastrowid
    undo = {"id": app_id, "stage": before["stage"], "close_reason": before.get("close_reason") or "", "event_id": event_id}
    return get_application(db, app_id), undo


def undo_moves(db, moves: list) -> int:
    """Puts jobs back where they were before moves made a moment ago (from move's undo)."""
    if not isinstance(moves, list) or not moves or len(moves) > 1000:
        raise StoreError("Nothing to undo.")
    for m in moves:
        if not isinstance(m, dict) or not isinstance(m.get("id"), int):
            raise StoreError("Nothing to undo.")
        reason = m.get("close_reason") or ""
        if m.get("stage") == "closed" and reason not in CLOSE_REASONS:
            raise StoreError("close_reason: pick why it closed.")
        event = m.get("event_id")
        restore_stage(db, m["id"], m.get("stage"), reason, event if isinstance(event, int) else None)
    return len(moves)


def close_silent(db, ids: list) -> list[dict]:
    """Closes, as "no reply", the given jobs still waiting in Applied; gives what undoes it."""
    if not isinstance(ids, list) or not all(isinstance(i, int) for i in ids):
        raise StoreError("Nothing to close.")
    undo = []
    for i in ids[:1000]:
        if get_application(db, i)["stage"] == "applied":
            undo.append(move(db, i, "closed", None, "no_reply")[1])
    return undo


def restore_stage(db, app_id: int, stage: str, close_reason: str, event_id: int | None) -> dict:
    """Undo of an automatic change (mail.py): back to the stage before, without adding an event."""
    get_application(db, app_id)
    if stage not in STAGES:
        raise StoreError("stage: unknown stage.")
    with db.transaction() as conn:
        conn.execute("UPDATE applications SET stage = ?, close_reason = ?, updated_at = ? WHERE id = ?",
                     (stage, close_reason if stage == "closed" else "", _now(), app_id))
        if event_id:
            conn.execute("DELETE FROM events WHERE id = ? AND application_id = ?", (event_id, app_id))
    return get_application(db, app_id)


def update_event(db, event_id: int, day: str) -> dict:
    ev = db.row("SELECT application_id FROM events WHERE id = ?", (event_id,))
    if ev is None:
        raise KeyError(event_id)
    if not str(day or "").strip():   # an emptied date box became today, moving the step in the chart
        raise StoreError("Write the date of this step.")
    db.write("UPDATE events SET day = ? WHERE id = ?", (_event_day(day), event_id))
    return get_application(db, ev["application_id"])


def delete_event(db, event_id: int) -> dict:
    ev = db.row("SELECT application_id FROM events WHERE id = ?", (event_id,))
    if ev is None:
        raise KeyError(event_id)
    db.write("DELETE FROM events WHERE id = ?", (event_id,))
    return get_application(db, ev["application_id"])


# ---------------------------------------------------------------------------
# Progress chart
# ---------------------------------------------------------------------------

def week_start(d: date) -> date:
    return d - timedelta(days=d.weekday())  # Monday


def _month_start(d: date, back: int = 0) -> date:
    m = d.year * 12 + d.month - 1 - back
    return date(m // 12, m % 12 + 1, 1)


def reply_days(db, start: str, end: str) -> list[str]:
    """The day each job first answered, from start to end: a reply, or straight an interview or an
    offer (a job moved from Applied to Interview counted no reply)."""
    return [r["d"] for r in db.rows(
        "SELECT min(day) AS d FROM events WHERE kind IN ('replied', 'interview', 'offer') "
        "GROUP BY application_id HAVING min(day) BETWEEN ? AND ?", (start, end))]


def stats(db, period: str = "weeks", count: int = 8, on: date | None = None) -> dict:
    """Counts per week (Monday to Sunday) or per calendar month, oldest first."""
    on = on or today()
    if period == "weeks":
        starts = [week_start(on) - timedelta(weeks=i) for i in reversed(range(count))]
    elif period == "months":
        starts = [_month_start(on, i) for i in reversed(range(count))]
    else:
        raise StoreError("period: use weeks or months.")
    buckets = [{"start": s.isoformat(), **{k: 0 for k in CHART_SERIES}} for s in starts]
    for ev in db.rows("SELECT kind, day FROM events WHERE day >= ? AND day <= ?", (starts[0].isoformat(), on.isoformat())):
        series = "rejected" if ev["kind"] == "closed_rejected" else ev["kind"]
        if series not in CHART_SERIES or series == "replied":   # replies: one per job, below
            continue
        day = date.fromisoformat(ev["day"])
        idx = max(i for i, s in enumerate(starts) if s <= day)
        buckets[idx][series] += 1
    for d in reply_days(db, starts[0].isoformat(), on.isoformat()):
        day = date.fromisoformat(d)
        buckets[max(i for i, s in enumerate(starts) if s <= day)]["replied"] += 1
    totals = {k: sum(b[k] for b in buckets) for k in CHART_SERIES}
    # Best bucket = most applications sent (latest one wins a tie); None if nothing was sent.
    best = max(range(len(buckets)), key=lambda i: (buckets[i]["applied"], i)) if totals["applied"] else None
    return {"period": period, "buckets": buckets, "totals": totals, "best": best}


# ---------------------------------------------------------------------------
# Goals and own dates
# ---------------------------------------------------------------------------

def _clean_goal(data: dict, partial: bool) -> dict:
    out = {}
    if "name" in data or not partial:
        out["name"] = _text(data.get("name"), "name")
        if not out["name"]:
            raise StoreError("name: give the goal a name.")
    if "unit" in data:
        out["unit"] = _text(data["unit"], "unit")[:10]
    if "target" in data or not partial:
        try:
            out["target"] = float(data.get("target"))
        except (TypeError, ValueError):
            raise StoreError("target: use a number.") from None
        if not 0 < out["target"] <= 1000:
            raise StoreError("target_per_week: use a number between 1 and 1000.")
    if "counts" in data:
        if data["counts"] not in ("manual", "applications"):
            raise StoreError("counts: use manual or applications.")
        out["counts"] = data["counts"]
    if "sort" in data:
        out["sort"] = int(data["sort"])
    return out


def list_goals(db, on: date | None = None) -> list[dict]:
    """Goals with this week's progress. 'applications' goals count applications sent."""
    start = week_start(on or today())
    end = start + timedelta(days=6)
    goals = db.rows("SELECT * FROM goals ORDER BY sort, id")
    for g in goals:
        if g["counts"] == "applications":
            done = db.row("SELECT count(*) AS n FROM events WHERE kind = 'applied' AND day BETWEEN ? AND ?",
                          (start.isoformat(), end.isoformat()))["n"]
        else:
            done = db.row("SELECT coalesce(sum(amount), 0) AS n FROM goal_log WHERE goal_id = ? AND day BETWEEN ? AND ?",
                          (g["id"], start.isoformat(), end.isoformat()))["n"]
        g["done"] = done
        g["week_start"] = start.isoformat()
    return goals


def _default_goal_names() -> dict[str, dict[str, str]]:
    """The goals setup offers, by language: {"applications": {"en": "Applications", "pt-PT": ...}}."""
    names: dict[str, dict[str, str]] = {}
    for file in (files("jobs_core") / "ui" / "i18n").iterdir():
        if not file.name.endswith(".json"):
            continue
        texts = json.loads(file.read_text("utf-8"))
        for key, text in texts.items():
            if key.startswith("goals.default."):
                names.setdefault(key.removeprefix("goals.default."), {})[file.name.removesuffix(".json")] = text
    return names


def localise_default_goals(db, lang: str) -> None:
    """Setup saves its suggested goals under their names in the language used then. When the
    language changes later, a goal still named like a suggestion (in any language) gets the
    suggestion's name in the new language; a goal the person renamed keeps their name."""
    for texts in _default_goal_names().values():
        new = texts.get(lang)
        if not new:
            continue
        for old in texts.values():
            if old != new:
                db.write("UPDATE goals SET name = ? WHERE name = ?", (new, old))


def create_goal(db, data: dict) -> dict:
    g = _clean_goal(data, partial=False)
    g.setdefault("unit", "")
    g.setdefault("counts", "manual")
    g.setdefault("sort", 0)
    gid = db.write("INSERT INTO goals (name, unit, target, counts, sort) VALUES (?, ?, ?, ?, ?)",
                   (g["name"], g["unit"], g["target"], g["counts"], g["sort"]))
    return next(x for x in list_goals(db) if x["id"] == gid)


def update_goal(db, goal_id: int, data: dict) -> dict:
    if db.row("SELECT id FROM goals WHERE id = ?", (goal_id,)) is None:
        raise KeyError(goal_id)
    g = _clean_goal(data, partial=True)
    if g:
        db.write(f"UPDATE goals SET {', '.join(f'{c} = ?' for c in g)} WHERE id = ?", [*g.values(), goal_id])
    return next(x for x in list_goals(db) if x["id"] == goal_id)


def delete_goal(db, goal_id: int) -> None:
    if db.row("SELECT id FROM goals WHERE id = ?", (goal_id,)) is None:
        raise KeyError(goal_id)
    db.write("DELETE FROM goals WHERE id = ?", (goal_id,))


def log_goal(db, goal_id: int, amount, day: str | None = None) -> dict:
    goal = db.row("SELECT counts FROM goals WHERE id = ?", (goal_id,))
    if goal is None:
        raise KeyError(goal_id)
    if goal["counts"] != "manual":
        raise StoreError("This goal counts by itself.")
    try:
        amount = float(amount)
    except (TypeError, ValueError):
        raise StoreError("amount: use a number.") from None
    if not -100 <= amount <= 100 or amount == 0:
        raise StoreError("amount: use a number between -100 and 100.")
    db.write("INSERT INTO goal_log (goal_id, day, amount) VALUES (?, ?, ?)", (goal_id, _day(day) or today().isoformat(), amount))
    return next(x for x in list_goals(db) if x["id"] == goal_id)


def list_dates(db) -> list[dict]:
    return db.rows("SELECT * FROM dates ORDER BY day, id")


def create_date(db, data: dict) -> dict:
    title = _text(data.get("title"), "title")
    if not title:
        raise StoreError("title: say what the date is for.")
    day = _day(data.get("day"), "day")
    if not day:
        raise StoreError("day: pick a date.")
    did = db.write("INSERT INTO dates (title, day, note) VALUES (?, ?, ?)", (title, day, _text(data.get("note"), "note")))
    return db.row("SELECT * FROM dates WHERE id = ?", (did,))


def delete_date(db, date_id: int) -> None:
    if db.row("SELECT id FROM dates WHERE id = ?", (date_id,)) is None:
        raise KeyError(date_id)
    db.write("DELETE FROM dates WHERE id = ?", (date_id,))


# ---------------------------------------------------------------------------
# Dashboard lists
# ---------------------------------------------------------------------------

def _active(db) -> list[dict]:
    marks = ", ".join("?" * len(ACTIVE))
    return db.rows(f"SELECT id, company, role, stage, deadline, next_step, next_step_date, updated_at "
                   f"FROM applications WHERE stage IN ({marks})", ACTIVE)


def needs_you(db, silence_days: int, on: date | None = None, close_days: int = 21) -> list[dict]:
    """Next steps that are due (today or late), and applications with no reply for a while."""
    on = on or today()
    out = []
    for a in _active(db):
        if a["next_step_date"] and a["next_step_date"] <= on.isoformat():
            late = (on - date.fromisoformat(a["next_step_date"])).days
            out.append({"kind": "due", "late_days": late, **a})
        elif a["stage"] == "applied" and not a["next_step_date"]:
            last = db.row("SELECT max(day) AS d FROM events WHERE application_id = ?", (a["id"],))["d"]
            if last:
                quiet = (on - date.fromisoformat(last)).days
                if quiet >= silence_days:
                    out.append({"kind": "silent", "quiet_days": quiet, "suggest_close": quiet >= close_days, **a})
    out.sort(key=lambda x: -(x.get("late_days", x.get("quiet_days", 0))))
    return out


def your_call(db) -> list[dict]:
    return db.rows("SELECT id, company, role, url, location, work_type, salary, deadline, created_at "
                   "FROM applications WHERE stage = 'lead' ORDER BY created_at DESC, id DESC")


def coming_up(db, on: date | None = None, days: int = 90) -> list[dict]:
    """Upcoming next steps, deadlines of jobs not applied to yet, and own dates."""
    on = on or today()
    first, last = on + timedelta(days=1), on + timedelta(days=days)
    items = []
    for a in _active(db):
        if a["next_step_date"] and first.isoformat() <= a["next_step_date"] <= last.isoformat():
            items.append({"kind": "next_step", "day": a["next_step_date"], "title": a["next_step"],
                          "company": a["company"], "role": a["role"], "stage": a["stage"], "application_id": a["id"]})
    marks = "'lead', 'saved'"
    for a in db.rows(f"SELECT id, company, role, deadline FROM applications WHERE stage IN ({marks}) "
                     "AND deadline BETWEEN ? AND ?", (on.isoformat(), last.isoformat())):
        items.append({"kind": "deadline", "day": a["deadline"], "title": "", "company": a["company"],
                      "role": a["role"], "application_id": a["id"]})
    # The person's own dates (an exam in April) show however far away they are: they were saved
    # and never shown when more than 90 days ahead.
    for d in db.rows("SELECT * FROM dates WHERE day >= ?", (on.isoformat(),)):
        items.append({"kind": "date", "day": d["day"], "title": d["title"], "note": d["note"], "date_id": d["id"]})
    items.sort(key=lambda x: x["day"])
    return items


def tiles(db, needs: list, calls: list, on: date | None = None) -> dict:
    on = on or today()
    count = lambda sql, p=(): db.row(sql, p)["n"]
    return {
        "your_move": len(needs) + len(calls),
        "waiting": count("SELECT count(*) AS n FROM applications WHERE stage = 'applied'"),
        "in_conversation": count("SELECT count(*) AS n FROM applications WHERE stage IN ('replied', 'interview', 'offer')"),
        "replies_this_month": len(reply_days(db, on.replace(day=1).isoformat(), "9999-12-31")),
    }


def first_event_day(db) -> str | None:
    return db.row("SELECT min(day) AS d FROM events")["d"]


def dashboard(db, period: str = "weeks") -> dict:
    s = get_settings(db)
    needs, calls = needs_you(db, s["silence_days"], close_days=s.get("close_days", 21)), your_call(db)
    if s["setup_complete"] and not db.get("cv.text"):
        needs.insert(0, {"kind": "cv"})  # setup's CV step was skipped: a reminder until a CV is read
    started = first_event_day(db)
    week_no = ((week_start(today()) - week_start(date.fromisoformat(started))).days // 7 + 1) if started else None
    return {"today": today().isoformat(), "search_week": week_no, "tiles": tiles(db, needs, calls),
            "stats": stats(db, period), "goals": list_goals(db), "coming_up": coming_up(db),
            "needs_you": needs, "your_call": calls}


# ---------------------------------------------------------------------------
# Profile and settings (stored as JSON in the settings table)
# ---------------------------------------------------------------------------

def get_profile(db) -> dict:
    return json.loads(db.get("profile") or "{}")


def clean_profile(data: dict) -> dict:
    out = {}
    for f in PROFILE_TEXT:
        if f in data:
            out[f] = _text(data[f], f) if f != "summary" else _text(data[f], f, "notes")
    for f in PROFILE_LISTS:
        if f in data:
            if not isinstance(data[f], list) or len(data[f]) > MAX_LIST:
                raise StoreError(f"{f}: expected a list.")
            out[f] = [t for t in (_text(x, f) for x in data[f]) if t]
    for f in PROFILE_RECORDS:
        if f in data:
            if not isinstance(data[f], list) or len(data[f]) > MAX_LIST:
                raise StoreError(f"{f}: expected a list.")
            recs = []
            for r in data[f]:
                if not isinstance(r, dict) or len(r) > 20:
                    raise StoreError(f"{f}: each entry must be a small record.")
                recs.append({str(k)[:40]: _text(v, f, "notes") for k, v in r.items()})
            out[f] = recs
    return out


def put_profile(db, data: dict) -> dict:
    """Replaces the profile with the given fields (unknown fields are dropped)."""
    db.set("profile", json.dumps(clean_profile(data), ensure_ascii=False))
    return get_profile(db)


def get_settings(db) -> dict:
    out = dict(SETTING_DEFAULTS)
    for key in SETTINGS:
        raw = db.get(f"pref.{key}")
        if raw is not None:
            out[key] = json.loads(raw)
    return out


def put_settings(db, data: dict) -> dict:
    changes = {}
    for key, value in data.items():
        rule = SETTINGS.get(key)
        if rule is None:
            raise StoreError(f"{key}: unknown setting.")
        if rule == "day":
            value = _day(value, key)
        elif rule == "object":
            if not isinstance(value, dict) or len(json.dumps(value)) > 10_000:
                raise StoreError(f"{key}: expected a small object.")
        elif rule == "cv_prefs":
            if not isinstance(value, dict) or any(value.get(k) not in v for k, v in CV_PREFS.items()) \
                    or not isinstance(value.get("personal"), list) or not set(value["personal"]) <= set(CV_PERSONAL) \
                    or set(value) != set(CV_PREFS) | {"personal"}:
                raise StoreError(f"{key}: not allowed values.")
        elif rule == "dealbreakers":
            from . import fit
            try:
                value = fit.clean_dealbreakers(value)
            except ValueError as exc:
                raise StoreError(f"{key}: {exc}.") from None
        elif rule == "days":
            if not isinstance(value, list) or not set(value) <= {"mon", "tue", "wed", "thu", "fri", "sat", "sun"}:
                raise StoreError(f"{key}: expected days of the week.")
        elif rule == "notify":
            if not isinstance(value, dict) or set(value) - {"desktop", "digest"} or not all(isinstance(v, bool) for v in value.values()):
                raise StoreError(f"{key}: expected desktop and digest on or off.")
        elif rule == "texts":
            if not isinstance(value, list) or len(value) > 300 or not all(isinstance(x, str) and 0 < len(x) <= 80 for x in value):
                raise StoreError(f"{key}: expected a list of short texts.")
        elif isinstance(rule, range):
            if not isinstance(value, int) or isinstance(value, bool) or value not in rule:
                raise StoreError(f"{key}: choose a number from {rule.start} to {rule.stop - 1}.")
        elif value not in rule:
            raise StoreError(f"{key}: not an allowed value.")
        changes[key] = value
    for key, value in changes.items():
        db.set(f"pref.{key}", json.dumps(value))
    return get_settings(db)
