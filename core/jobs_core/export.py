# SPDX-License-Identifier: AGPL-3.0-or-later
"""Taking all data out: one .zip the user owns.

Inside: jobs-export.json (everything, for re-import or other tools), applications.csv
(opens in Excel/LibreOffice) and LEIA-ME/README.txt. The file is NOT encrypted: the UI
says so before saving. It goes to the user's Downloads folder (the real one, also when
the system language renames it, e.g. "Transferências").
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
import sys
import zipfile
from datetime import datetime
from pathlib import Path

from . import __version__, store

README = """J.O.B.S. (Job Opportunity Builder System) - data export / exportação de dados

jobs-export.json  Everything: profile, applications with their history, goals, dates, settings,
                  CV, letters, contacts, emails read. The app can put it all back (Settings).
                  Tudo: perfil, candidaturas com o histórico, objetivos, datas, definições,
                  CV, cartas, contactos, emails lidos. A aplicação pode repor tudo (Definições).
applications.csv  Your applications as a table (Excel, LibreOffice, Google Sheets).
                  As candidaturas numa tabela.

This file is NOT encrypted. Keep it somewhere safe, or delete it when you no longer need it.
Este ficheiro NÃO está encriptado. Guarde-o num local seguro ou apague-o quando já não precisar dele.
"""


def new_file(folder: Path, name: str) -> Path:
    """A path in folder that doesn't exist yet: name, else name-2, name-3… Making a CV or letter
    again replaced the file of the same name, edits made to it in Word included."""
    path = folder / name
    stem, dot, ext = name.rpartition(".")
    n = 2
    while path.exists():
        path = folder / f"{stem}-{n}{dot}{ext}"
        n += 1
    return path


def downloads_folder(fallback: Path) -> Path:
    home = Path.home()
    if sys.platform.startswith("linux"):
        # XDG user dirs: e.g. XDG_DOWNLOAD_DIR="$HOME/Transferências"
        try:
            conf = (Path(os.environ.get("XDG_CONFIG_HOME", home / ".config")) / "user-dirs.dirs").read_text(encoding="utf-8")
            m = re.search(r'^XDG_DOWNLOAD_DIR="(.+)"', conf, re.MULTILINE)
            if m:
                path = Path(m.group(1).replace("$HOME", str(home)))
                if path.is_dir():
                    return path
        except OSError:
            pass
    path = home / "Downloads"
    if path.is_dir():
        return path
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback


def collect(db) -> dict:
    from .restore import KEYS
    apps = [store.get_application(db, a["id"]) for a in db.rows("SELECT id FROM applications ORDER BY id")]
    return {
        # Format 2 adds "tables" and "store": what's needed to put everything back (Settings ->
        # Restore). Secrets (keys, passwords, the login) are never in it: see restore.KEYS.
        "app": "J.O.B.S.", "app_version": __version__, "export_format": 2,
        "exported_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "profile": store.get_profile(db), "settings": store.get_settings(db), "applications": apps,
        "goals": db.rows("SELECT * FROM goals ORDER BY sort, id"),
        "goal_log": db.rows("SELECT * FROM goal_log ORDER BY day, id"),
        "dates": store.list_dates(db),
        "tables": {t: db.rows(f"SELECT * FROM {t} ORDER BY id") for t in ("ad_reads", "contacts", "emails", "ai_usage")},
        "store": {r["key"]: r["value"] for r in db.rows("SELECT key, value FROM settings ORDER BY key") if KEYS.match(r["key"])},
    }


def _cell(value):
    """Text from job ads and pages goes into this table: a cell starting with = + - @ would run as
    a formula when the file is opened in Excel or LibreOffice (=HYPERLINK can send data away).
    Such cells start with an apostrophe, which spreadsheets show as plain text."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


def applications_csv(apps: list[dict], lang: str = "en") -> str:
    """The table for spreadsheets. Portuguese Excel separates columns with ";" (with "," each row
    landed in one cell), and the date applied is dd/mm/yyyy, as everywhere in the app. The app's
    own import reads it back (stage, close reason, date)."""
    cols = ["id", "stage", "close_reason", *store.FIELDS, "applied_on", "created_at", "updated_at"]
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";" if lang == "pt-PT" else ",")
    w.writerow(cols)
    for a in apps:
        applied = next((e["day"] for e in a["events"] if e["kind"] == "applied"), "")
        applied = f"{applied[8:10]}/{applied[5:7]}/{applied[:4]}" if len(applied) == 10 else applied
        w.writerow([_cell(a.get(c, "") if c != "applied_on" else applied) for c in cols])
    return "﻿" + buf.getvalue()  # BOM so Excel opens UTF-8 (accents) correctly


def export_all(db, folder: Path) -> Path:
    data = collect(db)
    stamp = datetime.now().strftime("%Y-%m-%d-%H%M%S")
    # new_file: two exports in the same second wrote the same file
    target = new_file(downloads_folder(folder / "exports"), f"jobs-export-{stamp}.zip")
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("jobs-export.json", json.dumps(data, ensure_ascii=False, indent=2))
        z.writestr("applications.csv", applications_csv(data["applications"], store.get_settings(db).get("language", "en")))
        z.writestr("README.txt", README)
    return target
