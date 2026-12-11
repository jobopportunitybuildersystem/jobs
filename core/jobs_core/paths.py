# SPDX-License-Identifier: AGPL-3.0-or-later
"""Where J.O.B.S. stores its files on each operating system.

Everything lives in one folder per user. Set JOBS_DATA_DIR to use another folder
(the tests do this so they never touch real data).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_DIR_NAME = "jobopportunitybuildersystem-jobs"


def data_dir() -> Path:
    """Return (and create) the folder holding the vault file and the database."""
    override = os.environ.get("JOBS_DATA_DIR")
    if override:
        path = Path(override)
    elif sys.platform == "win32":
        # %APPDATA% is the roaming profile folder, e.g. C:\Users\Ana\AppData\Roaming
        path = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / APP_DIR_NAME
    elif sys.platform == "darwin":
        path = Path.home() / "Library" / "Application Support" / APP_DIR_NAME
    else:
        # Linux and other Unix: follow the XDG base directory spec
        base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
        path = Path(base) / APP_DIR_NAME
    path.mkdir(parents=True, exist_ok=True)
    if sys.platform != "win32":
        # Only the owner may read the folder. (On Windows the profile folder is already per-user.)
        os.chmod(path, 0o700)
    return path
