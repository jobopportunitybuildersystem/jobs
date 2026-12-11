# SPDX-License-Identifier: AGPL-3.0-or-later
"""Interview prep: everything the user should have ready for interviews (real or mock), in one place.

Playbook (Tiago, 25 Nov 2026): saved for interviews and visible to the user: achievements with numbers,
stories for "tell me about a time" (STAR), gaps and changes to explain, weak spots to prepare; per job:
duties and tools, company facts, interview process, questions to ask them.

All by code from what the app already has (the CV reading, the profile, the jobs' ad readings, fit checks
done on the fly). The user's own words are kept: stories ("prep.stories") and honest answers to weak spots
("prep.answers"). The AI only helps put a story in STAR order from the user's own words (ai/star.py).
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import date, datetime

from . import cv_build, fit, store

# Common "tell me about a time" questions; the user picks one per story (or writes their own).
QUESTIONS = ["problem", "pressure", "mistake", "conflict", "customer", "team", "improve", "learn"]
STAR = ["situation", "task", "action", "result"]
MAX_STORIES = 40
ACTIVE = ("lead", "saved", "applied", "replied", "interview", "offer")


def _results(profile: dict, cv_read: dict) -> list[str]:
    """Lines with numbers (results) from the CV reading and the profile's work history."""
    out = list(((cv_read.get("result") or {}).get("notes") or {}).get("achievements") or [])
    for e in profile.get("experience") or []:
        for line in str(e.get("description") or "").splitlines():
            line = line.strip()
            if line and re.search(r"\d|%|€|\$", line) and line not in out:
                out.append(line)
    return out[:30]


def stories(db) -> list[dict]:
    return json.loads(db.get("prep.stories") or "[]")


def save_story(db, data: dict) -> dict:
    """Adds or replaces a story (by id). Only the user's own fields are kept."""
    if not isinstance(data, dict):
        raise store.StoreError("story: expected an object.")
    q = data.get("question", "")
    if q not in QUESTIONS and not (isinstance(q, str) and 0 < len(q.strip()) <= 200):
        raise store.StoreError("question: pick one or write your own.")
    story = {"id": str(data.get("id") or uuid.uuid4().hex[:12])[:20], "question": q.strip(),
             "base": str(data.get("base") or "").strip()[:400], "notes": str(data.get("notes") or "").strip()[:1500],
             **{k: str(data.get(k) or "").strip()[:800] for k in STAR},
             "at": datetime.now().isoformat(timespec="seconds")}
    if not any(story[k] for k in STAR) and not story["notes"]:
        raise store.StoreError("story: write at least what happened.")
    all_ = [s for s in stories(db) if s["id"] != story["id"]]
    if len(all_) >= MAX_STORIES:
        raise store.StoreError(f"story: at most {MAX_STORIES} stories.")
    db.set("prep.stories", json.dumps([story, *all_]))
    return story


def delete_story(db, story_id: str) -> None:
    db.set("prep.stories", json.dumps([s for s in stories(db) if s["id"] != story_id]))


def answers(db) -> dict:
    return json.loads(db.get("prep.answers") or "{}")


def save_answer(db, key: str, text: str) -> dict:
    key, text = str(key or "").strip()[:120], str(text or "").strip()[:1500]
    if not key:
        raise store.StoreError("key: missing.")
    a = answers(db)
    if text:
        a[key] = text
    else:
        a.pop(key, None)
    if len(a) > 300:
        raise store.StoreError("Too many answers saved.")
    db.set("prep.answers", json.dumps(a))
    return a


# Answer bank: common application-form questions, answered once by the user. Some get a suggestion from
# the profile (marked as such); the user's own saved answer always wins.
BANK = ["about", "salary", "notice", "why_leaving", "why_field", "relocate", "travel", "licence", "strength",
        "weakness", "references"]


def bank(db, profile: dict) -> list[dict]:
    saved = answers(db)
    per = {"month": "/month", "year": "/year", "hour": "/hour"}.get(profile.get("salary_period", ""), "")
    pay = " – ".join(x for x in (profile.get("salary_min"), profile.get("salary_max")) if x)
    suggest = {
        "about": " ".join(x for x in (profile.get("headline", ""), profile.get("summary", "")) if x).strip()[:600],
        "salary": f"{pay} {profile.get('currency', '')}{per}".strip() if pay else "",
        "notice": profile.get("notice_period", ""),
    }
    return [{"id": k, "answer": saved.get(f"bank:{k}", ""), "suggested": suggest.get(k, "")} for k in BANK]


def weak_key(text: str) -> str:
    """The same requirement in different ads ("Python", "python") is one weak spot."""
    return " ".join(fit.plain(text).split())[:120]


def gather(db, today: date | None = None) -> dict:
    today = today or date.today()
    from .ai import service as ai_service
    profile = store.get_profile(db)
    s = store.get_settings(db)
    cv_read = json.loads(db.get("cv.read") or "{}")
    cv_text = db.get("cv.text") or ""
    saved_answers = answers(db)

    # Gaps (6+ months, from the CV reading) with the user's own explanation, and a change of field.
    explained = (s.get("cv_answers") or {}).get("explained_gaps") or {}
    gaps = [{"from": g["from"], "to": g["to"], "months": g.get("months"), "text": explained.get(g["from"], "")}
            for g in (((cv_read.get("result") or {}).get("notes") or {}).get("gaps") or [])]
    years = fit.user_years(profile, today)
    rec = cv_build.recommend(profile, years, s.get("cv_prefs") or {})
    jobs_hist = profile.get("experience") or []
    change = None
    if rec["why"] == "career_change" and jobs_hist:
        change = {"from": jobs_hist[0].get("title", ""), "to": ", ".join(profile.get("target_titles", [])),
                  "text": saved_answers.get("change:field", "")}

    # Weak spots: required things the user lacks, across the jobs still open (fit check by code).
    weak: dict[str, dict] = {}
    jobs = []
    for a in store.list_applications(db):
        if a["stage"] not in ACTIVE:
            continue
        row = ai_service.ad_read_for(db, a["id"])
        if not row:
            continue
        full = store.get_application(db, a["id"])
        res = fit.check(profile, cv_text, full, row, s.get("dealbreakers"), today)
        name = " · ".join(x for x in (a["role"], a["company"]) if x)
        # What "Check with AI" confirmed with a line of the user's CV isn't a weak spot.
        saved = json.loads(db.get(f"fit.{a['id']}") or "null")
        confirmed = {weak_key(i["text"] or i["quote"]) for i in (saved or {}).get("result", {}).get("items", [])
                     if i.get("reason") == "ai_found"}
        for it in res["items"]:
            if it["group"] == "required" and it["status"] == "missing":
                k = weak_key(it["text"] or it["quote"])
                if k in confirmed:
                    continue
                w = weak.setdefault(k, {"key": k, "text": it["text"] or it["quote"], "jobs": [], "answer": saved_answers.get(f"weak:{k}", "")})
                w["jobs"].append({"id": a["id"], "name": name})
        if a["stage"] in ("replied", "interview", "offer", "applied"):
            prep = row["result"].get("prep") or {}
            jobs.append({"id": a["id"], "name": name, "stage": a["stage"], "next_step": a["next_step"],
                         "next_step_date": a["next_step_date"], "examples_for": prep.get("examples_for", [])[:6],
                         "brush_up": prep.get("brush_up", [])[:8], "company": prep.get("company", [])[:4],
                         "ask": row["result"].get("questions", []), "interview_process": [
                             x.get("text", "") for x in row["result"].get("interview_process", [])][:4],
                         "verdict": res["verdict"]["level"]})
    order = {"interview": 0, "offer": 1, "replied": 2, "applied": 3}
    jobs.sort(key=lambda j: (order[j["stage"]], j["next_step_date"] or "9999"))
    return {"results": _results(profile, cv_read), "stories": stories(db), "questions": QUESTIONS,
            "gaps": gaps, "change": change,
            "weak_spots": sorted(weak.values(), key=lambda w: -len(w["jobs"]))[:20], "jobs": jobs[:12],
            "has_cv": bool(cv_text), "bank": bank(db, profile)}
