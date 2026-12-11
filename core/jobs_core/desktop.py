# SPDX-License-Identifier: AGPL-3.0-or-later
"""Putting J.O.B.S. in the Linux app menu, with its icon.

An .rpm or .deb installed on the system already does this. Two cases don't:
  * the AppImage (one file, no installer), and
  * an .rpm installed inside a toolbx container (Fedora Silverblue/Kinoite etc.):
    the container's menu entries are invisible to the desktop.
For those, the app can write a menu entry and an icon into the user's own folders
(~/.local/share/applications and ~/.local/share/icons). Nothing needs admin rights,
and "Remove" deletes exactly those two files.
"""

from __future__ import annotations

import os
import re
import sys
from importlib.resources import files
from pathlib import Path

APP_ID = "jobopportunitybuildersystem-jobs"


def _data_home() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")


def _paths() -> tuple[Path, Path]:
    base = _data_home()
    return base / "applications" / f"{APP_ID}.desktop", base / "icons" / "hicolor" / "256x256" / "apps" / f"{APP_ID}.png"


def _quote(arg: str) -> str:
    # Desktop Entry spec: quote with "..." and escape " ` $ \ inside.
    return '"' + re.sub(r'(["`$\\])', r"\\\1", arg) + '"'


def launcher(run_dir: Path = Path("/run")) -> str | None:
    """The command that starts the app from the desktop, or None when no menu entry is
    needed (Windows, or a normal package install)."""
    if not sys.platform.startswith("linux"):
        return None
    appimage = os.environ.get("APPIMAGE")
    if appimage and Path(appimage).is_file():
        return _quote(appimage)
    if (run_dir / ".toolboxenv").exists():
        try:
            m = re.search(r'^name="([^"]+)"', (run_dir / ".containerenv").read_text(encoding="utf-8"), re.MULTILINE)
        except OSError:
            m = None
        if m:
            return f"toolbox run -c {_quote(m.group(1))} jobs-desktop"
    return None


def status() -> dict:
    entry, _ = _paths()
    return {"available": launcher() is not None, "installed": entry.exists()}


def install() -> dict:
    command = launcher()
    if command is None:
        raise ValueError("This copy of J.O.B.S. is already in the app menu, or doesn't need it.")
    entry, icon = _paths()
    entry.parent.mkdir(parents=True, exist_ok=True)
    icon.parent.mkdir(parents=True, exist_ok=True)
    icon.write_bytes((files("jobs_core") / "ui" / "img" / "icon-256.png").read_bytes())
    entry.write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=J.O.B.S.\n"
        "GenericName=Job search assistant\n"
        "Comment=Job Opportunity Builder System\n"
        f"Exec={command}\n"
        f"Icon={icon}\n"
        "Terminal=false\n"
        "Categories=Office;\n", encoding="utf-8")
    return status()


def remove() -> dict:
    for path in _paths():
        path.unlink(missing_ok=True)
    return status()
