# SPDX-License-Identifier: AGPL-3.0-or-later
"""Every text the UI asks for exists in English and in Portuguese (Portugal)."""

import json
import re
from pathlib import Path

UI = Path(__file__).resolve().parent.parent / "jobs_core" / "ui"
EN = json.loads((UI / "i18n" / "en.json").read_text(encoding="utf-8"))
PT = json.loads((UI / "i18n" / "pt-PT.json").read_text(encoding="utf-8"))
JS = "\n".join(p.read_text(encoding="utf-8") for p in (UI / "js").glob("*.js"))

# Keys built at run time from these parts (see the JS files).
DYNAMIC = {
    "stage": ["lead", "saved", "applied", "replied", "interview", "offer", "closed"],
    "reason": ["rejected", "withdrew", "no_reply", "accepted", "skipped"],
    "work": ["remote", "hybrid", "onsite"],
    "chart": ["applied", "replied", "interview", "offer", "rejected", "weeks", "months", "week_of", "month", "best_weeks",
              "best_months", "this_week", "this_month", "as_chart"],
    "jobs.move": ["saved", "applied", "replied", "interview", "offer"],
    "login.mode": ["password", "password_totp", "password_key", "key_only"],
    "settings.animation": ["every", "daily", "once", "off"],
    "settings.window": ["fullscreen", "maximized", "window"],
    "dash.tile": ["your_move", "waiting", "in_conversation", "replies_this_month"],
    "import.field": ["company", "role", "url", "stage", "applied", "location", "salary", "source", "contact", "notes"],
    "nav": ["home", "add", "pipeline", "profile", "settings"],
    "preset.line": ["ai", "mailbox", "replies", "sending", "calendar", "page_reading", "remote", "notifications", "capture"],
    # AI setup and job-ad notes (ai.js)
    "ai.name": ["local", "none", "custom"],
    "ai.short": ["local", "chatgpt", "openrouter", "none", "openai", "anthropic", "gemini", "mistral", "groq", "ollama",
                 "lmstudio", "custom"],
    "ai.p": [f"{p}.{x}" for p in ["local", "chatgpt", "openrouter", "none", "key", "ollama", "lmstudio", "custom"]
             for x in ["pros", "cons"]] + ["gemini.note", "groq.note", "mistral.note"],
    "ai.err": ["consent", "key", "account", "file_big", "file_pdf", "file_scan", "file_docx", "file_type", "no_ai", "no_model", "busy", "engine", "network", "timeout", "format",
               "too_short", "credit", "rate", "error", "rate_daily", "rate_long"],
    "ai.train": ["mistral", "gemini", "openrouter_free", "custom"],
    "ai.local.tier": ["light", "standard", "strong"],
    "ai.local.accel": ["cpu", "vulkan", "cpu.hint", "vulkan.hint"],
    "ai.key.where": ["openrouter", "openai", "anthropic", "gemini", "mistral", "groq", "custom"],
    "ai": ["ollama.how", "lmstudio.how", "read.step", "test.step", "chatgpt.waiting", "chatgpt.open_yourself"],
    "add": ["saved_lead", "saved_saved", "saved_applied", "check_ad", "read_ad_ai"],
    "ai.test.level": ["good", "usable", "unreliable", "good.text", "usable.text", "unreliable.text"],
    "ai.test.case": ["en_hybrid", "pt_onsite_shifts", "en_scam", "en_junior_years"],
    "ai.check": ["found", "not_invented", "language", "must", "nice", "list", "flag", "honest"],
    "ai.step": ["facts", "requirements", "details"],
    "ai.flag": ["pay_to_apply", "messaging_only", "bank_details", "crypto", "junior_but_years", "many_duties"],
    "ai.fact": ["title", "company", "location", "work_mode", "contract", "hours", "salary", "experience_years",
                "start_date", "deadline", "how_to_apply"],
    "ai.req": ["must", "nice", "unmarked"],
    "ai.list": ["duties", "benefits", "tools", "company_info", "interview_process"],
    "ai.ask": ["salary", "work_mode", "location", "contract", "hours", "start_date", "interview_process", "which_required"],
    "ai.removed": ["quote_not_found", "no_words_for_it", "value_not_in_quote", "number_not_in_quote", "bad_value"],
    "ai.usage": ["service", "model", "requests", "cost_col"],
}


def used_keys():
    keys = set(re.findall(r'\bt\("([a-z0-9_.]+)"', JS))
    keys |= {f"{group}.{k}" for group, items in DYNAMIC.items() for k in items}
    keys |= {f"wizard.{s}.name" for s in ["language", "login", "preset", "ai", "email", "search", "notify", "profile", "sources"]}
    keys |= {f"wizard.{s}.text" for s in ["ai", "email", "search", "notify", "sources"]}
    keys |= {f"dash.good_{p}{n}" for p in ["morning", "afternoon", "evening"] for n in ["", "_name"]}
    keys |= {f"preset.{p}{x}" for p in ["max_privacy", "balanced", "hands_off"] for x in ["", ".text"]}
    keys |= set(re.findall(r'"((?:goals|jobs|pipeline|common)\.[a-z_]+)"', JS))  # keys listed in arrays
    return keys


def test_every_used_text_exists_in_both_languages():
    missing = sorted(k for k in used_keys() if k not in EN or k not in PT)
    assert missing == []


def test_both_languages_have_the_same_texts_and_placeholders():
    pt = {k: v for k, v in PT.items() if not k.startswith("core:")}
    assert set(pt) == set(EN)
    for k, v in EN.items():
        assert set(re.findall(r"\{\w+\}", v)) == set(re.findall(r"\{\w+\}", pt[k])), k


# -- messages from the core -------------------------------------------------------------------------

# Checks of what the screens themselves send: they only show if the app has a programming error,
# so they stay in English on purpose. Everything else the core can say has a "core:" translation.
INTERNAL_MESSAGES = {
    "Confirm first.",
    "No authenticator code is needed now.",
    "Only test builds make a diagnostics file.",
    "Pick a job or none.",
    "Run setup first.",
    "Setup is already done.",
    "Start setup first.",
    "The app is unlocked: lock it first.",
    "There is nothing to start over from.",
    "This goal counts by itself.",
    "This vault has no {} slot.",
    "Unknown kind.",
    "Unknown login mode.",
    "Unknown model.",
    "Unknown {}.",
    "Unsupported vault version: {}",
    "bad_id_token: {}",
    "consent: not allowed.",
    "count: use 1 to 104.",
    "counts: use manual or applications.",
    "day: YYYY-MM-DD.",
    "key: missing.",
    "length: 6 or 8 questions.",
    "local: unknown model or engine.",
    "model: not a valid name.",
    "period: use weeks or months.",
    "stage: unknown stage.",
    "story: at most {} stories.",
    "story: expected an object.",
    "unknown dealbreaker",
    "unknown keys",
    "work_type: use remote, hybrid or onsite.",
    "years_over: 1 to 10",
    "{}: a list of short texts",
    "{}: each entry must be a small record.",
    "{}: expected a list of short texts.",
    "{}: expected a list.",
    "{}: expected a small object.",
    "{}: expected days of the week.",
    "{}: expected desktop and digest on or off.",
    "{}: not allowed values.",
    "{}: not an allowed value.",
    "{}: out of range.",
    "{}: unknown setting.",
    "{}: {}.",
}


def core_messages() -> dict[str, str]:
    """Every literal message the core raises in an error (f-string details as "{}"; a message followed
    by a technical detail as its fixed start). Returns message -> where it is."""
    import ast
    out = {}
    for f in sorted((UI.parent).rglob("*.py")):
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            if not name or not (name.endswith("Error") or name == "HTTPException"):
                continue
            for a in node.args:
                if isinstance(a, ast.Constant) and isinstance(a.value, str) and " " in a.value:
                    msg = a.value
                elif isinstance(a, ast.JoinedStr):
                    msg = "".join(v.value if isinstance(v, ast.Constant) else "{}" for v in a.values)
                elif isinstance(a, ast.BinOp) and isinstance(a.left, ast.Constant) and isinstance(a.left.value, str):
                    msg = a.left.value.rstrip()
                else:
                    continue
                out.setdefault(msg, f"{f.name}:{node.lineno}")
    return out


def test_every_core_message_has_a_portuguese_text():
    """A Portuguese user must never get an English error (a Windows tester got two in a few minutes)."""
    missing = sorted(f"{where}: {m}" for m, where in core_messages().items()
                     if "core:" + m not in PT and m not in INTERNAL_MESSAGES)
    assert missing == []
    for key, text in PT.items():
        if key.startswith("core:"):
            assert key.count("{}") == text.count("{}"), key
