# SPDX-License-Identifier: AGPL-3.0-or-later
"""The brutally honest CV review: checks done by code, so every AI (or none) gives the same answer.

Built from Tiago's playbook (docs/milestone-2.md, "CV playbook"):
* rejects in the first 10 seconds: too long or cluttered; no clear target in the top third; errors
  (typos, impossible dates) and unexplained gaps of 6 months or more;
* fixes: duties instead of results (never inventing numbers: the user is asked), missing contact
  details, personal data against the user's own choices, the CV's language, mixed date styles;
* with a saved job: the ad's must-haves the CV doesn't mention ("if you have it, say it").
Verdict: "ready", "needs_work" or "start_over", the 3 fixes that matter most, then the full list.
The user's answers (explained gaps, words that are spelled right) make checks pass.
"""

from __future__ import annotations

import re
from datetime import date
from functools import lru_cache

from .ai import read_cv
from .ai.read_ad import tokens

WORDS_PER_PAGE = 550        # when the file doesn't say how many pages it has
LONG_BLOCK = 60             # words: a line longer than this is a wall of text
TOP_SHARE = 0.33            # "the top third" of the CV
# The order of importance, for the 3 fixes shown first.
PRIORITY = ["no_history", "no_target", "too_long", "typos", "dates_wrong", "gaps", "contact", "walls", "results",
            "missing_must", "personal_extra", "personal_missing", "language", "dates_mixed", "no_target_profile"]
REJECTS = {"too_long", "walls", "no_target", "typos", "dates_wrong", "gaps"}

DUTY_STARTS = ("responsible for", "responsibilities", "duties", "tasks", "in charge of", "worked on",
               "responsável por", "responsável pela", "responsável pelo", "funções", "tarefas", "encarregue de")
DOB = re.compile(r"\b(date of birth|born|d\.?o\.?b\.?|data de nascimento|nascid[oa]|nascimento)\b", re.I)
NATIONALITY = re.compile(r"\b(nationality|nacionalidade|citizenship|cidadania)\b", re.I)
LICENCE = re.compile(r"\b(driving licen[cs]e|driver'?s licen[cs]e|carta de condução|carta de conducao|categoria b)\b", re.I)


@lru_cache(maxsize=2)
def _speller(lang: str):
    from spellchecker import SpellChecker
    return SpellChecker(language=lang, distance=1)  # distance 1: fast, and only near-certain typos


def typos(text: str, lang: str, own_words: set[str]) -> list[dict]:
    """Words that look misspelled, with the likely right word. Only lowercase words (names, brands and
    acronyms are skipped), not in the other language, not the user's own words, and only when the
    dictionary has a close, known correction: a short list of near-certain typos beats a long noisy one."""
    main = _speller("pt" if lang == "pt" else "en")
    other = _speller("en" if lang == "pt" else "pt")
    seen, out = set(), []
    words = re.findall(r"(?<![\w@./-])[a-zà-öø-ÿ]{4,}(?![\w@/-])", text)
    # The first word of a line too (bullets start with a capital), lowercased: "Maintaned" is a typo;
    # names in the middle of lines are left alone.
    words += [m.lower() for m in re.findall(r"(?m)^[\s•·*-]*([A-ZÀ-Ö][a-zà-öø-ÿ]{3,})(?![\w@/-])", text)]
    for word in words:
        if word in seen or word in own_words:
            continue
        seen.add(word)
        if main.known([word]) or other.known([word]):
            continue
        fix = main.correction(word)
        if fix and fix != word and main.known([fix]):
            out.append({"word": word, "fix": fix})
    return out[:15]


def _years(jobs: list[dict], today: date) -> float:
    months = 0
    for j in jobs:
        s = read_cv._months(j.get("start", ""), False)
        e = today.year * 12 + today.month if not j.get("end") else read_cv._months(j["end"], True)
        if s and e and e >= s:
            months += e - s + 1
    return months / 12


def _date_styles(text: str) -> set[str]:
    styles = set()
    if re.search(r"\b(0?[1-9]|1[0-2])/(19|20)\d{2}\b", text):
        styles.add("mm/yyyy")
    if re.search(r"\b(19|20)\d{2}-(0[1-9]|1[0-2])\b", text):
        styles.add("yyyy-mm")
    if re.search(r"\b(jan|feb|fev|mar|apr|abr|may|mai|jun|jul|aug|ago|sep|set|oct|out|nov|dec|dez)[a-zç]*\.?\s+(19|20)\d{2}\b", text, re.I):
        styles.add("month yyyy")
    return styles


def _mentions(cv_tokens: set[str], text: str) -> bool:
    """Whether the CV mentions a requirement: its distinctive words (rare in everyday language, like
    tool names) must appear in the CV. Common words don't count."""
    words = [w for w in tokens(text) if len(w) >= 3]
    rare = [w for w in words if not (_speller("en").known([w]) and _speller("en").word_usage_frequency(w) > 1e-6)
            and not (_speller("pt").known([w]) and _speller("pt").word_usage_frequency(w) > 1e-6)]
    keys = rare or words
    return any(w in cv_tokens for w in keys)


def review(cv_text: str, cv_read: dict, prefs: dict | None, profile: dict, answers: dict,
           ad: dict | None = None, today: date | None = None) -> dict:
    """cv_read: what reading the CV saved (result + info). answers: the user's own
    {"explained_gaps": {"YYYY-MM": text}, "words": [...]}. ad: a saved job's ad reading."""
    today = today or date.today()
    res = cv_read.get("result") or {}
    info = cv_read.get("info") or {}
    prefs = prefs or {"country": "pt", "pages": 0, "language": "en", "personal": ["driving_licence", "city"]}
    found = res.get("profile") or {}
    jobs = [{"start": e.get("start", ""), "end": e.get("end", "")} for e in found.get("experience", [])]
    lines = [ln.strip() for ln in cv_text.splitlines() if ln.strip()]
    checks: list[dict] = []

    def add(cid, ok, **detail):
        checks.append({"id": cid, "ok": ok, "level": "reject" if cid in REJECTS else "fix", **detail})

    # Too long: the user's page limit, or 1 page under 5 years of experience.
    years = _years(jobs, today)
    limit = prefs["pages"] or (1 if years < 5 else 2)
    pages = info.get("pages") or max(1, -(-len(tokens(cv_text)) // WORDS_PER_PAGE))
    add("too_long", pages <= limit, pages=pages, limit=limit, estimated=not info.get("pages"))
    walls = [ln for ln in lines if len(ln.split()) > LONG_BLOCK]
    add("walls", not walls, examples=[w[:120] + "…" for w in walls[:3]])

    # A clear target: one of the jobs the user wants, named in the top third.
    targets = [t for t in profile.get("target_titles", []) if t.strip()]
    top = " ".join(lines[: max(3, int(len(lines) * TOP_SHARE))])
    top_tokens = set(tokens(top))
    if targets:
        named = [t for t in targets if (tw := tokens(t)) and sum(w in top_tokens for w in tw) >= max(1, -(-len(tw) * 2 // 3))]
        add("no_target", bool(named), targets=targets, named=named)
    else:
        add("no_target_profile", False)

    # Errors: typos (dictionaries), dates that can't be right, mixed date styles; gaps of 6+ months.
    lang = "pt" if (res.get("cv_language") or prefs["language"]) == "pt" else "en"
    own = {w.lower() for w in answers.get("words", [])} | {w.lower() for s in profile.get("skills", []) for w in tokens(s)}
    found_typos = typos(cv_text, lang, own)
    add("typos", not found_typos, words=found_typos)
    wrong = [e for e in found.get("experience", [])
             if (e.get("end") and e.get("start") and e["end"] < e["start"])
             or any(d and d[:4].isdigit() and (int(d[:4]), int(d[5:7]) if len(d) >= 7 else 1) > (today.year, today.month)
                    for d in (e.get("start"), e.get("end")))]
    add("dates_wrong", not wrong, jobs=[f"{e.get('title', '')} — {e.get('company', '')}" for e in wrong])
    styles = _date_styles(cv_text)
    add("dates_mixed", len(styles) <= 1, styles=sorted(styles))
    explained = answers.get("explained_gaps", {})
    open_gaps = [g for g in (res.get("notes") or {}).get("gaps", []) if not explained.get(g["from"])]
    add("gaps", not open_gaps, gaps=open_gaps)

    # Fixes.
    bullets = [b for e in found.get("experience", []) for b in (e.get("description") or "").splitlines() if b.strip()]
    with_numbers = [b for b in bullets if re.search(r"\d|%|€|\$", b)]
    duties = [b for b in bullets if b not in with_numbers]
    starts = [b for b in bullets if b.lower().startswith(DUTY_STARTS)]
    weak = len(bullets) >= 3 and (len(with_numbers) < len(bullets) / 3 or starts)
    add("results", not weak, with_numbers=len(with_numbers), total=len(bullets), examples=(starts + duties)[:5])
    missing = [k for k in ("email", "phone") if not found.get(k)]
    add("contact", not missing, missing=missing)
    shows = {"photo": bool(info.get("images")), "birth_date": bool(DOB.search(cv_text)),
             "nationality": bool(NATIONALITY.search(cv_text)), "driving_licence": bool(LICENCE.search(cv_text)),
             "city": bool(found.get("region")) or bool(profile.get("region") and tokens(profile["region"])
                                                       and set(tokens(profile["region"])) <= set(tokens(cv_text)))}
    wanted = set(prefs["personal"])
    extra = [k for k in ("photo", "birth_date", "nationality") if shows[k] and k not in wanted]
    lacking = [k for k in ("driving_licence", "city", "photo") if k in wanted and not shows[k]]
    add("personal_extra", not extra, items=extra, photo_guess=info.get("images") is not None)
    add("personal_missing", not lacking, items=lacking)
    cv_lang = res.get("cv_language") or ""
    want_lang = prefs["language"]
    add("language", want_lang == "both" or not cv_lang or cv_lang == want_lang, cv=cv_lang, want=want_lang)

    # With a saved job: its must-haves the CV doesn't mention.
    if ad:
        cv_tokens = set(tokens(cv_text))
        reqs = (ad.get("requirements") or {})
        not_found = [r for r in reqs.get("must", []) if not _mentions(cv_tokens, r.get("quote", "") + " " + r.get("text", ""))]
        add("missing_must", not not_found, items=[{"text": r["text"], "quote": r["quote"]} for r in not_found][:10],
            nice=[r["text"] for r in reqs.get("nice", []) if not _mentions(cv_tokens, r.get("quote", "") + " " + r.get("text", ""))][:10])

    # No work history found (the AI found none, or the CV has none): the checks about jobs, dates
    # and results had nothing to check and showed as passed. They're left out, and this says why.
    if not found.get("experience"):
        checks[:] = [c for c in checks if c["id"] not in ("dates_wrong", "dates_mixed", "gaps", "results")]
        add("no_history", False)
    failed = [c for c in checks if not c["ok"]]
    rejects = {c["id"] for c in failed if c["level"] == "reject"}
    if len(rejects) >= 3 or {"too_long", "no_target"} <= rejects:
        verdict = "start_over"
    elif failed:
        verdict = "needs_work"
    else:
        verdict = "ready"
    order = {cid: i for i, cid in enumerate(PRIORITY)}
    failed.sort(key=lambda c: order.get(c["id"], 99))
    return {"verdict": verdict, "top": [c["id"] for c in failed[:3]], "checks": checks,
            "years": round(years, 1), "limit": limit, "tailored": bool(ad),
            "partial": bool(res.get("code_only"))}  # read without AI: jobs and dates weren't read
