# SPDX-License-Identifier: AGPL-3.0-or-later
"""Mock interview, the AI coach: one honest tip for one answer, and (only when code decided a follow-up
is needed) the follow-up question worded for this answer. Code checks both: a tip or question with a
number or a name that isn't in the question, the answer or the user's own data is thrown away (the
follow-up then uses the app's fixed wording)."""

from __future__ import annotations

from .cv_prompt import free_text_problem
from .providers import AIError, Target, complete_json

TIP_WORDS, FOLLOW_WORDS = 50, 30
ALLOWED = "STAR Situation Task Action Result Situação Tarefa Ação Resultado CV"

SYSTEM = """You coach a person in a practice job interview. Follow these rules exactly:
1. "tip": ONE short, honest, concrete way to make this answer better (at most 40 words). Use only the question, the answer and the person's data. Never suggest claiming something the person didn't say they did. Never invent numbers, names or facts.
2. "follow_up": {follow}
3. Write in {lang}. Speak to the person as "you".
4. Answer with one JSON object only. No other words."""

FOLLOW_ASK = {"follow_action": "ask what exactly THEY did, step by step, about this answer",
              "follow_result": "ask for the result of what they described, and whether they can put a number on it",
              "follow_detail": "ask for one concrete example about this answer"}

SCHEMA = {"type": "object", "additionalProperties": False, "required": ["tip", "follow_up"],
          "properties": {"tip": {"type": "string"}, "follow_up": {"type": "string"}}}


def run(target: Target, question: str, answer: str, failed: list[str], follow_kind: str | None, source: str,
        lang: str, on_reply=None, on_step=None, client=None, waiter=None) -> dict:
    if on_step:
        on_step(0)
    follow = (f"one interviewer question (at most 25 words) to {FOLLOW_ASK[follow_kind]}." if follow_kind
              else 'leave it empty ("").')
    system = SYSTEM.replace("{follow}", follow).replace("{lang}", lang)
    notes = ", ".join(failed) if failed else "none"
    user = (f"THE PERSON'S DATA (CV and profile, shortened):\n{source[:3000]}\n\nINTERVIEW QUESTION:\n{question}\n\n"
            f"THE PERSON'S ANSWER:\n{answer}\n\nWHAT THE APP ALREADY FOUND TO IMPROVE: {notes}\n\nTASK: Give the tip"
            + (" and the follow-up question" if follow_kind else "") + ", following the rules.")
    for attempt in range(2):
        try:
            out, reply = complete_json(target, system, user if attempt == 0 else user + "\nAnswer with the JSON object only.",
                                       SCHEMA, "jobs_mock_coach", client=client, waiter=waiter)
            if on_reply:
                on_reply("mock_coach", reply, True)
            break
        except AIError as exc:
            if exc.code != "format" or attempt == 1:
                raise
            if on_reply:
                on_reply("mock_coach", None, False)
    known = f"{source}\n{question}\n{answer}\n{ALLOWED}"
    tip = str(out.get("tip", "")).strip()
    tip_problem = free_text_problem(tip, known, TIP_WORDS)
    follow_text = str(out.get("follow_up", "")).strip() if follow_kind else ""
    if follow_text and (free_text_problem(follow_text, known, FOLLOW_WORDS) or not follow_text.endswith("?")):
        follow_text = ""
    return {"tip": "" if tip_problem else tip, "tip_dropped": tip_problem if tip_problem and tip_problem != "empty" else "",
            "follow_text": follow_text, "provider": target.provider, "model": target.model}
