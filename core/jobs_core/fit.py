# SPDX-License-Identifier: AGPL-3.0-or-later
"""Fit check and dealbreakers, by code (the same answer with any AI or none).

Playbook (Tiago, 25 Nov 2026):
* Fit check: a verdict (good / maybe / poor fit) and a checklist of each requirement (met, missing or
  unclear, with the reason). Required skills, location/commute and salary weigh most. A missing required
  skill comes with an honest tip: never claim it; the closest thing the user has; learn it; what to say.
* Dealbreakers: each user sets their own (Tiago's are the examples: too far / on-site only, night or weekend
  shifts, far more experience asked than they have, unreasonable tasks for the role). A job that hits one
  is flagged "skip?" with the reason; the user decides, nothing is hidden.

Code can't measure distance (no maps): "too far" uses the places the user says they can get to.
An AI step (ai/fit_check.py) may only turn "missing"/"unclear" into "met" with a line of the user's CV that
code finds; nothing else.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import date

from . import cv_review
from .ai.read_ad import tokens

DEALBREAKERS = ["too_far", "onsite_only", "shifts", "too_much_experience", "unreasonable_tasks", "no_salary",
                "pay_below", "words"]
DEFAULT_DEALBREAKERS = {"on": [], "places": [], "words": [], "years_over": 3}
SALARY_PERIODS = ["", "month", "year", "hour"]
# Words that don't identify a place ("Ponte de Lima" must not match every "de").
PLACE_STOP = {"de", "do", "da", "dos", "das", "e", "of", "the", "and", "area", "região", "regiao", "distrito",
              "district", "portugal", "concelho", "city", "cidade", "zona", "norte", "sul", "centro"}
STOP = PLACE_STOP | {"a", "o", "em", "com", "para", "in", "with", "for", "to", "on", "or", "ou", "at", "an", "is",
                     "experience", "experiência", "experiencia", "knowledge", "conhecimento", "conhecimentos", "skills",
                     "good", "boa", "bom", "boas", "bons", "strong", "years", "anos", "ano", "year", "required",
                     "obrigatório", "essential", "must", "have", "ter", "de", "level", "nível", "nivel"}
LANGS = {"english": {"english", "inglês", "ingles"}, "portuguese": {"portuguese", "português", "portugues"},
         "spanish": {"spanish", "espanhol", "castelhano", "español"}, "french": {"french", "francês", "frances", "français"},
         "german": {"german", "alemão", "alemao", "deutsch"}, "italian": {"italian", "italiano"}}
PERIOD_WORDS = {
    "month": r"m[eê]s|mensa(l|is)|month(ly)?|/\s*m\b|p\.?\s?m\b|per month|por m[eê]s",
    "year": r"\bano\b|anua(l|is)|year(ly)?|annual(ly)?|/\s*(yr|ano)\b|\bp\.?\s?a\b|per annum|por ano",
    "hour": r"\bhora\b|/\s*h(ora)?\b|hour(ly)?|per hour|por hora|\bh\b",
}
MIN_AMOUNT = {"month": 200, "year": 2000, "hour": 2, "": 100}


def plain(text: str) -> str:
    """Lower case without accents: "Viana do Castelo" and "viana do castelo" are the same place."""
    text = unicodedata.normalize("NFKD", str(text or "")).lower()
    return "".join(c for c in text if not unicodedata.combining(c))


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", plain(text)))


def clean_dealbreakers(value) -> dict:
    """The setting, checked (raises ValueError on bad input)."""
    if not isinstance(value, dict) or set(value) - set(DEFAULT_DEALBREAKERS):
        raise ValueError("unknown keys")
    out = dict(DEFAULT_DEALBREAKERS, **value)
    if not isinstance(out["on"], list) or not set(out["on"]) <= set(DEALBREAKERS):
        raise ValueError("unknown dealbreaker")
    for k in ("places", "words"):
        if not isinstance(out[k], list) or len(out[k]) > 30 or not all(isinstance(x, str) and 0 < len(x.strip()) <= 60 for x in out[k]):
            raise ValueError(f"{k}: a list of short texts")
        out[k] = [x.strip() for x in out[k]]
    if not isinstance(out["years_over"], int) or isinstance(out["years_over"], bool) or not 1 <= out["years_over"] <= 10:
        raise ValueError("years_over: 1 to 10")
    return out


# ---------------------------------------------------------------------------
# The job, as one set of facts (the app's form first filled by hand, the ad reading adds to it)
# ---------------------------------------------------------------------------

def job_facts(app: dict, ad_read: dict | None) -> dict:
    res = (ad_read or {}).get("result") or {}
    facts = res.get("facts") or {}
    val = lambda k: (facts.get(k) or {}).get("value")
    quote = lambda k: (facts.get(k) or {}).get("quote", "")
    return {
        "read": bool(res),
        "text": (ad_read or {}).get("ad_text") or app.get("description") or "",
        "work_mode": val("work_mode") or app.get("work_type") or "",
        "location": val("location") or app.get("location") or "",
        "salary": quote("salary") or app.get("salary") or "",
        "experience_years": val("experience_years"),
        "experience_quote": quote("experience_years"),
        "shifts": (res.get("dealbreaker_facts") or {}).get("shifts") or [],
        "flags": res.get("flags") or [],
        "requirements": res.get("requirements") or {"must": [], "nice": [], "unmarked": []},
    }


def user_years(profile: dict, today: date | None = None) -> float:
    return cv_review._years(profile.get("experience") or [], today or date.today())


# ---------------------------------------------------------------------------
# Places and salary
# ---------------------------------------------------------------------------

def place_match(location: str, places: list[str]) -> str | None:
    """The place (from the user's list) the job's location is in, or None."""
    loc = _words(location)
    for p in places:
        need = _words(p) - PLACE_STOP
        if need and need <= loc:
            return p
    return None


def _amounts(text: str) -> list[float]:
    """Money amounts in a salary text: "1.200 €", "€30,000 - €36,000", "30k", "1 250,50"."""
    out = []
    t = re.sub(r"(?<=\d)[  ](?=\d{3}\b)", "", text)  # "30 000" → "30000"
    for m in re.finditer(r"(?<![\w.,])(\d{1,3}(?:[.,]\d{3})+|\d+)(?:[.,](\d{1,2}))?\s*(k\b)?", t, re.I):
        if re.match(r"\s*(meses|months|x\b|anos|years|h(oras)?\b|dias|days)", t[m.end():], re.I) and not m.group(3):
            continue  # "14 meses", "x 14", "40 horas": not money
        if re.search(r"\bx\s*$", t[:m.start()], re.I):
            continue
        n = float(re.sub(r"[.,]", "", m.group(1)) + ("." + m.group(2) if m.group(2) else ""))
        out.append(n * 1000 if m.group(3) else n)
    return out


def salary_period(text: str) -> str:
    found = [p for p, rx in PERIOD_WORDS.items() if re.search(rx, plain(text))]
    return found[0] if len(found) == 1 else ""


def salary_check(text: str, profile: dict) -> dict:
    """{status, reason, vars}: the ad's pay against the user's minimum, only when both say per month,
    per year or per hour the same way. Never converted (12 or 14 payments a year is a guess)."""
    want = (profile.get("salary_min") or "").strip()
    per = profile.get("salary_period") or ""
    v = {"ad": text.strip()[:120], "min": want, "per": per}
    if not text.strip():
        return {"status": "unclear", "reason": "salary_none", "vars": v}
    ad_per = salary_period(text)
    nums = [n for n in _amounts(text) if n >= MIN_AMOUNT[ad_per]]
    if not nums:
        return {"status": "unclear", "reason": "salary_words", "vars": v}
    mine = _amounts(want)
    if not mine:
        return {"status": "unclear", "reason": "salary_no_target", "vars": v}
    if not per or not ad_per or per != ad_per:
        return {"status": "unclear", "reason": "salary_period", "vars": dict(v, ad_per=ad_per)}
    return {"status": "met" if max(nums) >= mine[0] else "missing",
            "reason": "salary_ok" if max(nums) >= mine[0] else "salary_below", "vars": v}


# ---------------------------------------------------------------------------
# Dealbreakers
# ---------------------------------------------------------------------------

def dealbreaker_hits(job: dict, profile: dict, rules: dict | None, years: float) -> list[dict]:
    """The user's dealbreakers this job hits, each with its reason and the ad's words when there are any.
    Unknown facts never hit: "the ad doesn't say" isn't a reason to skip."""
    rules = dict(DEFAULT_DEALBREAKERS, **(rules or {}))
    on, hits = set(rules["on"]), []
    mode, loc = job["work_mode"], job["location"]
    places = [*rules["places"], *([profile["region"]] if profile.get("region") else [])]
    if "too_far" in on and mode != "remote" and loc and places and not place_match(loc, places):
        hits.append({"id": "too_far", "vars": {"location": loc, "places": ", ".join(places)}})
    if "onsite_only" in on and mode == "onsite":
        hits.append({"id": "onsite_only", "vars": {}})
    if "shifts" in on and job["shifts"]:
        hits.append({"id": "shifts", "vars": {}, "quote": job["shifts"][0]})
    asked = job["experience_years"]
    if "too_much_experience" in on and isinstance(asked, int) and asked >= round(years) + rules["years_over"]:
        hits.append({"id": "too_much_experience", "vars": {"asked": asked, "yours": round(years)},
                     "quote": job["experience_quote"]})
    if "unreasonable_tasks" in on:
        for f in job["flags"]:
            if f.get("key") in ("many_duties", "ai"):
                hits.append({"id": "unreasonable_tasks", "vars": {"n": f.get("n", "")},
                             "quote": f.get("quote") or f.get("text", "")})
                break
    if "no_salary" in on and job["read"] and not job["salary"]:
        hits.append({"id": "no_salary", "vars": {}})
    if "pay_below" in on and job["salary"]:
        s = salary_check(job["salary"], profile)
        if s["reason"] == "salary_below":
            hits.append({"id": "pay_below", "vars": s["vars"]})
    text = plain(job["text"])
    for w in rules["words"]:
        m = re.search(r"(?<!\w)" + re.escape(plain(w)) + r"(?!\w)", text)
        if m:
            line_start = text.rfind("\n", 0, m.start()) + 1
            line_end = text.find("\n", m.end())
            original = job["text"][line_start:line_end if line_end >= 0 else None].strip()[:200]
            hits.append({"id": "words", "vars": {"word": w}, "quote": original})
    return hits


# ---------------------------------------------------------------------------
# The checklist
# ---------------------------------------------------------------------------

def _source(profile: dict, cv_text: str) -> list[str]:
    """The user's own lines: CV text and profile, where evidence is looked for."""
    # Without the list marks a CV's lines start with ("• Answered tickets"): the line can become
    # evidence or "closest experience" inside a sentence of the letter.
    lines = [re.sub(r"^[•●▪■◦○►▸‣⁃–—*·\-]+\s*", "", x.strip()) for x in (cv_text or "").splitlines()]
    lines = [x for x in lines if x]
    lines += [s for s in profile.get("skills", [])] + list(profile.get("certifications", []))
    # Not the jobs wanted (target titles): wanting to be a "SOC Analyst" is no evidence of SOC
    # experience, and it was counted as such ("Experience in a SOC": met, and said in the letter).
    lines += [profile.get("headline", ""), profile.get("summary", "")]
    for e in profile.get("experience") or []:
        lines.append(" — ".join(v for v in (e.get("title"), e.get("company")) if v))
        lines += [b for b in str(e.get("bullets") or e.get("description") or "").splitlines()]
    for e in profile.get("education") or []:
        lines.append(" — ".join(v for v in (e.get("degree"), e.get("school")) if v))
    for x in profile.get("languages") or []:
        lines.append(" ".join(v for v in (x.get("name"), x.get("level")) if v))
    return [x for x in lines if x and x.strip()]


def _common(word: str) -> bool:
    return any(cv_review._speller(lang).known([word]) and cv_review._speller(lang).word_usage_frequency(word) > 1e-6
               for lang in ("en", "pt"))


def _line_with(lines: list[str], word: str) -> str:
    for line in lines:
        if word in tokens(line):
            return line[:160]
    return ""


def _years_in(text: str) -> int | None:
    m = re.search(r"(\d{1,2})\s*\+?\s*(anos|years|yrs|ano|year)", plain(text))
    return int(m.group(1)) if m else None


def _years_item(asked: int, yours: float) -> tuple[str, str]:
    if yours >= asked:
        return "met", "years_ok"
    if yours >= asked - 1:
        return "unclear", "years_close"
    return "missing", "years_short"


def check_requirement(text: str, kind: str, lines: list[str], profile: dict, years: float) -> dict:
    """One requirement against the user's lines: {status, reason, vars, evidence}."""
    words = [w for w in tokens(text) if len(w) >= 3 and w not in STOP and not w.isdigit()]
    have = set(t for line in lines for t in tokens(line))
    langs = [name for name, names in LANGS.items() if names & set(words)]
    if kind == "language" or langs:
        mine = {name for x in profile.get("languages") or [] for name, names in LANGS.items()
                if names & set(tokens(x.get("name", "")))}
        if langs and all(n in mine for n in langs):
            listed = ", ".join(" ".join(v for v in (x.get("name"), x.get("level")) if v) for x in profile.get("languages") or [])
            return {"status": "met", "reason": "lang_found", "vars": {"langs": listed}, "evidence": ""}
        if langs:
            return {"status": "missing", "reason": "not_found", "vars": {}, "evidence": ""}
    asked = _years_in(text)
    if kind == "experience" and asked:
        status, reason = _years_item(asked, years)
        return {"status": status, "reason": reason, "vars": {"asked": asked, "yours": round(years, 1)}, "evidence": ""}
    rare = [w for w in words if not _common(w)]
    if rare:
        found = [w for w in rare if w in have]
        if len(found) * 2 >= len(rare) and found:
            return {"status": "met", "reason": "found", "vars": {}, "evidence": _line_with(lines, found[0])}
        if found:
            return {"status": "unclear", "reason": "partly", "vars": {}, "evidence": _line_with(lines, found[0])}
        return {"status": "missing", "reason": "not_found", "vars": {}, "evidence": ""}
    content = [w for w in words if len(w) >= 4]
    if content and all(w in have for w in content):
        return {"status": "met", "reason": "found", "vars": {}, "evidence": _line_with(lines, content[0])}
    return {"status": "unclear", "reason": "common_words", "vars": {}, "evidence": ""}


def check(profile: dict, cv_text: str, app: dict, ad_read: dict | None, rules: dict | None,
          today: date | None = None) -> dict:
    """The fit check: verdict, dealbreakers hit, and the checklist."""
    job = job_facts(app, ad_read)
    years = user_years(profile, today)
    lines = _source(profile, cv_text)
    items: list[dict] = []
    reqs = job["requirements"]
    asked = job["experience_years"]
    for group, key in (("required", "must"), ("unmarked", "unmarked"), ("plus", "nice")):
        for r in reqs.get(key) or []:
            if r.get("kind") == "experience" and asked and _years_in(r.get("text", "") + " " + r.get("quote", "")) == asked:
                continue  # the same years as the ad's fact: one item for it, below
            res = check_requirement(r.get("text", "") + " " + r.get("quote", ""), r.get("kind", ""), lines, profile, years)
            items.append({"group": group, "text": r.get("text", ""), "quote": r.get("quote", ""), **res,
                          "tip": group != "plus" and res["status"] == "missing"})
    if isinstance(asked, int):
        status, reason = _years_item(asked, years)
        items.append({"group": "experience", "text": "", "quote": job["experience_quote"], "status": status,
                      "reason": reason, "vars": {"asked": asked, "yours": round(years, 1)}, "evidence": "", "tip": False})
    # Where and how: the ways of working the user accepts, then the place.
    modes = profile.get("work_types") or []
    mode = job["work_mode"]
    items.append({"group": "work_mode", "text": "", "quote": "", "evidence": "", "tip": False, "vars": {"mode": mode},
                  **({"status": "unclear", "reason": "mode_unknown"} if not mode else
                     {"status": "met", "reason": "mode_ok"} if not modes or mode in modes else
                     {"status": "missing", "reason": "mode_no"})})
    rules_ = dict(DEFAULT_DEALBREAKERS, **(rules or {}))
    places = [*rules_["places"], *([profile["region"]] if profile.get("region") else [])]
    loc = job["location"]
    lv = {"location": loc, "places": ", ".join(places), "region": profile.get("region", ""),
          "commute": profile.get("max_commute", "")}
    if mode == "remote":
        loc_item = {"status": "met", "reason": "remote"}
    elif not loc:
        loc_item = {"status": "unclear", "reason": "place_unknown"}
    elif place_match(loc, places):
        loc_item = {"status": "met", "reason": "place_ok"}
    elif rules_["places"]:
        loc_item = {"status": "missing", "reason": "place_far"}
    else:
        loc_item = {"status": "unclear", "reason": "place_check"}
    items.append({"group": "location", "text": "", "quote": "", "evidence": "", "tip": False, "vars": lv, **loc_item})
    s = salary_check(job["salary"], profile)
    items.append({"group": "salary", "text": "", "quote": "", "evidence": "", "tip": False, **s})
    if job["shifts"]:
        items.append({"group": "shifts", "text": "", "quote": job["shifts"][0], "status": "unclear", "reason": "shifts",
                      "vars": {}, "evidence": "", "tip": False})
    for i, it in enumerate(items, 1):
        it["id"] = f"R{i}"
    hits = dealbreaker_hits(job, profile, rules, years)
    return {"verdict": verdict(items, hits), "dealbreakers": hits, "items": items, "partial": not job["read"],
            "years": round(years, 1), "ai": None}


HEAVY = {"required", "experience", "work_mode", "location", "salary"}


def verdict(items: list[dict], hits: list[dict]) -> dict:
    """Good / maybe / poor, with the reasons. Required skills, place and pay weigh most."""
    must = [i for i in items if i["group"] == "required"]
    missing_must = [i for i in must if i["status"] == "missing"]
    heavy = [i for i in items if i["group"] in HEAVY]
    why = []
    if hits:
        why.append("dealbreaker")
    for g in ("salary", "location", "work_mode"):
        if any(i["group"] == g and i["status"] == "missing" for i in items):
            why.append(f"{g}_no")
    if len(missing_must) >= 2 and len(missing_must) * 2 > len(must):
        why.append("most_missing")
    if why:
        return {"level": "poor", "why": why, "missing": len(missing_must), "must": len(must)}
    missing_heavy = [i for i in heavy if i["status"] == "missing"]
    unclear_heavy = [i for i in heavy if i["status"] == "unclear"]
    if not missing_heavy and len(unclear_heavy) <= 2:
        return {"level": "good", "why": ["all_met" if not unclear_heavy else "few_unclear"], "missing": 0, "must": len(must)}
    why = (["some_missing"] if missing_heavy else []) + (["many_unclear"] if len(unclear_heavy) > 2 else [])
    return {"level": "maybe", "why": why, "missing": len(missing_must), "must": len(must)}
