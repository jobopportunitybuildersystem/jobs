# SPDX-License-Identifier: AGPL-3.0-or-later
"""Email the code rules couldn't place: the AI says what kind of reply it is and copies the sentence that
says so. Code keeps the answer only if that sentence is really in the email; otherwise it stays "unclear".
Only run when the user asks, for one email at a time (the email's text goes to the AI)."""

from __future__ import annotations

from .. import fit
from .providers import AIError, Target, complete_json

KINDS = ["interview", "rejection", "offer", "info", "received", "other"]
SYSTEM = """You read one email a job seeker received and say what it is. Follow these rules exactly:
1. "kind": "interview" (they want to talk or meet), "rejection" (they won't go on with the person), "offer" (a job offer), "info" (they ask for documents, a test or more information), "received" (only confirms the application arrived), or "other" (anything else, like newsletters or job alerts).
2. "quote": copy the exact words of the email that show it (one sentence, at most 30 words). For "other", copy any short part.
3. Use only the email. Never guess.
4. Answer with one JSON object only. No other words."""
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["kind", "quote"],
          "properties": {"kind": {"type": "string", "enum": KINDS}, "quote": {"type": "string"}}}


def text_for(e: dict) -> str:
    return f"FROM: {e['from_name']} <{e['from_addr']}>\nSUBJECT: {e['subject']}\n\n{e['body'][:2500]}"


def run(target: Target, e: dict, on_reply=None, on_step=None, client=None, waiter=None) -> dict:
    if on_step:
        on_step(0)
    user = text_for(e) + "\n\nTASK: Say what kind of email this is and copy the words that show it, following the rules."
    for attempt in range(2):
        try:
            out, reply = complete_json(target, SYSTEM, user if attempt == 0 else user + "\nAnswer with the JSON object only.",
                                       SCHEMA, "jobs_mail_check", client=client, waiter=waiter)
            if on_reply:
                on_reply("mail_check", reply, True)
            break
        except AIError as exc:
            if exc.code != "format" or attempt == 1:
                raise
            if on_reply:
                on_reply("mail_check", None, False)
    quote = str(out.get("quote", "")).strip()
    found = len(quote) >= 8 and " ".join(fit.plain(quote).split()) in " ".join(fit.plain(e["subject"] + " " + e["body"]).split())
    kind = out.get("kind") if found and out.get("kind") in KINDS else "unclear"
    return {"kind": kind, "quote": quote if found else "", "checked": found}
