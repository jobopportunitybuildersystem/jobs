# SPDX-License-Identifier: AGPL-3.0-or-later
""""Write my CV from a prompt" (capable models only): the user says what CV they want; the AI picks
from the user's own items by number and writes the headline and summary. Code keeps the AI honest:
unknown item numbers are ignored, and a headline or summary with a number or a name that isn't in
the user's CV or profile is thrown away (the old one stays)."""

from __future__ import annotations

import copy
import re

from .providers import AIError, Target, complete_json
from .read_ad import tokens

SYSTEM = """You help a person build their own CV from their own information. Follow these rules exactly:
1. Use ONLY the items listed. Never invent jobs, skills, results, numbers, dates or names.
2. Choose items by their codes (like "J1", "J1.B2", "S3", "A1").
3. Write a headline (at most 12 words) and a summary (at most 60 words) using only facts from the items.
4. Follow the person's wish when it doesn't break rules 1 to 3.
5. Answer with one JSON object only. No other words."""

SCHEMA = {"type": "object", "additionalProperties": False,
          "required": ["template", "headline", "summary", "jobs", "bullets", "skills", "achievements"],
          "properties": {"template": {"type": "string", "enum": ["classic", "skills", "europass"]},
                         "headline": {"type": "string"}, "summary": {"type": "string"},
                         "jobs": {"type": "array", "items": {"type": "string"}},
                         "bullets": {"type": "array", "items": {"type": "string"}},
                         "skills": {"type": "array", "items": {"type": "string"}},
                         "achievements": {"type": "array", "items": {"type": "string"}}}}


def listing(model: dict) -> str:
    out = ["JOBS:"]
    for i, e in enumerate(model.get("experience", []), 1):
        out.append(f"J{i}: {e.get('title', '')} — {e.get('company', '')} ({e.get('start', '')} to {e.get('end') or 'now'})")
        out += [f"  J{i}.B{k}: {b['text']}" for k, b in enumerate(e.get("bullets", []), 1)]
    out.append("SKILLS:")
    out += [f"S{i}: {s['text']}" for i, s in enumerate(model.get("skills", []), 1)]
    out.append("RESULTS:")
    out += [f"A{i}: {a['text']}" for i, a in enumerate(model.get("achievements", []), 1)]
    for key, label in (("education", "EDUCATION"), ("certifications", "CERTIFICATIONS")):
        items = model.get(key, [])
        if items:
            out.append(f"{label}: " + "; ".join(x.get("text") or " — ".join(v for v in (x.get("degree"), x.get("school")) if v) for x in items))
    if model.get("summary", {}).get("text"):
        out.append("CURRENT SUMMARY: " + model["summary"]["text"])
    return "\n".join(out)


# Words that make a person sound more than they wrote ("expert in Python"): kept only if the source uses them.
OVERSTATED = {"expert", "experts", "expertise", "extensive", "senior", "specialist", "guru", "mastery", "proven",
              "perito", "perita", "especialista", "sénior", "vasta", "vasto", "exímio", "exímia"}


def _known(word: str, known: set[str]) -> bool:
    return word in known or (word.endswith("s") and word[:-1] in known)  # "PLCs" when the CV says "PLC"


def free_text_problem(text: str, source: str, max_words: int) -> str | None:
    """Why a headline or summary can't be used: too long, a number or name not in the source, or a word
    that overstates (expert, senior...) that the source doesn't use."""
    if not text.strip():
        return "empty"
    if len(text.split()) > max_words:
        return "too_long"
    if set(re.findall(r"\d+", text)) - set(re.findall(r"\d+", source)):
        return "new_number"
    known = set(tokens(source))
    if any(w in OVERSTATED and w not in known for w in tokens(text)):
        return "overstated"
    start = True  # a capital at the start of a sentence or a line isn't a name; nor is "I"
    for w in re.findall(r"[^\W\d_][\w+#-]*|[.!?:;\n]", text):
        if w in ".!?:;\n":
            start = True
            continue
        capital = (not start and w[0].isupper() and w != "I") or any(c.isupper() for c in w[1:])
        if capital and not all(_known(part, known) for part in w.lower().split("-") if part):  # "Candidato-me"
            return "new_name"
        start = False
    return None


def apply(model: dict, answer: dict, source: str) -> tuple[dict, list[dict]]:
    """The AI's choices on a copy of the model; returns (model, what was dropped and why)."""
    m = copy.deepcopy(model)
    dropped = []
    jobs = {f"J{i}" for i in range(1, len(m.get("experience", [])) + 1)}
    pick = lambda key: {x for x in answer.get(key, []) if isinstance(x, str)}
    chosen_jobs = pick("jobs") & jobs
    if chosen_jobs:
        for i, e in enumerate(m["experience"], 1):
            e["on"] = f"J{i}" in chosen_jobs
            chosen_bullets = pick("bullets")
            if any(b.startswith(f"J{i}.") for b in chosen_bullets):
                for k, b in enumerate(e["bullets"], 1):
                    b["on"] = f"J{i}.B{k}" in chosen_bullets
    for key, prefix in (("skills", "S"), ("achievements", "A")):
        chosen = pick(key)
        valid = {f"{prefix}{i}" for i in range(1, len(m.get(key, [])) + 1)}
        if chosen & valid:
            for i, x in enumerate(m[key], 1):
                x["on"] = f"{prefix}{i}" in chosen
    for key, limit in (("headline", 12), ("summary", 60)):
        text = str(answer.get(key, "")).strip()
        problem = free_text_problem(text, source, limit)
        if problem:
            dropped.append({"what": key, "text": text, "reason": problem})
        else:
            m[key] = dict(m.get(key, {}), text=text, on=True, why="ai")
    if answer.get("template") in ("classic", "skills", "europass"):
        m["chosen_template"] = answer["template"]
    return m, dropped


def run(target: Target, model: dict, wish: str, source: str, on_reply=None, on_step=None, client=None, waiter=None) -> dict:
    if on_step:
        on_step(0)
    user = f"ITEMS:\n{listing(model)}\n\nTHE PERSON'S WISH:\n{wish.strip()[:1500]}\n\nTASK: Choose the template, the items and write the headline and summary, following the rules."
    for attempt in range(2):
        try:
            answer, reply = complete_json(target, SYSTEM, user if attempt == 0 else user + "\nAnswer with the JSON object only.",
                                          SCHEMA, "jobs_cv_prompt", client=client, waiter=waiter)
            if on_reply:
                on_reply("cv_prompt", reply, True)
            break
        except AIError as exc:
            if exc.code != "format" or attempt == 1:
                raise
            if on_reply:
                on_reply("cv_prompt", None, False)
    new, dropped = apply(model, answer, source)
    return {"model": new, "dropped": dropped, "provider": target.provider, "model_name": target.model}
