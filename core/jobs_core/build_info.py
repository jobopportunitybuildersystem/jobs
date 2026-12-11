# SPDX-License-Identifier: AGPL-3.0-or-later
"""Facts written into the app when an installer is built.

CI writes build_info.json next to this file before packaging, e.g.
    {"built": "2026-12-08T10:00:00+00:00", "test_build": true}
"test_build" is true for installers that aren't a release (pull requests, "Run workflow" without
a version). Settings -> About and the diagnostics file say so. No build has a time limit: test
builds used to stop after 30 days, and that was removed (Dec 2026). A developer checkout has no file.
"""

from __future__ import annotations

import json
from importlib.resources import files


def load() -> dict:
    try:
        return json.loads((files("jobs_core") / "build_info.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def info() -> dict:
    data = load()
    built = str(data.get("built") or "")[:10] or None  # the day it was built, yyyy-mm-dd
    return {"test_build": bool(data.get("test_build")), "built": built}
