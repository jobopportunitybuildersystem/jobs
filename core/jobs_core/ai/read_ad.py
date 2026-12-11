# SPDX-License-Identifier: AGPL-3.0-or-later
"""Task: read a job ad. The AI only finds and copies; code checks and decides.

Why it is built like this (so that small models running on a normal computer do it well):
* Three small requests instead of one big one: facts, requirements, the rest.
  Each has one short instruction, a fixed JSON shape and examples of the answer.
* The ad comes first in every request and the instructions are the same, so the local
  engine can reuse its work on the ad between the three requests (prompt cache).
* Every item must come with a "quote": the exact words of the ad that say it.
  Code looks for each quote in the ad. An item whose quote isn't in the ad is removed
  and listed under "removed", so the user sees what was dropped and why.
  Numbers (pay, years, dates) must appear in their quote; "remote/hybrid/on-site" needs a
  word that says so. This is the honesty guard: the AI can't add things the ad doesn't say.
* Code, not the AI, decides: required vs nice-to-have (by keywords in the line or its
  heading), what's "not stated", which questions to ask, the warning signs it can see by
  itself, and the interview-preparation notes.
* The playbook comes from Tiago's interview (milestone 2): first look at the basics, pay
  and contract, requirements and how to apply; facts for dealbreakers (distance, on-site
  only, nights/weekends, too much experience, unreasonable tasks); "not stated" plus a
  list of questions to ask; translate into the user's language and keep the original.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import date

from .providers import AIError, Target, complete_json

RESULT_VERSION = 1
MAX_AD_CHARS = {"local": 16_000, "online": 40_000}  # the local engine has room for about 8000 tokens
LANG_NAMES = {"en": "English", "pt-PT": "European Portuguese (Portugal)"}

FACT_KEYS = ["title", "company", "location", "work_mode", "contract", "hours", "salary", "experience_years",
             "start_date", "deadline", "how_to_apply"]
LIST_KEYS = ["duties", "benefits", "tools", "company_info", "interview_process", "warning_signs"]
REQ_KINDS = ["skill", "experience", "education", "language", "certificate", "other"]
# "Not stated" is checked for these; each has a question to ask (texts are in the UI files).
ASK_WHEN_MISSING = ["salary", "work_mode", "location", "contract", "hours", "start_date"]

SYSTEM = """You help a job seeker read one job ad. Follow these rules exactly:
1. Use ONLY what the job ad says. Never guess. Never add knowledge from outside the ad.
2. For every item, copy into "quote" the exact words from the ad that say it: a short part of the ad, copied character for character (at most 30 words). Do not change, shorten or translate the quote.
3. If the ad does not say something, write null (for a fact) or give an empty list.
4. Write every "text" and "value" in {lang}. Keep every "quote" in the ad's own language, exactly as written.
5. Answer with one JSON object only. No other words."""


def _nullable(props: dict) -> dict:
    return {"anyOf": [{"type": "object", "properties": props, "required": list(props),
                       "additionalProperties": False}, {"type": "null"}]}


def _fact(value_schema: dict) -> dict:
    return _nullable({"value": value_schema, "quote": {"type": "string"}})


def _items(extra: dict | None = None, max_items: int = 15) -> dict:
    props = {"text": {"type": "string"}, **(extra or {}), "quote": {"type": "string"}}
    return {"type": "array", "maxItems": max_items,
            "items": {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}}


STR = {"type": "string"}
STEPS = [
    {"name": "facts", "schema": {
        "type": "object", "additionalProperties": False,
        "properties": {
            "ad_language": {"type": "string", "enum": ["en", "pt", "es", "fr", "de", "other"]},
            "title": _fact(STR), "company": _fact(STR), "location": _fact(STR),
            "work_mode": _fact({"type": "string", "enum": ["remote", "hybrid", "onsite"]}),
            "contract": _fact(STR), "hours": _fact(STR), "salary": _fact(STR),
            "experience_years": _fact({"type": "integer"}),
            "start_date": _fact(STR), "deadline": _fact(STR), "how_to_apply": _fact(STR)},
        "required": ["ad_language"] + FACT_KEYS},
     "task": """TASK: Find these facts in the job ad. For each one give {{"value": ..., "quote": ...}}, or null if the ad doesn't say it.
- title: the job title.
- company: the name of the company that is hiring (not a job website or recruitment agency, unless the ad names no other company). Just the name: in "A Minhotec procura", the company is "Minhotec".
- location: the city, region or country of the job.
- work_mode: "remote", "hybrid" or "onsite". Only if the ad says it in words. "Work from home", "from home" and "teletrabalho" mean "remote".
- contract: the kind of contract (for example permanent, fixed-term, freelance, internship).
- hours: full-time or part-time, working hours, shifts, nights or weekends.
- salary: the pay, as the ad states it (amount, currency, period).
- experience_years: the minimum years of experience asked for, as a whole number.
- start_date: when the job starts.
- deadline: the last day to apply, written as YYYY-MM-DD.
- how_to_apply: how to apply (a link, an email address, steps).
Also give "ad_language": the language the ad is written in: "en", "pt", "es", "fr", "de" or "other".
Example of one fact: "salary": {{"value": "30,000 to 36,000 euros a year", "quote": "€30,000 - €36,000 per year"}}"""},
    {"name": "requirements", "schema": {
        "type": "object", "additionalProperties": False, "required": ["requirements"],
        "properties": {"requirements": _items({"kind": {"type": "string", "enum": REQ_KINDS}}, 25)}},
     "task": """TASK: List what the ad asks the candidate to have or to know: skills, tools, years of experience, education, languages, certificates, driving licence.
One item per requirement: {{"text": a short description in {lang}, "kind": one of "skill", "experience", "education", "language", "certificate", "other", "quote": the exact words from the ad}}.
Include requirements marked as optional too (like "nice to have"). Do not include duties (what the person will do) or benefits. At most 25 items.
Example: {{"text": "3 years of Python", "kind": "experience", "quote": "at least 3 years of experience with Python"}}"""},
    {"name": "details", "schema": {
        "type": "object", "additionalProperties": False, "required": LIST_KEYS,
        "properties": {k: _items() for k in LIST_KEYS}},
     "task": """TASK: From the ad, make these lists. Each item is {{"text": short, in {lang}, "quote": the exact words from the ad}}. Give an empty list when the ad says nothing about it. At most 15 items per list.
- duties: what the person will do in the job.
- benefits: what the company offers besides the salary.
- tools: software, technologies or equipment the ad mentions.
- company_info: facts about the company or the team.
- interview_process: the hiring steps the ad describes.
- warning_signs: things a careful job seeker should question, only if the ad really contains them: asking the candidate to pay, unrealistic pay or promises, asking for bank or identity details before an interview, pressure to decide fast, contact only through a messaging app, or tasks that don't fit the role."""},
]


def schema_for(schema: dict, local: bool) -> dict:
    """The schema sent to the service.

    Local engines enforce it while the model writes, so limits on lengths stop a small
    model that starts repeating itself (it would otherwise write until the token limit).
    Online services don't all accept length limits in strict mode, so they get none;
    code caps the lists afterwards either way."""
    def walk(node):
        if isinstance(node, dict):
            out = {k: walk(v) for k, v in node.items() if local or k not in ("maxItems", "maxLength")}
            if local and out.get("type") == "string" and "enum" not in out:
                out["maxLength"] = 400
            return out
        if isinstance(node, list):
            return [walk(v) for v in node]
        return node
    return walk(schema)


# ---------------------------------------------------------------------------
# Finding quotes in the ad (the honesty guard)
# ---------------------------------------------------------------------------

_TOKEN = re.compile(r"[\w€$£%+#]+", re.UNICODE)


def tokens(text: str) -> list[str]:
    """Lower-case words and numbers; punctuation and spacing don't matter when comparing."""
    text = unicodedata.normalize("NFKC", text).lower()
    return _TOKEN.findall(text)


class Ad:
    """The ad text, prepared for looking up quotes and the line each one is on."""

    def __init__(self, text: str):
        self.text = text
        self.lines = text.splitlines()
        self.words: list[str] = []
        self.word_line: list[int] = []
        for n, line in enumerate(self.lines):
            for w in tokens(line):
                self.words.append(w)
                self.word_line.append(n)
        self.joined = " " + " ".join(self.words) + " "
        # Character offset in `joined` -> word index, for turning a match into a line number.
        self._starts = []
        pos = 1
        for w in self.words:
            self._starts.append(pos)
            pos += len(w) + 1

    def _find(self, words: list[str]) -> int | None:
        """Index of the first word of `words` in the ad, or None."""
        if not words:
            return None
        at = self.joined.find(" " + " ".join(words) + " ")
        if at < 0:
            return None
        lo, hi = 0, len(self._starts) - 1
        while lo < hi:  # binary search for the word starting at at+1
            mid = (lo + hi) // 2
            if self._starts[mid] < at + 1:
                lo = mid + 1
            else:
                hi = mid
        return lo

    def locate(self, quote: str) -> int | None:
        """The line number where the quote is, or None when the ad doesn't contain it.

        Small models sometimes drop or change a word, or join two pieces with "...". A quote
        is accepted when every piece is found word for word, or, for pieces of 5+ words,
        when a run of at least 80 % of its words is found in one place."""
        pieces = [p for p in re.split(r"\.\.\.|…", quote) if tokens(p)]
        if not pieces:
            return None
        first_line = None
        for piece in pieces:
            words = tokens(piece)
            idx = self._find(words)
            if idx is None and len(words) >= 5:
                need = max(4, -(-len(words) * 4 // 5))  # ceil(80 %)
                for size in range(len(words) - 1, need - 1, -1):
                    for start in range(0, len(words) - size + 1):
                        idx = self._find(words[start:start + size])
                        if idx is not None:
                            break
                    if idx is not None:
                        break
            if idx is None:
                return None
            if first_line is None:
                first_line = self.word_line[idx]
        return first_line


# ---------------------------------------------------------------------------
# Checks by code
# ---------------------------------------------------------------------------

NICE_CUES = ["nice to have", "nice-to-have", "preferred", "preferably", "a plus", "is a plus", "bonus", "desirable",
             "advantage", "advantageous", "ideally", "would be great", "valorizamos", "valoriza", "valorizado",
             "valorizada", "valorizados", "valorizadas", "preferencial", "preferência", "preferencialmente",
             "vantagem", "mais valia", "mais-valia", "desejável", "desejáveis", "seria bom", "é um plus",
             "o que valorizamos", "bonus points", "extra points"]
MUST_CUES = ["must", "required", "requirement", "requirements", "mandatory", "essential", "you have", "you bring",
             "you will need", "we require", "minimum", "at least", "need to have", "qualifications",
             "what we are looking for", "what we re looking for", "who you are", "profile", "your profile",
             "what you ll bring", "what you will bring", "what you need", "what you ll need", "about you",
             "o teu perfil", "o seu perfil", "o que procuramos",
             "requisitos", "requisito", "obrigatório", "obrigatória", "imprescindível", "essencial", "exigido",
             "exigida", "necessário", "necessária", "tem de ter", "deve ter", "deverá ter", "mínimo",
             "pelo menos", "perfil", "o que procuramos", "procuramos"]


def _has_cue(text: str, cues: list[str]) -> bool:
    joined = " " + " ".join(tokens(text)) + " "
    return any(" " + " ".join(tokens(c)) + " " in joined for c in cues)


def _starts_with_cue(text: str, cues: list[str]) -> bool:
    joined = " ".join(tokens(text)) + " "
    return any(joined.startswith(" ".join(tokens(c)) + " ") for c in cues)


def _is_heading(line: str) -> bool:
    """A section title such as "Requirements:", "Nice to have" or "## Perfil".
    Short lines that only *contain* a keyword ("Docker is a plus") are items, not titles."""
    s = line.strip().strip("*#_ ").strip()
    if not 0 < len(s) <= 60:
        return False
    return s.endswith(":") or (len(tokens(s)) <= 6 and _starts_with_cue(s, NICE_CUES + MUST_CUES))


def classify(quote: str, line_no: int | None, ad: Ad) -> str:
    """"must", "nice" or "unmarked", from keywords in the quote, its line, or the section title
    above it. Nice-to-have words win over must-have words ("preferred qualifications" is optional)."""
    texts = [quote]
    if line_no is not None:
        texts.append(ad.lines[line_no])
        for n in range(line_no - 1, max(-1, line_no - 31), -1):
            if _is_heading(ad.lines[n]):
                texts.append(ad.lines[n])
                break
    for text in texts:
        if _has_cue(text, NICE_CUES):
            return "nice"
        if _has_cue(text, MUST_CUES):
            return "must"
    return "unmarked"


def _digits(text: str) -> list[str]:
    """Numbers in a text with their thousand separators removed: "€30.000" -> ["30000"]."""
    return [re.sub(r"[ .,  ']", "", m) for m in re.findall(r"\d[\d .,  ']*\d|\d", text)]


NUMBER_WORDS = {1: ["one", "um", "uma"], 2: ["two", "dois", "duas"], 3: ["three", "três", "tres"],
                4: ["four", "quatro"], 5: ["five", "cinco"], 6: ["six", "seis"], 7: ["seven", "sete"],
                8: ["eight", "oito"], 9: ["nine", "nove"], 10: ["ten", "dez"]}
WORK_CUES = {"remote": ["remote", "remotely", "remoto", "remota", "teletrabalho", "home based", "home-based",
                        "work from home", "from home", "à distância", "a distância", "anywhere", "100% remote"],
             "hybrid": ["hybrid", "híbrido", "hibrido", "híbrida", "regime misto", "days in the office",
                        "dias no escritório"],
             "onsite": ["on-site", "onsite", "on site", "in the office", "in-office", "office based", "presencial",
                        "no local", "nas instalações", "nas nossas instalações", "em escritório"]}
SHIFT_CUES = ["night", "nights", "noite", "noites", "noturno", "nocturno", "weekend", "weekends", "fim de semana",
              "fins de semana", "fins-de-semana", "sábado", "sábados", "domingo", "domingos", "saturday", "sunday",
              "shift", "shifts", "turno", "turnos", "rotating", "rotativos", "24/7"]
JUNIOR_CUES = ["junior", "júnior", "entry level", "entry-level", "trainee", "graduate", "estágio", "estagiário",
               "estagiária", "recém licenciado", "recém-licenciado", "intern", "internship"]
# Warning signs code can see by itself. Each regex is searched line by line; the line is the quote.
CODE_FLAGS = {
    "pay_to_apply": r"\b(registration|training|starter|application|joining|onboarding)\s+(fee|kit)\b|\bpay\s+(a|an|the)?\s*fee\b"
                    r"|\btaxa\s+de\s+(inscrição|inscricao|formação|formacao|registo|adesão|adesao)\b"
                    r"|\bpagar\s+(uma\s+)?(taxa|formação|formacao|kit)\b|\bkit\s+inicial\b",
    "messaging_only": r"\b(whatsapp|telegram)\b",
    "bank_details": r"\b(bank\s+(details|account)|iban|credit\s+card|dados\s+banc[áa]rios|nib\b|cart[ãa]o\s+de\s+cr[ée]dito)",
    "crypto": r"\b(bitcoin|crypto|criptomoeda|cripto)\w*",
}


def _num_in(n: str, found: list[str]) -> bool:
    """A number from the AI's value is in the quote, also when written short ("30" for "30000", as in "30k")."""
    return any(q == n or (q.startswith(n) and set(q[len(n):]) <= {"0"}) for q in found)


def _quote_has(quote: str, cues: list[str]) -> bool:
    return _has_cue(quote, cues)


# Portuguese puts an article before names ("A Minhotec procura..."): grammar, not part of the
# name. Without this, "A Minhotec" and "Minhotec" would look like two companies.
PT_ARTICLE = re.compile(r"^(?:A|O|As|Os)\s+(?=[A-ZÀ-Ý0-9])")


def strip_article(name: str) -> str:
    """Drops a leading Portuguese article. Names that really start with one ("O Boticário")
    lose it too: a small price for matching the same company across ads."""
    bare = PT_ARTICLE.sub("", name.strip())
    return bare if bare else name.strip()


def _check_fact(key: str, item, ad: Ad):
    """Returns (cleaned item or None, reason when removed or replaced by the quote)."""
    if not isinstance(item, dict):
        return None, None
    value, quote = item.get("value"), str(item.get("quote") or "").strip()
    if value in (None, "", []) :
        return None, None
    if not quote or ad.locate(quote) is None:
        return None, "quote_not_found"
    if key == "work_mode":
        if value not in WORK_CUES or not _quote_has(quote, WORK_CUES[value]):
            return None, "no_words_for_it"
    elif key == "company":
        if " ".join(tokens(str(value))) not in " ".join(tokens(quote)):
            return None, "value_not_in_quote"
        value = strip_article(str(value))
    elif key == "salary":
        found = _digits(quote)
        if not found or not all(_num_in(n, found) for n in _digits(str(value))):
            return None, "number_not_in_quote"
    elif key == "experience_years":
        if isinstance(value, bool) or not isinstance(value, int) or not 0 < value <= 50:
            return None, "bad_value"
        words = tokens(quote)
        if str(value) not in _digits(quote) and not any(w in words for w in NUMBER_WORDS.get(value, [])):
            return None, "number_not_in_quote"
    elif key == "deadline":
        try:
            day = date.fromisoformat(str(value))
        except ValueError:
            return None, "bad_value"
        if day.day not in [int(d) for d in _digits(quote) if len(d) <= 4]:
            return None, "number_not_in_quote"
        value = day.isoformat()
    elif key in ("title", "contract", "hours", "start_date", "how_to_apply") and added_words(str(value), ad):
        return {"value": quote[:300], "quote": quote[:400]}, "added_words"   # the ad's own words instead
    return {"value": value if not isinstance(value, str) else value.strip()[:300], "quote": quote[:400]}, None


def _unique(texts: list[str]) -> list[str]:
    """Each text once (a skill can be both a requirement and a tool), case and spacing ignored."""
    out, seen = [], set()
    for text in texts:
        key = " ".join(tokens(text))
        if key and key not in seen:
            seen.add(key)
            out.append(text)
    return out


_NAME = re.compile(r"(?<![\w.])([A-ZÀ-Ý][\w\-À-ÿ]*[A-Za-zÀ-ÿ])")


def added_words(text: str, ad: Ad) -> bool:
    """The AI's own wording says something the ad doesn't: a number of two or more digits that
    isn't in the ad, or a name (capitalised, not a common word in English or Portuguese) the ad
    doesn't have. A weak model added "cut costs by 45% at Zorbatech" to a requirement with a real
    quote; only the quote was checked. Small numbers are left alone ("three days" -> "3 days")."""
    from .. import cv_review
    ad_numbers = _digits(ad.text)
    if any(len(n) >= 2 and not _num_in(n, ad_numbers) for n in _digits(text)):
        return True
    ad_words = set(ad.words)
    for m in _NAME.finditer(text):
        word = m.group(1).lower()
        if m.start() == 0 or word in ad_words or all(w in ad_words for w in tokens(word)):
            continue
        if not any(cv_review._speller(lang).known([word]) for lang in ("en", "pt")):
            return True
    return False


def _check_items(items, ad: Ad, where: str, removed: list, keep_kind: bool = False) -> list[dict]:
    out, seen = [], []
    for item in (items if isinstance(items, list) else [])[:25]:
        if not isinstance(item, dict):
            continue
        text, quote = str(item.get("text") or "").strip(), str(item.get("quote") or "").strip()
        if not text:
            continue
        line = ad.locate(quote) if quote else None
        if line is None:
            removed.append({"where": where, "text": text[:200], "quote": quote[:200], "reason": "quote_not_found"})
            continue
        # The same item twice (same line, and one text holds all the words of the other) is kept
        # once. Different items from one line stay: "Windows 10/11, redes TCP/IP e Active
        # Directory" is three requirements, and keeping only the first lost the other two.
        key, words = " ".join(tokens(quote)), set(tokens(text))
        if any(k == key and (words <= w or w <= words) for k, w in seen):
            continue
        seen.append((key, words))
        if added_words(text, ad):   # keep the requirement, in the ad's own words
            removed.append({"where": where, "text": text[:200], "quote": quote[:200], "reason": "added_words"})
            text = quote
        clean = {"text": text[:300], "quote": quote[:400], "line": line}
        if keep_kind:
            clean["kind"] = item.get("kind") if item.get("kind") in REQ_KINDS else "other"
        out.append(clean)
    return out


def code_flags(ad: Ad, facts: dict, duties: list) -> list[dict]:
    flags = []
    for key, pattern in CODE_FLAGS.items():
        for line in ad.lines:
            if re.search(pattern, line, re.IGNORECASE):
                flags.append({"key": key, "quote": line.strip()[:300], "source": "code"})
                break
    years = (facts.get("experience_years") or {}).get("value")
    title = (facts.get("title") or {}).get("quote", "") + " " + str((facts.get("title") or {}).get("value", ""))
    if isinstance(years, int) and years >= 3 and _has_cue(title, JUNIOR_CUES):
        flags.append({"key": "junior_but_years", "n": years, "quote": facts["experience_years"]["quote"],
                      "source": "code"})
    if len(duties) >= 12:
        flags.append({"key": "many_duties", "n": len(duties), "quote": "", "source": "code"})
    return flags


def _shift_facts(facts: dict, ad: Ad) -> list[str]:
    """Lines about nights, weekends or shifts: dealbreaker facts (checked against the user's
    dealbreakers in a later version)."""
    hits = []
    for line in ad.lines:
        if _has_cue(line, SHIFT_CUES):
            hits.append(line.strip()[:300])
    hours = facts.get("hours")
    if hours and _has_cue(hours["quote"], SHIFT_CUES) and hours["quote"] not in hits:
        hits.insert(0, hours["quote"])
    return hits[:5]


def analyse(ad_text: str, raw: dict, ui_lang: str) -> dict:
    """Turns the AI's three answers into the checked result. Works with any of them missing."""
    ad = Ad(ad_text)
    removed: list[dict] = []
    facts_raw = raw.get("facts") if isinstance(raw.get("facts"), dict) else {}
    facts = {}
    for key in FACT_KEYS:
        item, reason = _check_fact(key, facts_raw.get(key), ad)
        if item:
            facts[key] = item
        if reason:
            bad = facts_raw.get(key) or {}
            removed.append({"where": key, "text": str(bad.get("value", ""))[:200], "quote": str(bad.get("quote", ""))[:200],
                            "reason": reason})
    req_raw = raw.get("requirements") if isinstance(raw.get("requirements"), dict) else {}
    reqs = _check_items(req_raw.get("requirements"), ad, "requirements", removed, True)
    groups = {"must": [], "nice": [], "unmarked": []}
    for r in reqs:
        groups[classify(r["quote"], r["line"], ad)].append(r)
    details_raw = raw.get("details") if isinstance(raw.get("details"), dict) else {}
    lists = {k: _check_items(details_raw.get(k), ad, k, removed) for k in LIST_KEYS}
    flags = code_flags(ad, facts, lists["duties"])
    flags += [{"key": "ai", "text": w["text"], "quote": w["quote"], "source": "ai"} for w in lists.pop("warning_signs")]
    # "Not stated" only when the facts step ran: without it, nothing was looked for.
    not_stated = [k for k in ASK_WHEN_MISSING if k not in facts] if "facts" in raw else []
    questions = list(not_stated)
    if "details" in raw and not lists["interview_process"]:
        questions.append("interview_process")
    if groups["unmarked"]:
        questions.append("which_required")
    ad_lang = facts_raw.get("ad_language") if facts_raw.get("ad_language") in ("en", "pt", "es", "fr", "de", "other") else ""
    user_lang = "pt" if ui_lang == "pt-PT" else "en"
    work = (facts.get("work_mode") or {}).get("value", "")
    return {
        "version": RESULT_VERSION,
        "ad_language": ad_lang, "ui_language": ui_lang, "translated": bool(ad_lang) and ad_lang != user_lang,
        "facts": facts,
        "requirements": groups,
        **lists,
        "flags": flags,
        "dealbreaker_facts": {"work_mode": work, "location": (facts.get("location") or {}).get("value", ""),
                              "experience_years": (facts.get("experience_years") or {}).get("value"),
                              "shifts": _shift_facts(facts, ad)},
        "not_stated": not_stated,
        "questions": questions,
        # Interview preparation, kept with the job (the user can read it before an interview).
        "prep": {"examples_for": [d["text"] for d in lists["duties"][:8]],
                 "brush_up": _unique([r["text"] for r in groups["must"] if r["kind"] in ("skill", "certificate", "language")][:10]
                                     + [t["text"] for t in lists["tools"][:5]]),
                 "company": [c["text"] for c in lists["company_info"][:6]],
                 "ask": questions},
        "removed": removed,
        "steps": sorted(k for k in raw if raw[k] is not None),
        "form": {k: v for k, v in {
            "role": (facts.get("title") or {}).get("value", ""),
            "company": (facts.get("company") or {}).get("value", ""),
            "location": (facts.get("location") or {}).get("value", ""),
            "work_type": work,
            "salary": (facts.get("salary") or {}).get("quote", ""),   # the ad's own words for the pay
            "deadline": (facts.get("deadline") or {}).get("value", ""),
        }.items() if v},
    }


# ---------------------------------------------------------------------------
# Running the task
# ---------------------------------------------------------------------------

def prepare(ad_text: str, online: bool) -> tuple[str, bool]:
    """Cleans the ad and cuts it to what the AI can read. Returns (text, was_cut)."""
    text = unicodedata.normalize("NFC", ad_text).replace("\r\n", "\n").replace("\t", " ")
    text = re.sub(r"[  ]{2,}", " ", text)
    text = re.sub(r"\n\s*\n\s*\n+", "\n\n", text).strip()
    limit = MAX_AD_CHARS["online" if online else "local"]
    return (text[:limit], True) if len(text) > limit else (text, False)


def messages(ad_text: str, step: dict, ui_lang: str) -> tuple[str, str]:
    lang = LANG_NAMES.get(ui_lang, "English")
    system = SYSTEM.format(lang=lang)
    user = f"JOB AD:\n-----\n{ad_text}\n-----\n\n" + step["task"].format(lang=lang)
    return system, user


def run(target: Target, ad_text: str, ui_lang: str, on_reply=None, on_step=None, client=None, waiter=None) -> dict:
    """Runs the three steps. on_reply(step_name, Reply|None, ok) records usage; on_step(i) shows progress.
    A step whose answer is unusable is tried once more; if it fails again the result says so."""
    text, cut = prepare(ad_text, target.online)
    if len(tokens(text)) < 20:
        raise AIError("There is too little text to read. Paste the whole job ad.", "too_short")
    raw: dict = {}
    failed = []
    for i, step in enumerate(STEPS):
        if on_step:
            on_step(i)
        system, user = messages(text, step, ui_lang)
        for attempt in range(2):
            try:
                answer, reply = complete_json(target, system, user if attempt == 0 else user +
                                              "\n\nYour last answer was not valid. Answer with the JSON object only.",
                                              schema_for(step["schema"], not target.online), f"jobs_{step['name']}",
                                              client=client, waiter=waiter)
                if on_reply:
                    on_reply(step["name"], reply, True)
                raw[step["name"]] = answer
                break
            except AIError as exc:
                if exc.code != "format":
                    raise
                if on_reply:
                    on_reply(step["name"], None, False)
        else:
            failed.append(step["name"])
    if failed and len(failed) == len(STEPS):
        raise AIError("The AI couldn't give a usable answer. Try again, or run the AI self-test in AI setup.",
                      "format")
    result = analyse(text, raw, ui_lang)
    result["failed_steps"] = failed
    result["cut"] = cut
    result["provider"], result["model"] = target.provider, target.model
    return result


def code_only(ad_text: str, ui_lang: str) -> dict:
    """What code alone can find, for users with no AI: warning signs, shifts, missing basics."""
    text, cut = prepare(ad_text, True)
    result = analyse(text, {}, ui_lang)
    result.update(failed_steps=[], cut=cut, provider="none", model="")
    return result
