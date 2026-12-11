# SPDX-License-Identifier: AGPL-3.0-or-later
"""Company research, the AI's step: short facts about the company, each taken from one of the pages code
gathered (people.gather) and with the exact words that say it. Code keeps a fact only if those words are
really in that page and the fact adds no number or name the page doesn't have. Nothing personal is sent:
only the company's name and the pages' text."""

from __future__ import annotations

from .. import fit
from .cv_prompt import free_text_problem
from .providers import AIError, Target, complete_json

TOPICS = ["what_they_do", "size", "places", "news", "culture", "other"]
MAX_FACTS = 10
LANG = {"en": "English", "pt-PT": "European Portuguese"}
SYSTEM = """You help a job seeker learn about a company before applying or an interview. You get pages about the company, each with a code like S1. Follow these rules exactly:
1. Write at most 10 facts. Each fact: "text" (one short sentence, at most 25 words, in {lang}), "topic" (what_they_do, size, places, news, culture or other), "source" (the page's code) and "quote" (the exact words of that page that say it, at most 30 words, copied letter by letter).
2. Use only what the pages say. Never add anything you know or guess. No opinions.
3. Skip anything that isn't about this company (for example other companies with a similar name, ads, menus).
4. If the pages say nothing useful, answer with an empty list.
5. Answer with one JSON object only. No other words."""
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["facts"],
          "properties": {"facts": {"type": "array", "maxItems": MAX_FACTS, "items": {
              "type": "object", "additionalProperties": False, "required": ["text", "topic", "source", "quote"],
              "properties": {"text": {"type": "string"}, "topic": {"type": "string", "enum": TOPICS},
                             "source": {"type": "string"}, "quote": {"type": "string"}}}}}}
PER_SOURCE = 2500
TOTAL = 12000


def sources_text(data: dict) -> str:
    out, left = [f"COMPANY: {data['company']}"], TOTAL
    for s in data["sources"]:
        text = s["text"][:min(PER_SOURCE, left)]
        if not text:
            break
        left -= len(text)
        out.append(f"\n[{s['id']}] {s['title']} ({s['url']})\n{text}")
    return "\n".join(out)


def _flat(s: str) -> str:
    return " ".join(fit.plain(s).split())


def check(facts: list, data: dict) -> tuple[list[dict], list[dict]]:
    by_id = {s["id"]: s for s in data["sources"]}
    kept, dropped = [], []
    for f in facts[:MAX_FACTS]:
        text, quote, src = str(f.get("text", "")).strip(), str(f.get("quote", "")).strip(), by_id.get(f.get("source"))
        if not src:
            reason = "no_source"
        elif len(quote) < 8 or _flat(quote) not in _flat(src["text"]):
            reason = "quote_not_found"
        else:
            reason = free_text_problem(text, f"{quote} {src['text']} {data['company']}", 30)
        item = {"text": text, "topic": f.get("topic") if f.get("topic") in TOPICS else "other",
                "source": f.get("source", ""), "url": src["url"] if src else "", "quote": quote}
        (dropped.append(dict(item, reason=reason)) if reason else kept.append(item))
    return kept, dropped


def run(target: Target, data: dict, lang: str, on_reply=None, client=None, waiter=None) -> dict:
    if not data.get("sources"):
        raise AIError("There's nothing to summarise yet: gather the pages first.", "too_short")
    system = SYSTEM.replace("{lang}", LANG.get(lang, "English"))
    user = sources_text(data) + "\n\nTASK: Write the facts about this company, following the rules."
    for attempt in range(2):
        try:
            out, reply = complete_json(target, system, user if attempt == 0 else user + "\nAnswer with the JSON object only.",
                                       SCHEMA, "jobs_research", client=client, waiter=waiter)
            if on_reply:
                on_reply("research", reply, True)
            break
        except AIError as exc:
            if exc.code != "format" or attempt == 1:
                raise
            if on_reply:
                on_reply("research", None, False)
    kept, dropped = check(out.get("facts") or [], data)
    return {"facts": kept, "dropped": dropped}
