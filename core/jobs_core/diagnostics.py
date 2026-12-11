# SPDX-License-Identifier: AGPL-3.0-or-later
"""The diagnostics file: what helps find and fix problems in a test build, nothing personal.

One .zip in the Downloads folder (like the data export), for testers to send back:
* info.json: app version and build; the system (OS, processor, memory, graphics chips found);
  window mode and language; the AI setup (service, model, processor or graphics card, which
  chip ran it); measured speeds, self-test scores, this month's AI usage counts; and the
  recent AI tasks (kind, result, error, time taken; never what was read or written); how the last
  "Continue with ChatGPT" sign-ins ended (time taken, whether the browser came back; no codes or emails);
* engine.log: the local AI engine's own messages (llama.cpp: start-up, chips, timings);
* README.txt: what is inside and what isn't.

Built from an explicit list of fields, never by copying the settings: no profile, CV, job ads,
companies, mail, API keys or passwords can end up in it.
"""

from __future__ import annotations

import json
import os
import platform
import sys
import zipfile
from datetime import datetime
from pathlib import Path

from . import __version__, build_info, prefs
from .ai import catalog, chatgpt, engine, service, usage
from .export import downloads_folder

ENGINE_LOG_MAX = 300_000  # bytes: the end of the log is what matters

README = """J.O.B.S. diagnostics file
========================

Made by the app to help improve it. Send it to the person who gave you the test build.

What's inside:
- info.json: app version and build, your system (operating system, processor, memory,
  graphics chips), window and language, how the AI is set up (service, model, processor or
  graphics card), its speed, self-test scores, how many AI requests were made this month,
  and the recent AI tasks (what kind, if they worked, errors, time taken), and how the last
  "Continue with ChatGPT" sign-ins ended (no codes, passwords or emails).
- engine.log: messages from the AI engine on this computer (only if you use it).

What's NOT inside: your profile, CV, job ads, companies, applications, mail, API keys,
passwords or anything you typed. You can open the files and check before sending.
"""


def _os_name() -> str:
    try:
        for line in Path("/etc/os-release").read_text(encoding="utf-8").splitlines():
            if line.startswith("PRETTY_NAME="):
                return line.split("=", 1)[1].strip('"')
    except OSError:
        pass
    return platform.platform()


def _cpu_name() -> str:
    try:
        for line in Path("/proc/cpuinfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or platform.machine()


def _ai(db) -> dict:
    cfg = service.get_config(db)
    p = cfg["provider"]
    return {
        "provider": p,
        "model": cfg["local"]["model"] if p == "local" else cfg["models"].get(p),
        "local": {"model": cfg["local"].get("model"), "accel": cfg["local"].get("accel")},
        "online": service.is_online(cfg),
        "keys_saved_for": sorted(k for k, v in service.public_config(db)["keys"].items() if v),  # names only
        "ran_on_now": engine.ENGINE.ran_on,
        "card_check": cfg.get("card_check"),
        "speed": cfg.get("speed"),
        "selftest": cfg.get("selftest"),
        "consent": cfg.get("consent"),
        "installed": engine.installed(),
        "usage_this_month": {k: v for k, v in usage.month(db).items() if k != "by_model"}
        | {"by_model": [{k: r[k] for k in ("provider", "model", "requests", "cost") if k in r}
                        for r in usage.month(db)["by_model"]]},
    }


def _recent_tasks() -> list[dict]:
    keep = ("kind", "state", "code", "error", "total", "done", "plan", "phase", "waited")
    out = []
    for job in list(service.JOBS.jobs.values())[-30:]:
        row = {k: job.get(k) for k in keep if k in job}
        row["elapsed"] = service.timing(job)["elapsed"] if job.get("state") == "running" else None
        out.append(row)
    return out


def collect(db, folder: Path) -> dict:
    """Everything for info.json. db may be None (locked): then only what needs no data."""
    ram = catalog.total_ram_bytes()
    info = {
        "made": datetime.now().isoformat(timespec="seconds"),
        "app": {"version": __version__, "build": build_info.info()},
        "system": {"os": _os_name(), "platform": platform.platform(), "python": sys.version.split()[0],
                   "processor": _cpu_name(), "threads": os.cpu_count(),
                   "memory_gb": round(ram / 1024 ** 3, 1) if ram else None,
                   "desktop": os.environ.get("XDG_CURRENT_DESKTOP"), "session": os.environ.get("XDG_SESSION_TYPE")},
        "window": prefs.read(folder),
    }
    if db is not None:
        info["ai"] = _ai(db)
    info["recent_ai_tasks"] = _recent_tasks()
    info["chatgpt_sign_ins"] = list(chatgpt.SIGN_IN.history)  # how each ended; no codes or emails
    return info


def save(db, folder: Path) -> Path:
    stamp = datetime.now().strftime("%Y-%m-%d-%H%M")
    target = downloads_folder(folder / "exports") / f"jobs-diagnostics-{stamp}.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("README.txt", README)
        z.writestr("info.json", json.dumps(collect(db, folder), indent=2, ensure_ascii=False, default=str))
        log = engine.ai_dir() / "engine.log"
        if log.is_file():
            data = log.read_bytes()
            z.writestr("engine.log", data[-ENGINE_LOG_MAX:])
    return target
