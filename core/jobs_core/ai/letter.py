# SPDX-License-Identifier: AGPL-3.0-or-later
"""Cover letter, the AI's step: reword the code's letter into natural sentences, part by part, using only
the facts code picked, translated into the letter's language when the CV is in another one (Tiago, 28 Nov
2026: "AI translates"). Code checks every part: one with a number or a name that isn't in the facts, or too
long, is thrown away and the code's sentence stays (the reason is shown)."""

from __future__ import annotations

import json
import re

from .cv_prompt import free_text_problem
from .providers import AIError, Target, complete_json

LIMITS = {"opening": 45, "proof": 90, "gap": 45, "closing": 40, "email": 110}
LANG = {"en": "English", "pt": "European Portuguese (Portugal)"}

SYSTEM = """You improve the wording of a short cover letter. Follow these rules exactly:
1. Use ONLY the facts and the draft given. Never add skills, results, numbers, names, dates or reasons that aren't there.
2. Keep each part's meaning; make it read naturally, plain and direct, first person.
3. Never use clichés like "passionate", "dynamic", "team player", "I am writing to apply" (or in Portuguese "dinâmico", "proativo", "venho por este meio").
4. Word limits: opening 40, proof 80, gap 40, closing 35, email 100. If a part in the draft is empty, leave it empty.
5. Write everything in {lang}. Facts or draft parts in another language (for example copied from an English CV) must be translated into {lang}. Keep numbers as they are, and keep the names of tools, companies, certificates and job titles exactly as written.
6. Answer with one JSON object only. No other words."""

SCHEMA = {"type": "object", "additionalProperties": False, "required": list(LIMITS),
          "properties": {k: {"type": "string"} for k in LIMITS}}


def facts_text(f: dict) -> str:
    lines = [f"Name: {f['name']}", f"Job: {f['role']} at {f['company']}", f"Most recent job title: {f['recent']}"]
    if f["duty"]:
        lines.append(f"A duty in the ad that matches their work: {f['duty']}")
    lines += [f"Their result (from their CV): {r}" for r in f["results"]]
    if f["musts"]:
        lines.append("Required things they have (shown in their CV): " + "; ".join(f["musts"]))
    if f["gap"]:
        lines.append(f"Required thing they lack: {f['gap']['missing']}. Their closest real experience: {f['gap']['related']}")
    if f["notice"]:
        lines.append(f"Can start: {f['notice']}")
    return "\n".join(lines)


def run(target: Target, f: dict, draft: dict, on_reply=None, on_step=None, client=None, waiter=None) -> dict:
    if on_step:
        on_step(0)
    source = facts_text(f)
    # Real JSON (double quotes): Python's own format (single quotes) taught weaker models to answer in it.
    user = (f"FACTS:\n{source}\n\nDRAFT (one JSON object):\n"
            + json.dumps({k: draft.get(k, "") for k in LIMITS}, ensure_ascii=False, indent=1)
            + "\n\nTASK: Improve the wording of each part, following the rules.")
    system = SYSTEM.replace("{lang}", LANG[f["lang"]])
    for attempt in range(2):
        try:
            out, reply = complete_json(target, system, user if attempt == 0 else user + "\nAnswer with the JSON object only.",
                                       SCHEMA, "jobs_letter", client=client, waiter=waiter)
            if on_reply:
                on_reply("letter", reply, True)
            break
        except AIError as exc:
            if exc.code != "format" or attempt == 1:
                raise
            if on_reply:
                on_reply("letter", None, False)
    known = source + "\n" + " ".join(str(v) for v in draft.values())
    parts, dropped, worded = dict(draft), [], 0
    for k, limit in LIMITS.items():
        text = str(out.get(k, "")).strip()
        if not draft.get(k, "").strip():
            continue  # the AI may not add a part code left empty (e.g. no gap to mention)
        problem = free_text_problem(text, known, limit)
        if not problem and set(re.findall(r"\d+", draft[k])) - set(re.findall(r"\d+", text)):
            problem = "lost_fact"  # "cut downtime by 20% in 2023" must not become "cut downtime in 2023"
        if problem:
            if problem != "empty":
                dropped.append({"part": k, "text": text, "reason": problem})
        else:
            parts[k] = text
            worded += 1
    return {"parts": parts, "dropped": dropped, "worded": worded, "provider": target.provider, "model": target.model}
