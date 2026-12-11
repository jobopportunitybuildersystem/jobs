# SPDX-License-Identifier: AGPL-3.0-or-later
"""Ask the AI about your own job search (the home screen box).

Playbook (Tiago, 25 Nov 2026): answers about applications, profile and CV, saved jobs and prep notes,
and general job-search advice. Never changes anything itself: a change comes back as a button the user
clicks. If the answer isn't in the user's data it says so and what's missing; it never guesses. Sources
are always shown. Answer style chosen by the user on first use.

Framework for weaker AIs: code picks the records a question needs and gives each a code (A12 = the job
with id 12, P1 = profile...); the AI answers only from them and lists the codes it used. Code checks the
codes, the proposed change, and numbers or names that aren't in the records (shown as a warning).
"""

from __future__ import annotations

import json
import re
from datetime import date

from .. import store
from .providers import AIError, Target, complete_json
from .read_ad import tokens

MAX_QUESTION = 500
MAX_CONTEXT = {"local": 12_000, "online": 40_000}
STYLES = {"short": "2 to 4 sentences", "detailed": "a fuller explanation, in short paragraphs",
          "bullets": "a short list of points"}
CHANGE_STAGES = ["", "saved", "applied", "replied", "interview", "offer", "closed"]

SYSTEM = """You answer a job seeker's question about their own job search. Follow these rules exactly:
1. Use ONLY the records below. Each record starts with a code like A12, P1 or T.
2. In "sources" list the codes of every record your answer uses.
3. If the records don't have the answer: set "in_data" to false, say so plainly in "answer", and write in "missing" what information is missing. Never guess.
4. If the question asks for general job-search advice (not about the records): set "general" to true and give practical, honest advice. Never invent facts about the person.
5. You never change anything yourself. If the person asks to change a job (its stage or its next step), fill "change_code" with the job's code (like A12) and the new "change_stage" or "change_next_step" and "change_date" (YYYY-MM-DD). Otherwise leave them empty.
6. Write the answer in {lang}, as {style}. Dates as DD/MM/YYYY.
7. Answer with one JSON object only. No other words."""

SCHEMA = {"type": "object", "additionalProperties": False,
          "required": ["answer", "sources", "in_data", "general", "missing", "change_code", "change_stage",
                       "change_reason", "change_next_step", "change_date"],
          "properties": {"answer": {"type": "string"}, "sources": {"type": "array", "items": {"type": "string"}},
                         "in_data": {"type": "boolean"}, "general": {"type": "boolean"}, "missing": {"type": "string"},
                         "change_code": {"type": "string"}, "change_stage": {"type": "string", "enum": CHANGE_STAGES},
                         "change_reason": {"type": "string", "enum": ["", *store.CLOSE_REASONS]},
                         "change_next_step": {"type": "string"}, "change_date": {"type": "string"}}}


def _d(iso: str | None) -> str:
    """dd/mm/yyyy, as the app shows dates."""
    iso = (iso or "")[:10]
    return f"{iso[8:10]}/{iso[5:7]}/{iso[:4]}" if len(iso) == 10 else iso


def _join(*parts) -> str:
    return "; ".join(p for p in parts if p)


PREP_WORDS = {"prepare", "preparing", "missing", "lack", "gap", "gaps", "fit", "cv", "preparar", "preparo", "falta",
              "faltam", "encaixo", "lacuna", "lacunas"}
NEGATION = re.compile(r"(?i)\b(not|no|missing|lack|lacks|lacking|without|don't|doesn't|isn't|aren't|não|falta|faltam|sem|nenhum|nenhuma)\b")


def records(db, question: str, today: date, limit: int) -> list[tuple[str, str]]:
    """The user's data a question may need, as (code, text), most useful first, within `limit` characters."""
    prof = store.get_profile(db)
    out: list[tuple[str, str]] = [("T", f"Today is {today.strftime('%A')} {_d(today.isoformat())}.")]
    sal = " to ".join(x for x in (prof.get("salary_min"), prof.get("salary_max")) if x)
    out.append(("P1", _join(
        f"Name: {prof.get('name', '')}", f"Lives in: {prof.get('region', '')}",
        "Jobs wanted: " + ", ".join(prof.get("target_titles", [])),
        "Ways of working accepted: " + ", ".join(prof.get("work_types", [])),
        f"Longest commute: {prof.get('max_commute', '')}" if prof.get("max_commute") else "",
        f"Salary aimed for: {sal} {prof.get('currency', '')} {('per ' + prof['salary_period']) if prof.get('salary_period') else ''}".strip() if sal else "",
        f"Can start: {prof.get('notice_period', '')}" if prof.get("notice_period") else "")))
    out.append(("P2", _join("Skills: " + ", ".join(prof.get("skills", [])),
                            "Certificates: " + ", ".join(prof.get("certifications", [])),
                            "Languages: " + ", ".join(" ".join(v for v in (x.get("name"), x.get("level")) if v)
                                                      for x in prof.get("languages") or []))))
    for i, e in enumerate((prof.get("experience") or [])[:10], 1):
        lines = " / ".join(x.strip() for x in str(e.get("description") or "").splitlines() if x.strip())[:400]
        out.append((f"E{i}", _join(f"Work: {e.get('title', '')} at {e.get('company', '')}",
                                   f"from {e.get('start', '')} to {e.get('end') or 'now'}", lines)))
    for i, e in enumerate((prof.get("education") or [])[:5], 1):
        out.append((f"D{i}", _join(f"Education: {e.get('degree', '')}", e.get("school", ""), e.get("end", ""))))
    cv_read = json.loads(db.get("cv.read") or "{}")
    notes = ((cv_read.get("result") or {}).get("notes") or {})
    for i, a in enumerate((notes.get("achievements") or [])[:8], 1):
        out.append((f"R{i}", f"Result from the CV (for interviews): {a}"))
    answers = json.loads(db.get("pref.cv_answers") or "{}")
    for i, (start, why) in enumerate(sorted((answers.get("explained_gaps") or {}).items())[:5], 1):
        out.append((f"B{i}", f"Break from work starting {start}: {why}"))
    from .. import prep
    for i, s in enumerate(prep.stories(db)[:10], 1):
        out.append((f"S{i}", _join(f"Interview story ({s['question']})", *(f"{k}: {s[k]}" for k in prep.STAR if s.get(k)),
                                   s.get("notes", "")[:300] if not any(s.get(k) for k in prep.STAR) else "")))
    for i, (k, v) in enumerate(list(prep.answers(db).items())[:10], 1):
        out.append((f"W{i}", f"Prepared answer about {k.split(':', 1)[-1]}: {v}"))
    for g in store.list_goals(db, today):
        out.append((f"G{g['id']}", f"Weekly goal: {g['name']}: {g['done']:g} of {g['target']:g} {g['unit']} this week"))

    apps = store.list_applications(db)
    events: dict[int, list] = {}
    for e in db.rows("SELECT application_id, kind, day FROM events ORDER BY day"):
        events.setdefault(e["application_id"], []).append(e)
    q = set(tokens(question))
    mentioned = [a for a in apps if (set(tokens(a["company"] or "")) - {"lda", "sa", "the"}) & q
                 or (a["role"] and set(tokens(a["role"])) <= q)]
    if not mentioned and q & {"interview", "interviews", "entrevista", "entrevistas"}:
        mentioned = [a for a in apps if a["stage"] == "interview"]
    if not mentioned and q & PREP_WORDS:   # "what's missing from my CV", "which job should I prepare for"
        mentioned = [a for a in apps if a["stage"] in ("interview", "offer", "replied", "applied", "saved", "lead")][:3]
    for a in mentioned[:4]:
        out.append((f"J{a['id']}", _prep(db, a)))
    for a in apps[:80]:
        hist = ", ".join(f"{e['kind'].replace('closed_', 'closed: ')} {_d(e['day'])}" for e in events.get(a["id"], []))
        stage = a["stage"] + (f" ({a['close_reason']})" if a["stage"] == "closed" and a["close_reason"] else "")
        out.append((f"A{a['id']}", _join(
            f"Job: {a['role'] or '?'} at {a['company'] or '?'}", f"stage: {stage}", f"added {_d(a['created_at'])}",
            f"history: {hist}" if hist else "", a["location"], a["work_type"], f"pay: {a['salary']}" if a["salary"] else "",
            f"deadline {_d(a['deadline'])}" if a["deadline"] else "",
            f"next step: {a['next_step']}" + (f" on {_d(a['next_step_date'])}" if a["next_step_date"] else "") if a["next_step"] else "")))
    kept, size = [], 0
    for code, text in out:
        line = f"{code}: {text}"
        if size + len(line) > limit:
            break
        kept.append((code, text))
        size += len(line) + 1
    return kept


AD_FACTS = [("salary", "pay"), ("contract", "contract"), ("hours", "hours"), ("work_mode", "work mode"),
            ("location", "place"), ("start_date", "starts"), ("deadline", "apply by"), ("how_to_apply", "how to apply")]


def _prep(db, a: dict) -> str:
    """A saved job's interview notes and last fit check."""
    from . import service
    row = service.ad_read_for(db, a["id"])
    parts = [f"Notes for the job {a['role'] or '?'} at {a['company'] or '?'} (A{a['id']})"]
    if row:
        res = row["result"]
        prep = res.get("prep") or {}
        parts += ["examples to prepare: " + " | ".join(prep.get("examples_for", [])[:6]),
                  "skills the ad asks for (not compared with the CV): " + ", ".join(prep.get("brush_up", [])[:8]),
                  "about the company: " + " | ".join(prep.get("company", [])[:4]),
                  "required: " + " | ".join(r["text"] for r in (res.get("requirements") or {}).get("must", [])[:8])]
        # What the ad states (pay, contract, hours, deadline, how to apply): "what's the salary?"
        # had no answer when the job's own fields were left empty. The job's fields win when filled.
        facts = res.get("facts") or {}
        own = {"salary": a.get("salary"), "deadline": a.get("deadline"), "location": a.get("location")}
        said = []
        for key, label in AD_FACTS:
            value = (facts.get(key) or {}).get("value")
            if value not in (None, "") and not own.get(key):
                said.append(f"{label}: {_d(value) if key == 'deadline' else value}")
        if said:
            parts.append("the ad says: " + "; ".join(said))
    saved = json.loads(db.get(f"fit.{a['id']}") or "null")
    if saved:
        r = saved["result"]
        missing = [i["text"] or i["group"] for i in r["items"] if i["status"] == "missing"]
        parts.append(f"fit check {_d(saved['at'])}: {r['verdict']['level']} fit" + (", missing: " + ", ".join(missing[:6]) if missing else ""))
    return _join(*parts)


def context_text(recs: list[tuple[str, str]]) -> str:
    return "\n".join(f"{c}: {t}" for c, t in recs)


def _unchecked(answer: str, known: str) -> list[str]:
    """Numbers and names in the answer that aren't in the records or the question."""
    have = set(tokens(known))
    out = sorted(set(re.findall(r"\d+", answer)) - set(re.findall(r"\d+", known)))
    sentence_start = True
    for w in re.findall(r"[^\W\d_][\w+#.-]*|[.!?:]", answer):
        if w in ".!?:":
            sentence_start = True
            continue
        if not sentence_start and (w[0].isupper() or any(c.isupper() for c in w[1:])) and w.lower().strip(".") not in have:
            out.append(w.strip("."))
        sentence_start = w.endswith(".")  # "records. To": the full stop was read as part of the word
    return out[:6]


def _own_items(recs: list[tuple[str, str]]) -> list[str]:
    """The skills, certificates and languages in the person's profile record (P2)."""
    text = dict(recs).get("P2", "")
    items = []
    for part in text.split("; "):
        items += [x.strip() for x in part.split(":", 1)[-1].split(",") if len(x.strip()) > 1]
    return items


def check(answer: dict, recs: list[tuple[str, str]], question: str, apps: dict[int, dict], today: date) -> dict:
    codes = {c for c, _ in recs}
    known = context_text(recs) + "\n" + question
    text = str(answer.get("answer", "")).strip()[:4000]
    sources = [s for s in dict.fromkeys(str(x).strip() for x in answer.get("sources") or []) if s in codes]
    general = bool(answer.get("general"))
    in_data = bool(answer.get("in_data", True))
    warnings = []
    if not general and in_data:
        if not sources:
            warnings.append({"key": "no_sources"})
        odd = _unchecked(text, known)
        if odd:
            warnings.append({"key": "unchecked", "words": ", ".join(odd)})
    # "...your Python skills, which are not in your records": the AI says the person lacks what they have.
    said = [x for sentence in re.split(r"(?<=[.!?;])\s+", text) if NEGATION.search(sentence)
            for x in _own_items(recs) if re.search(rf"(?i)(?<!\w){re.escape(x.split(' (')[0])}(?!\w)", sentence)]
    if said:
        warnings.append({"key": "contradicts", "words": ", ".join(dict.fromkeys(said))[:200]})
    return {"answer": text, "sources": [{"code": s, "text": dict(recs)[s][:160]} for s in sources],
            "in_data": in_data, "general": general, "missing": str(answer.get("missing", "")).strip()[:300] if not in_data else "",
            "change": _change(answer, apps, today), "warnings": warnings}


def _change(answer: dict, apps: dict[int, dict], today: date) -> dict | None:
    """A change the AI proposes, if it's a real job and allowed values; the user still has to click it."""
    m = re.fullmatch(r"A(\d+)", str(answer.get("change_code", "")).strip())
    if not m or int(m.group(1)) not in apps:
        return None
    a = apps[int(m.group(1))]
    stage = answer.get("change_stage") or ""
    reason = answer.get("change_reason") or ""
    step = str(answer.get("change_next_step") or "").strip()[:200]
    day = str(answer.get("change_date") or "").strip()
    try:
        day = date.fromisoformat(day).isoformat() if day else ""
    except ValueError:
        day = ""
    if stage not in CHANGE_STAGES[1:] or stage == a["stage"]:
        stage = ""
    if stage == "closed" and reason not in store.CLOSE_REASONS:
        reason = "rejected"
    if stage != "closed":
        reason = ""
    if not stage and not step:
        return None
    return {"application_id": a["id"], "company": a["company"], "role": a["role"], "stage": stage,
            "close_reason": reason, "next_step": step, "next_step_date": day if step else ""}


def run(target: Target, db, question: str, lang: str, style: str, today: date | None = None,
        on_reply=None, on_step=None, client=None, waiter=None, recs=None) -> dict:
    today = today or date.today()
    recs = recs or records(db, question, today, MAX_CONTEXT["online" if target.online else "local"])
    if on_step:
        on_step(0)
    system = SYSTEM.replace("{lang}", lang).replace("{style}", STYLES.get(style, STYLES["short"]))
    user = f"RECORDS:\n{context_text(recs)}\n\nQUESTION:\n{question.strip()[:MAX_QUESTION]}"
    for attempt in range(2):
        try:
            answer, reply = complete_json(target, system, user if attempt == 0 else user + "\nAnswer with the JSON object only.",
                                          SCHEMA, "jobs_ask", client=client, waiter=waiter)
            if on_reply:
                on_reply("ask", reply, True)
            break
        except AIError as exc:
            if exc.code != "format" or attempt == 1:
                raise
            if on_reply:
                on_reply("ask", None, False)
    apps = {a["id"]: a for a in store.list_applications(db)}
    out = check(answer, recs, question, apps, today)
    out.update(provider=target.provider, model=target.model)
    return out
