#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Sets the app's version everywhere it's written, or checks it (CI, before a release).

    python tools/set_version.py 0.2.0          # sets it in all the files below
    python tools/set_version.py --check 0.2.0  # fails if any file says something else

Then, for a release: commit and push it (git commit -s -am "Version 0.2.0" && git push), and
either Actions -> CI -> "Run workflow" with 0.2.0, or push a tag v0.2.0. CI builds and tests
the installers and publishes them on the Releases page.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# (file, pattern whose group 2 is the version); the first match in each file is the app's.
PLACES = [
    ("core/jobs_core/__init__.py", r'(__version__ = ")([^"]+)(")'),
    ("core/pyproject.toml", r'(?m)(^version = ")([^"]+)(")'),
    ("desktop/package.json", r'("version": ")([^"]+)(")'),
    ("desktop/src-tauri/tauri.conf.json", r'("version": ")([^"]+)(")'),
    ("desktop/src-tauri/Cargo.toml", r'(?m)(^version = ")([^"]+)(")'),
    ("desktop/src-tauri/Cargo.lock", r'(name = "jobs-desktop"\nversion = ")([^"]+)(")'),
]


def current() -> dict[str, str]:
    out = {}
    for name, rx in PLACES:
        m = re.search(rx, (ROOT / name).read_text(encoding="utf-8"))
        out[name] = m.group(2) if m else "?"
    lock = json.loads((ROOT / "desktop/package-lock.json").read_text(encoding="utf-8"))
    out["desktop/package-lock.json"] = lock.get("version", "?")
    return out


def main(argv: list[str]) -> int:
    check = "--check" in argv
    args = [a for a in argv if a != "--check"]
    if len(args) != 1 or not re.fullmatch(r"\d+\.\d+\.\d+", args[0]):
        print(__doc__)
        return 2
    version = args[0]
    if check:
        wrong = {k: v for k, v in current().items() if v != version}
        for k, v in wrong.items():
            print(f"{k} says {v}, the tag says {version}")
        return 1 if wrong else 0
    for name, rx in PLACES:
        path = ROOT / name
        path.write_text(re.sub(rx, lambda m: m.group(1) + version + m.group(3), path.read_text(encoding="utf-8"), count=1),
                        encoding="utf-8")
    path = ROOT / "desktop/package-lock.json"
    text = path.read_text(encoding="utf-8")
    # The lock's own version, and the root package's ("packages" -> ""): the first two.
    path.write_text(re.sub(r'("version": ")([^"]+)(")', lambda m: m.group(1) + version + m.group(3), text, count=2),
                    encoding="utf-8")
    print(f"Version {version} set in {len(PLACES) + 1} files.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
