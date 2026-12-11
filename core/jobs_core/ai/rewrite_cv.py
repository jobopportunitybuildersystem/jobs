# SPDX-License-Identifier: AGPL-3.0-or-later
"""Duties into results: one small AI request per CV line, checked by code (CV review, "results").

The AI may only reshape the line. Numbers it doesn't have become placeholders in square brackets
("[number]", "[%]") for the user to fill in; code throws away any suggestion with a number, a name
or a tool that isn't in the original line (the CV honesty rule: never invent)."""

from __future__ import annotations

import re

from .providers import AIError, Target, complete_json
from .read_ad import tokens

MAX_LINES = 5
MAX_WORDS = 30

SYSTEM = """You help a person improve one line of their own CV. Follow these rules exactly:
1. Rewrite the line so it shows a result or an effect, not only a duty.
2. Never invent facts or numbers. Where a number would help, write a placeholder in square brackets for the person to fill in, like [number], [%] or [hours saved].
3. Keep every fact of the original line. Do not add tools, companies, job titles, skills or names that the line doesn't mention.
4. Use at most 25 words, in the same language as the original line.
5. Answer with one JSON object only: {"line": "the new line"}. No other words."""

SCHEMA = {"type": "object", "additionalProperties": False, "required": ["line"], "properties": {"line": {"type": "string"}}}
EXAMPLE = 'Example: "Responsible for the shop\'s stock orders" -> {"line": "Placed the shop\'s stock orders every week, keeping [%] of products in stock"}'


def check(original: str, line: str) -> str | None:
    """Why a suggestion is thrown away, or None when it's fine."""
    line = (line or "").strip()
    if not line or line.lower() == original.strip().lower():
        return "same"
    outside = re.sub(r"\[[^\]]{1,30}\]", " ", line)  # placeholders are allowed to be anything short
    if len(outside.split()) > MAX_WORDS:
        return "too_long"
    if set(re.findall(r"\d+", outside)) - set(re.findall(r"\d+", original)):
        return "new_number"
    # Every fact of the original stays: its numbers ("300 users" must not become "[number] users") and its names.
    if set(re.findall(r"\d+", original)) - set(re.findall(r"\d+", outside)):
        return "lost_fact"
    have = set(tokens(outside))
    for i, w in enumerate(re.findall(r"[^\W\d_][\w+#.-]*", original)):
        if ((i > 0 and w[0].isupper()) or any(c.isupper() for c in w[1:])) and w.lower().strip(".") not in have:
            return "lost_fact"
    known = set(tokens(original))
    words = re.findall(r"[^\W\d_][\w+#.-]*", outside)
    for i, w in enumerate(words):
        # A name or a tool: capitalised (not first) or with capitals/digits inside, like "AWS" or "PowerBI".
        looks_named = (i > 0 and w[0].isupper()) or any(c.isupper() for c in w[1:])
        if looks_named and w.lower().strip(".") not in known:
            return "new_name"
    return None


def run(target: Target, lines: list[str], on_reply=None, on_step=None, client=None, waiter=None) -> dict:
    out = []
    for i, original in enumerate(lines[:MAX_LINES]):
        if on_step:
            on_step(i)
        user = f"LINE:\n{original}\n\nTASK: Rewrite the line as the rules say.\n{EXAMPLE}"
        suggestion, reason = None, "format"
        for attempt in range(2):
            try:
                answer, reply = complete_json(target, SYSTEM, user if attempt == 0 else user + "\nAnswer with the JSON object only.",
                                              SCHEMA, "jobs_cv_rewrite", client=client, waiter=waiter)
                if on_reply:
                    on_reply("rewrite", reply, True)
                suggestion = str(answer.get("line", "")).strip()
                reason = check(original, suggestion)
                break
            except AIError as exc:
                if exc.code != "format":
                    raise
                if on_reply:
                    on_reply("rewrite", None, False)
        out.append({"original": original, "line": suggestion if reason is None else None, "dropped": reason})
    return {"lines": out, "provider": target.provider, "model": target.model}
