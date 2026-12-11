# SPDX-License-Identifier: AGPL-3.0-or-later
"""The CV's own lines in the other language (CV builder): Portuguese <-> English.

The AI only translates, a few lines per request, and code checks every line it gives back:
the same numbers, the same names of tools, products and acronyms ("SCADA", "Siemens S7",
"PowerShell"), the same [placeholders], and a sensible length. A line that fails keeps the
original wording and is flagged, so the user sees which lines to translate themselves. Nothing
is saved: the user sees the lines in the builder, can change them, and makes the files.
"""

from __future__ import annotations

import re

from .providers import AIError, Target, complete_json

MAX_LINES = 80                  # a long two-page CV has about 60
BATCH = 10
LANGS = {"en": "English", "pt": "European Portuguese (Portugal)"}

SYSTEM = """You translate lines of a person's CV into {lang}. Follow these rules exactly:
1. Translate every line, one by one, in the same order. Never join, split, drop or add lines.
2. Keep the meaning exactly. Never add facts, results, numbers, skills or words of praise.
3. Keep as they are: numbers, dates, names of people, companies, schools and places, names of tools, products and certifications, acronyms, and anything in square brackets.
4. Use the usual words of a CV in {lang}: short, plain, past tense for past jobs.
5. Answer with one JSON object only: {{"lines": ["first line", "second line"]}}, with exactly {n} lines. No other words."""

SCHEMA = {"type": "object", "additionalProperties": False, "required": ["lines"],
          "properties": {"lines": {"type": "array", "items": {"type": "string"}}}}


def _kept(text: str) -> set[str]:
    """What must come through a translation unchanged: numbers, [placeholders], acronyms and
    names with a capital inside or a digit ("SCADA", "S7", "PowerShell", "ISO27001")."""
    words = set(re.findall(r"\d+", text)) | set(re.findall(r"\[[^\]]{1,30}\]", text))
    words |= {w for w in re.findall(r"[A-Za-z][A-Za-z0-9+#.]*", text)
              if sum(c.isupper() for c in w) >= 2 or (re.search(r"\d", w) and re.search(r"[A-Za-z]", w))}
    return {w.rstrip(".") for w in words}


def check(original: str, line: str) -> str | None:
    """Why a translated line is thrown away, or None when it's fine."""
    line = (line or "").strip()
    if not line:
        return "empty"
    if not (0.4 <= len(line) / max(len(original), 1) <= 2.5) and abs(len(line) - len(original)) > 25:
        return "length"
    if _kept(original) - _kept(line):
        return "lost_fact"
    if {w for w in _kept(line) if re.search(r"\d", w)} - _kept(original):
        return "new_number"
    return None


def run(target: Target, lines: list[str], to: str, on_reply=None, on_step=None, client=None, waiter=None) -> dict:
    """{"lines": [{"original", "line" (None when dropped), "dropped"}], ...} in the given order."""
    if to not in LANGS:
        raise AIError("Choose the language to translate into.", "too_short")
    out = []
    for b in range(0, len(lines[:MAX_LINES]), BATCH):
        batch = lines[b:b + BATCH]
        if on_step:
            on_step(b // BATCH)
        system = SYSTEM.format(lang=LANGS[to], n=len(batch))
        user = "LINES:\n" + "\n".join(f"{i + 1}. {x}" for i, x in enumerate(batch)) + \
               f"\n\nTASK: Translate the {len(batch)} lines into {LANGS[to]}, as the rules say."
        got = None
        for attempt in range(2):
            try:
                answer, reply = complete_json(target, system, user if attempt == 0 else user + "\nAnswer with the JSON object only.",
                                              SCHEMA, "jobs_cv_translate", client=client, waiter=waiter)
                if on_reply:
                    on_reply("translate", reply, True)
                got = [str(x) for x in answer.get("lines", [])] if isinstance(answer.get("lines"), list) else None
                if got is not None and len(got) == len(batch):
                    break
                got = None
            except AIError as exc:
                if exc.code != "format":
                    raise
                if on_reply:
                    on_reply("translate", None, False)
        for i, original in enumerate(batch):
            if got is None:
                out.append({"original": original, "line": None, "dropped": "count"})
                continue
            line = re.sub(r"^\s*\d+[.)]\s+", "", got[i]).strip()   # "1. ..." numbering copied back
            reason = check(original, line)
            out.append({"original": original, "line": line if reason is None else None, "dropped": reason})
    return {"lines": out, "provider": target.provider, "model": target.model}
