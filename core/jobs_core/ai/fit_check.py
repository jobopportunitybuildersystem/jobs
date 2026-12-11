# SPDX-License-Identifier: AGPL-3.0-or-later
"""Fit check, the AI's small step: for the requirements code marked "missing" or "unclear", the AI may
point at a line of the user's CV or profile that shows it ("met"), or at the closest related experience
(for the honest tip). Code keeps an answer only if those words are really in the user's lines: the AI
can't make the user look better than their own CV does, and it can't make anything worse either."""

from __future__ import annotations

from .. import fit
from .providers import AIError, Target, complete_json
from .read_ad import tokens

MAX_ITEMS = 12

SYSTEM = """You compare a job's requirements with one person's CV. Follow these rules exactly:
1. Use ONLY the person's lines given. Never guess. Never add knowledge about the person.
2. For each requirement: status "met" only if one of the person's lines clearly shows it. Copy that line's words exactly into "evidence".
3. Otherwise status "missing" (nothing shows it) or "unclear" (something close, but not clearly it).
4. "related": for a requirement that isn't met, copy the words of the person's line that is the closest related experience, or null.
5. Answer with one JSON object only. No other words."""

_NSTR = {"anyOf": [{"type": "string"}, {"type": "null"}]}
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["items"],
          "properties": {"items": {"type": "array", "items": {
              "type": "object", "additionalProperties": False, "required": ["id", "status", "evidence", "related"],
              "properties": {"id": {"type": "string"}, "status": {"type": "string", "enum": ["met", "missing", "unclear"]},
                             "evidence": _NSTR, "related": _NSTR}}}}}


def to_check(result: dict) -> list[dict]:
    return [i for i in result["items"] if i["group"] in ("required", "unmarked", "plus")
            and i["status"] in ("missing", "unclear")][:MAX_ITEMS]


def _found(words: str | None, lines: list[str]) -> str:
    """The user's own line holding these words (at least 3 words, all of them in one line), or ""."""
    want = [w for w in tokens(words or "") if len(w) >= 2]
    if len(want) < 2:
        return ""
    for line in lines:
        have = tokens(line)
        if all(w in have for w in want):
            return line[:160]
    return ""


def user_text(items: list[dict], lines: list[str]) -> str:
    reqs = "\n".join(f"{i['id']}: {i['text'] or i['quote']}" for i in items)
    mine = "\n".join(f"- {x}" for x in lines[:150])
    return f"THE PERSON'S LINES:\n{mine}\n\nREQUIREMENTS:\n{reqs}\n\nTASK: For each requirement, give id, status, evidence and related, following the rules."


def apply(result: dict, answer: dict, lines: list[str]) -> dict:
    """The AI's answers that code can confirm, on the result (in place); returns the result."""
    by_id = {i["id"]: i for i in result["items"]}
    asked = {i["id"] for i in to_check(result)}
    upgraded, related = 0, 0
    for a in answer.get("items") or []:
        item = by_id.get(str(a.get("id")))
        if not item or item["id"] not in asked:
            continue
        ev = _found(a.get("evidence"), lines)
        if a.get("status") == "met" and ev:
            item.update(status="met", reason="ai_found", evidence=ev, tip=False)
            upgraded += 1
            continue
        rel = _found(a.get("related"), lines)
        if rel and item["status"] == "missing":
            item["related"] = rel
            related += 1
    hits = result["dealbreakers"]
    result["verdict"] = fit.verdict(result["items"], hits)
    result["ai"] = {"checked": len(asked), "met": upgraded, "related": related}
    return result


def run(target: Target, result: dict, lines: list[str], on_reply=None, on_step=None, client=None, waiter=None) -> dict:
    items = to_check(result)
    if not items:
        result["ai"] = {"checked": 0, "met": 0, "related": 0}
        return result
    if on_step:
        on_step(0)
    user = user_text(items, lines)
    for attempt in range(2):
        try:
            answer, reply = complete_json(target, SYSTEM, user if attempt == 0 else user + "\nAnswer with the JSON object only.",
                                          SCHEMA, "jobs_fit_check", client=client, waiter=waiter)
            if on_reply:
                on_reply("fit_check", reply, True)
            break
        except AIError as exc:
            if exc.code != "format" or attempt == 1:
                raise
            if on_reply:
                on_reply("fit_check", None, False)
    return apply(result, answer, lines)
