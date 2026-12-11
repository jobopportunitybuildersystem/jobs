# SPDX-License-Identifier: AGPL-3.0-or-later
"""Interview prep, a "tell me about a time" story: the AI puts the user's own words in STAR order
(Situation, Task, Action, Result). It may reorder and tidy the words, never add facts. Code throws away
any part with a number or a name that isn't in what the user wrote (or the CV line they picked) and leaves
it for the user to write. A result without a number gets a [placeholder], never an invented one."""

from __future__ import annotations

import re

from .cv_prompt import free_text_problem
from .providers import AIError, Target, complete_json

MAX_WORDS = 70
QUESTION_TEXT = {
    "problem": "Tell me about a time you solved a difficult problem.",
    "pressure": "Tell me about a time you worked under pressure or to a tight deadline.",
    "mistake": "Tell me about a time you made a mistake. What did you do?",
    "conflict": "Tell me about a time you disagreed with a colleague or manager.",
    "customer": "Tell me about a time you dealt with a difficult customer or user.",
    "team": "Tell me about a time you helped your team or led others.",
    "improve": "Tell me about a time you improved how something was done.",
    "learn": "Tell me about a time you had to learn something new quickly.",
}

SYSTEM = """You help a person prepare an interview answer from their own words. Follow these rules exactly:
1. Use ONLY the person's words below. Never add facts, numbers, names, tools or results they didn't write.
2. Put them in this order: situation (where and when), task (what they had to do), action (what THEY did, in the first person), result (what changed).
3. If they didn't say the result with a number, write the result in their words and add "[number?]" where a number would help. Never make up a number.
4. Each part at most 60 words, simple sentences, in {lang}.
5. Answer with one JSON object only. No other words."""

SCHEMA = {"type": "object", "additionalProperties": False, "required": ["situation", "task", "action", "result"],
          "properties": {k: {"type": "string"} for k in ("situation", "task", "action", "result")}}


def check(text: str, source: str) -> str | None:
    """Why a part can't be used, or None. [placeholders] are fine: the user fills them in."""
    bare = re.sub(r"\[[^\]]{0,40}\]", "", text)
    if not bare.strip():
        return "empty"
    return free_text_problem(bare, source, MAX_WORDS)


def run(target: Target, question: str, base: str, notes: str, lang: str, on_reply=None, on_step=None,
        client=None, waiter=None) -> dict:
    if on_step:
        on_step(0)
    q = QUESTION_TEXT.get(question, question)
    source = f"{base}\n{notes}"
    user = f"INTERVIEW QUESTION:\n{q}\n\nTHE PERSON'S WORDS:\n{base}\n{notes}".strip() + "\n\nTASK: Put the person's words in STAR order, following the rules."
    system = SYSTEM.replace("{lang}", lang)
    for attempt in range(2):
        try:
            answer, reply = complete_json(target, system, user if attempt == 0 else user + "\nAnswer with the JSON object only.",
                                          SCHEMA, "jobs_star", client=client, waiter=waiter)
            if on_reply:
                on_reply("star", reply, True)
            break
        except AIError as exc:
            if exc.code != "format" or attempt == 1:
                raise
            if on_reply:
                on_reply("star", None, False)
    out, dropped = {}, []
    for k in ("situation", "task", "action", "result"):
        text = str(answer.get(k, "")).strip()
        problem = check(text, source + "\n" + q)
        if problem:
            out[k] = ""
            if problem != "empty":
                dropped.append({"part": k, "text": text, "reason": problem})
        else:
            out[k] = text
    return {"star": out, "dropped": dropped, "provider": target.provider, "model": target.model}
