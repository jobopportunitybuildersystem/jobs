# SPDX-License-Identifier: AGPL-3.0-or-later
"""Mock interview (Tiago, 27 Nov 2026): questions picked by code for a chosen job (its must-haves and
duties, the user's weak spots, gaps or change of field) plus common "tell me about a time" and classic
questions. After each answer: checks by code (length, a number in the result, "I" vs "we", a question at
the end), then an AI coach adds one honest tip. When an answer is vague, code asks at most one follow-up
(the AI may only word it). Sessions are saved so the user sees progress.

Code picks the questions, the checks and when to follow up, so a weak AI only writes one short tip.
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import date, datetime

from . import fit, prep, store
from .ai.read_ad import tokens

MAX_SESSIONS = 20
LENGTHS = (6, 8)
# Question texts, by kind. {role} {company} {req} {duty} {from} {to} are filled by code.
Q = {
    "en": {
        "opening": "Tell me about yourself.",
        "why_job": "Why do you want to work as {role} at {company}?",
        "why_any": "Why are you looking for a new job now?",
        "must": "This role needs {req}. Tell me about your experience with it.",
        "weak": "This role needs {req}. How would you handle that part of the job?",
        "duty": "Here you would {duty}. How would you go about it?",
        "gap": "I see a break from {from} to {to}. What were you doing then?",
        "change": "Why are you moving from {from} to {to}?",
        "strength": "What would your last manager say is your biggest strength?",
        "closing": "Do you have any questions for us?",
        **{f"star_{k}": v for k, v in {
            "problem": "Tell me about a time you solved a difficult problem.",
            "pressure": "Tell me about a time you worked under pressure or to a tight deadline.",
            "mistake": "Tell me about a time you made a mistake. What did you do?",
            "conflict": "Tell me about a time you disagreed with a colleague or manager.",
            "customer": "Tell me about a time you dealt with a difficult customer or user.",
            "team": "Tell me about a time you helped your team or led others.",
            "improve": "Tell me about a time you improved how something was done.",
            "learn": "Tell me about a time you had to learn something new quickly."}.items()},
        "follow_action": "What exactly did YOU do, step by step?",
        "follow_result": "What was the result? Can you put a number on it?",
        "follow_detail": "Can you give me a concrete example?",
    },
    "pt": {
        "opening": "Fale-me um pouco de si.",
        "why_job": "Porque quer trabalhar como {role} na {company}?",
        "why_any": "Porque está à procura de um novo emprego agora?",
        "must": "Esta função pede {req}. Fale-me da sua experiência com isso.",
        "weak": "Esta função pede {req}. Como lidaria com essa parte do trabalho?",
        "duty": "Aqui iria {duty}. Como faria isso?",
        "gap": "Vejo uma pausa de {from} a {to}. O que fez nesse tempo?",
        "change": "Porque quer mudar de {from} para {to}?",
        "strength": "O que diria o seu último chefe que é o seu ponto mais forte?",
        "closing": "Tem alguma pergunta para nós?",
        **{f"star_{k}": v for k, v in {
            "problem": "Fale-me de uma vez em que resolveu um problema difícil.",
            "pressure": "Fale-me de uma vez em que trabalhou sob pressão ou com um prazo apertado.",
            "mistake": "Fale-me de uma vez em que cometeu um erro. O que fez?",
            "conflict": "Fale-me de uma vez em que discordou de um colega ou chefe.",
            "customer": "Fale-me de uma vez em que lidou com um cliente ou utilizador difícil.",
            "team": "Fale-me de uma vez em que ajudou a sua equipa ou liderou outros.",
            "improve": "Fale-me de uma vez em que melhorou a forma como algo era feito.",
            "learn": "Fale-me de uma vez em que teve de aprender algo novo depressa."}.items()},
        "follow_action": "O que fez VOCÊ, exatamente, passo a passo?",
        "follow_result": "Qual foi o resultado? Consegue pôr um número nisso?",
        "follow_detail": "Pode dar-me um exemplo concreto?",
    },
}
# Kinds where the answer should be a story (STAR) with a result.
STORY_KINDS = {"must", "weak", "duty"} | {f"star_{k}" for k in prep.QUESTIONS}
I_WORDS = {"en": ({"i", "me", "my", "i'm", "i've", "myself"}, {"we", "our", "us", "we're", "we've"}),
           # Not "nos": in Portuguese it's mostly "in the" ("nos computadores"), so it made answers look like "we".
           "pt": ({"eu", "meu", "minha", "meus", "minhas", "comigo", "fiz", "consegui", "resolvi", "decidi", "criei"},
                  {"nós", "nosso", "nossa", "nossos", "nossas", "fizemos", "conseguimos", "decidimos", "resolvemos"})}
FILLERS = {"en": ["um", "uh", "like", "basically", "you know", "kind of", "sort of"],
           "pt": ["tipo", "pronto", "basicamente", "portanto", "hum", "quer dizer"]}
NUMBER_WORDS = r"\b(one|two|three|four|five|six|seven|eight|nine|ten|twenty|hundred|thousand|half|dozen|um|uma|dois|duas|três|tres|quatro|cinco|seis|sete|oito|nove|dez|vinte|cem|cento|mil|metade|dobro)\b"


def lang_of(settings: dict) -> str:
    return "pt" if settings.get("language") == "pt-PT" else "en"


def _ym(d: str) -> str:
    return f"{d[5:7]}/{d[:4]}" if d and len(d) >= 7 else d or ""


def _short(text: str, n: int = 90) -> str:
    text = re.sub(r"\s+", " ", text or "").strip().rstrip(".")
    return text if len(text) <= n else text[:n].rsplit(" ", 1)[0] + "…"


def plan(db, application_id: int | None, length: int, today: date | None = None) -> tuple[list[dict], dict | None]:
    """The questions, in interview order: (questions, job summary)."""
    from .ai import service as ai_service
    today = today or date.today()
    lang = lang_of(store.get_settings(db))
    T = Q[lang]
    profile = store.get_profile(db)
    s = store.get_settings(db)
    cv_text = db.get("cv.text") or ""
    picks: list[tuple[int, str, dict]] = []   # (priority, kind, vars): lower priority number = kept first
    job = None
    if application_id:
        a = store.get_application(db, application_id)
        job = {"id": a["id"], "role": a["role"] or "", "company": a["company"] or ""}
        if a["role"] and a["company"]:
            picks.append((1, "why_job", {"role": a["role"], "company": a["company"]}))
        else:
            picks.append((1, "why_any", {}))
        row = ai_service.ad_read_for(db, a["id"])
        if row:
            res = fit.check(profile, cv_text, a, row, s.get("dealbreakers"), today)
            met = [i for i in res["items"] if i["group"] == "required" and i["status"] == "met" and i["text"]]
            missing = [i for i in res["items"] if i["group"] == "required" and i["status"] == "missing" and i["text"]]
            for n, i in enumerate(met[:2]):
                picks.append((2 + n * 3, "must", {"req": _short(i["text"], 60)}))
            if missing:
                picks.append((4, "weak", {"req": _short(missing[0]["text"], 60)}))
            duties = row["result"].get("duties") or []
            if duties:
                d = _short(duties[0].get("text", ""), 80)
                picks.append((6, "duty", {"duty": d[0].lower() + d[1:] if d else d}))
    else:
        picks.append((1, "why_any", {}))
    picks.append((0, "opening", {}))
    # A "tell me about a time": one the user has a story for (practice it), else the commonest one.
    have = [st["question"] for st in prep.stories(db) if st["question"] in prep.QUESTIONS]
    first = have[0] if have else "problem"
    picks.append((3, f"star_{first}", {}))
    second = next(k for k in ("pressure", "mistake", "team", "learn", "customer") if k != first)
    picks.append((7, f"star_{second}", {}))
    # More of them, kept only when there aren't enough other questions ("8 questions" gave 7 without a
    # job): their weight puts them after every other question.
    extra = [k for k in ("mistake", "team", "learn", "customer", "pressure") if k not in (first, second)]
    picks.append((8.5, f"star_{extra[0]}", {}))
    picks.append((8.6, f"star_{extra[1]}", {}))
    gaps = (((json.loads(db.get("cv.read") or "{}").get("result") or {}).get("notes") or {}).get("gaps") or [])
    gather_change = None
    jobs_hist = profile.get("experience") or []
    from . import cv_build
    if cv_build.recommend(profile, fit.user_years(profile, today), s.get("cv_prefs") or {})["why"] == "career_change" and jobs_hist:
        gather_change = {"from": jobs_hist[0].get("title", ""), "to": (profile.get("target_titles") or [""])[0]}
    if gaps:
        picks.append((5, "gap", {"from": _ym(gaps[-1]["from"]), "to": _ym(gaps[-1]["to"])}))
    elif gather_change and gather_change["to"]:
        picks.append((5, "change", gather_change))
    picks.append((8, "strength", {}))
    picks.append((0.5, "closing", {}))   # always kept, always last
    kept = sorted(picks, key=lambda p: p[0])[:max(LENGTHS[0], min(length, len(picks)))]
    order = {"opening": 0, "why_job": 1, "why_any": 1, "change": 2, "gap": 2, "must": 3, "duty": 4, "weak": 5,
             "strength": 7, "closing": 9}
    kept.sort(key=lambda p: (order.get(p[1], 6), p[0]))
    qs = [{"id": f"q{i}", "kind": k, "text": T[k].format(**v), "vars": v} for i, (_, k, v) in enumerate(kept, 1)]
    return qs, job


def checks(kind: str, answer: str, lang: str, source: str) -> list[dict]:
    """Code's checks on one answer: [{id, ok, vars}]. Same with any AI or none."""
    words = answer.split()
    toks = tokens(answer)
    out = [{"id": "length", "ok": 40 <= len(words) <= 300, "vars": {"n": len(words), "short": len(words) < 40}}]
    if kind == "closing":
        return [{"id": "asks", "ok": "?" in answer, "vars": {}}]
    if kind in STORY_KINDS or kind == "opening":
        mine, ours = I_WORDS[lang]
        n_i, n_we = sum(t in mine for t in toks), sum(t in ours for t in toks)
        out.append({"id": "i_we", "ok": n_i >= n_we, "vars": {"i": n_i, "we": n_we}})
    if kind in STORY_KINDS:
        has_num = bool(re.search(r"\d", answer) or re.search(NUMBER_WORDS, fit.plain(answer)))
        out.append({"id": "number", "ok": has_num, "vars": {}})
    fillers = [f for f in FILLERS[lang] if re.search(r"(?<!\w)" + re.escape(f) + r"(?!\w)", answer.lower())]
    if fillers:
        out.append({"id": "fillers", "ok": len(fillers) < 2, "vars": {"words": ", ".join(fillers)}})
    # Honesty nudge: numbers that aren't in the user's CV, profile or stories. They may be true; check.
    new = sorted(set(re.findall(r"\d+", answer)) - set(re.findall(r"\d+", source)))
    if new:
        out.append({"id": "new_numbers", "ok": False, "vars": {"numbers": ", ".join(new[:5])}})
    return out


def follow_up_kind(kind: str, answer: str, result: list[dict]) -> str | None:
    """Code decides when an interviewer would ask more (at most one per question)."""
    if kind == "closing":
        return None
    by = {c["id"]: c for c in result}
    if by["length"]["vars"]["short"]:
        return "follow_detail"
    if kind in STORY_KINDS and "i_we" in by and not by["i_we"]["ok"]:
        return "follow_action"
    if kind in STORY_KINDS and "number" in by and not by["number"]["ok"]:
        return "follow_result"
    return None


def user_source(db) -> str:
    """The user's own words: CV, profile and stories (for the honesty checks)."""
    p = store.get_profile(db)
    parts = [db.get("cv.text") or "", json.dumps(p, ensure_ascii=False)]
    parts += [json.dumps(s, ensure_ascii=False) for s in prep.stories(db)]
    return "\n".join(parts)


# -- sessions ---------------------------------------------------------------------------------------

def sessions(db) -> list[dict]:
    return json.loads(db.get("mock.sessions") or "[]")


def _save(db, all_: list[dict]) -> None:
    db.set("mock.sessions", json.dumps(all_[:MAX_SESSIONS]))


def get(db, sid: str) -> dict:
    for s in sessions(db):
        if s["id"] == sid:
            return s
    raise KeyError(sid)


def start(db, application_id: int | None, length: int) -> dict:
    if length not in LENGTHS:
        raise store.StoreError("length: 6 or 8 questions.")
    qs, job = plan(db, application_id, length)
    s = {"id": uuid.uuid4().hex[:12], "at": datetime.now().isoformat(timespec="seconds"), "job": job,
         "lang": lang_of(store.get_settings(db)), "questions": qs, "answers": {}, "done": False}
    _save(db, [s, *sessions(db)])
    return s


def answer(db, sid: str, qid: str, text: str, follow: bool = False) -> dict:
    """Stores an answer (or the follow-up's answer) with code's checks; returns the question's record."""
    text = str(text or "").strip()[:4000]
    if not text:
        raise store.StoreError("Write your answer first.")
    if len(text.split()) < 2:
        raise store.StoreError("That's too short to check: say a bit more.")
    all_ = sessions(db)
    s = next((x for x in all_ if x["id"] == sid), None)
    if s is None:
        raise KeyError(sid)
    q = next((x for x in s["questions"] if x["id"] == qid), None)
    if q is None:
        raise KeyError(qid)
    rec = s["answers"].setdefault(qid, {})
    result = checks(q["kind"], text, s["lang"], user_source(db))
    if follow:
        if not rec.get("follow_kind"):
            raise store.StoreError("There's no follow-up question for this answer.")
        rec.update(follow_answer=text, follow_checks=result)
    else:
        rec.clear()
        kind = follow_up_kind(q["kind"], text, result)
        rec.update(answer=text, checks=result, follow_kind=kind,
                   follow_text=Q[s["lang"]][kind] if kind else "", tip="", tip_dropped="")
    s["done"] = all(x["id"] in s["answers"] for x in s["questions"])
    _save(db, all_)
    return rec


def set_coach(db, sid: str, qid: str, tip: str, tip_dropped: str, follow_text: str | None) -> dict:
    all_ = sessions(db)
    s = next(x for x in all_ if x["id"] == sid)
    rec = s["answers"][qid]
    rec.update(tip=tip, tip_dropped=tip_dropped)
    if follow_text and rec.get("follow_kind") and not rec.get("follow_answer"):
        rec["follow_text"] = follow_text
    _save(db, all_)
    return rec


def delete(db, sid: str) -> None:
    _save(db, [s for s in sessions(db) if s["id"] != sid])


def summary(s: dict) -> dict:
    """At the end: what went well and what to practise, by code."""
    answered = [s["answers"][q["id"]] for q in s["questions"] if q["id"] in s["answers"]]
    failed: dict[str, int] = {}
    for rec in answered:
        for c in rec.get("checks", []):
            if not c["ok"]:
                failed[c["id"]] = failed.get(c["id"], 0) + 1
    practise = [q["id"] for q in s["questions"] if q["id"] in s["answers"]
                and sum(not c["ok"] for c in s["answers"][q["id"]].get("checks", [])) >= 2]
    return {"answered": len(answered), "total": len(s["questions"]), "failed": failed, "practise": practise}


def listing(db) -> list[dict]:
    return [{"id": s["id"], "at": s["at"], "job": s["job"], "answered": len(s["answers"]),
             "total": len(s["questions"]), "done": s["done"]} for s in sessions(db)]
