# SPDX-License-Identifier: AGPL-3.0-or-later
"""Settings needed before login: interface language and window mode.

They aren't secret, so they live in prefs.json in the data folder, outside the
encrypted database: the desktop shell needs the window mode before anyone logs in.
"""

from __future__ import annotations

import json
from pathlib import Path

LANGUAGES = ["en", "pt-PT"]
WINDOW_MODES = ["fullscreen", "maximized", "window"]  # full screen is the default
DEFAULT_WINDOW = "fullscreen"
LETTERING = ["pixel", "legible"]  # "legible": Atkinson Hyperlegible Next, for people who can't read the pixel font
TEXT_SIZES = ["normal", "large", "larger"]  # the whole page bigger, like the browser's zoom


def read(folder: Path) -> dict:
    try:
        data = json.loads((folder / "prefs.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    lang, window, letters, size = data.get("language"), data.get("window"), data.get("lettering"), data.get("text_size")
    return {"language": lang if lang in LANGUAGES else None,
            "window": window if window in WINDOW_MODES else DEFAULT_WINDOW,
            "lettering": letters if letters in LETTERING else "pixel",
            "text_size": size if size in TEXT_SIZES else "normal"}


def write(folder: Path, changes: dict) -> dict:
    """Saves the given keys (language, window, lettering, text_size). ValueError on a bad value."""
    current = read(folder)
    for key, allowed in (("language", LANGUAGES), ("window", WINDOW_MODES), ("lettering", LETTERING), ("text_size", TEXT_SIZES)):
        if key in changes:
            if changes[key] not in allowed:
                raise ValueError(f"Unknown {key}.")
            current[key] = changes[key]
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "prefs.json").write_text(json.dumps(current), encoding="utf-8")
    return current


def announce_window(mode: str) -> None:
    """Tells the desktop shell (which reads the core's output) to switch the window."""
    print(json.dumps({"event": "window", "mode": mode}), flush=True)
