# SPDX-License-Identifier: AGPL-3.0-or-later
"""Build the core into one executable and put it where Tauri expects its "sidecar".

Tauri looks for  desktop/src-tauri/binaries/jobs-core-<target triple>[.exe],
e.g. jobs-core-x86_64-unknown-linux-gnu or jobs-core-x86_64-pc-windows-msvc.exe.
The target triple comes from `rustc -vV` (the "host:" line), as Tauri's docs describe.

Run from the repo root:  python core/packaging/build_sidecar.py
Needs: the core's dev extras installed (pip install ./core[dev]) and Rust.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CORE = ROOT / "core"
BINARIES = ROOT / "desktop" / "src-tauri" / "binaries"


def target_triple() -> str:
    out = subprocess.run(["rustc", "-vV"], capture_output=True, text=True, check=True).stdout
    for line in out.splitlines():
        if line.startswith("host:"):
            return line.split(":", 1)[1].strip()
    raise SystemExit("Could not read the target triple from `rustc -vV`.")


def main() -> None:
    work = ROOT / "build" / "pyinstaller"
    exe = ".exe" if sys.platform == "win32" else ""
    # The speech engine (whisper.cpp), built by CI into packaging/whisper/; packed as whisper/ inside the core.
    whisper = CORE / "packaging" / "whisper" / f"whisper-cli{exe}"
    extra = ["--add-binary", f"{whisper}{os.pathsep}whisper"] if whisper.exists() else []
    print("Speech engine:", whisper if whisper.exists() else "not built (spoken answers will be off)")
    subprocess.run(
        [
            sys.executable, "-m", "PyInstaller",
            "--noconfirm", "--clean", "--onefile",
            "--name", "jobs-core",
            "--paths", str(CORE),                     # find jobs_core from source
            "--collect-submodules", "jobs_core",
            "--collect-data", "jobs_core",            # the web UI files
            "--collect-submodules", "fido2",          # includes the Windows WebAuthn client
            "--collect-data", "fido2",                # public_suffix_list.dat, read at import
            "--collect-data", "spellchecker",         # the word lists for the CV spelling check
            "--collect-data", "docx",                 # python-docx's blank Word template
            "--collect-data", "reportlab",            # ReportLab's own fonts and settings
            "--collect-submodules", "reportlab.pdfbase",  # font data modules ReportLab loads by name
            "--collect-submodules", "uvicorn",        # uvicorn picks its parts at runtime
            "--distpath", str(work / "dist"),
            "--workpath", str(work / "build"),
            "--specpath", str(work),
            *extra,
            str(CORE / "packaging" / "run_core.py"),
        ],
        check=True,
    )
    BINARIES.mkdir(parents=True, exist_ok=True)
    dest = BINARIES / f"jobs-core-{target_triple()}{exe}"
    shutil.copy2(work / "dist" / f"jobs-core{exe}", dest)
    print(f"Sidecar ready: {dest}")


if __name__ == "__main__":
    main()
