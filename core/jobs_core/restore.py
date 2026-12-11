# SPDX-License-Identifier: AGPL-3.0-or-later
"""Putting an export back: the app's own export (.zip, or the jobs-export.json inside it).

Everything the export holds replaces what the app has now: jobs with their history, goals,
dates, contacts, emails read, ads read, the profile, settings and what was kept per job
(fit, letter, research), the CV and practice answers. Before that, the current data is
exported to the Downloads folder, so a wrong file can be undone by restoring that copy.

Never taken from the file: the login, the authenticator secret, keys and passwords (the
export never holds them, and a file made by hand must not be able to set them). Columns
the file has and this version doesn't know are left out; only scalar values go in.
"""

from __future__ import annotations

import io
import json
import re
import zipfile

from . import store

MAX_FILE = 100_000_000          # the zip as uploaded
MAX_JSON = 300_000_000          # jobs-export.json unpacked (a zip bomb stops here)

# Settings keys taken from a file: user data only (never secret.*, totp_secret, login_mode,
# mail.account, search.config, which holds the web search key, or the mailbox's and the
# sources' running state).
KEYS = re.compile(r"^(profile|ai\.config|time\.log|prep\.(answers|stories)|mock\.sessions|"
                  r"review\.digest_week|sources\.(list|alerts)|cv\.[a-z_.]+|pref\.[a-z_]+|(fit|letter|research)\.\d+)$")

# Tables in an order that keeps their links (a job before its events, a goal before its log).
TABLES = ["applications", "events", "goals", "goal_log", "dates", "ad_reads", "contacts", "emails", "ai_usage"]


class RestoreError(ValueError):
    pass


def read(data: bytes) -> dict:
    """The export inside the uploaded bytes (a .zip from the app, or its .json)."""
    if len(data) > MAX_FILE:
        raise RestoreError("That file is too big to be an export from this app.")
    raw = data
    if data[:2] == b"PK":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                info = next((i for i in z.infolist() if i.filename.endswith("jobs-export.json")), None)
                if info is None:
                    raise RestoreError("This .zip has no jobs-export.json: pick an export made by this app.")
                if info.file_size > MAX_JSON:
                    raise RestoreError("That file is too big to be an export from this app.")
                raw = z.read(info)
        except zipfile.BadZipFile:
            raise RestoreError("That .zip file is damaged.") from None
    try:
        out = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError):
        raise RestoreError("That isn't an export from this app (pick the .zip it saved in Downloads).") from None
    if not isinstance(out, dict) or out.get("app") != "J.O.B.S." or out.get("export_format") not in (1, 2):
        raise RestoreError("That isn't an export from this app (pick the .zip it saved in Downloads).")
    return out


def summary(data: dict) -> dict:
    """What the file holds, to show before replacing anything."""
    apps = data.get("applications") or []
    return {"exported_at": str(data.get("exported_at", ""))[:25], "app_version": str(data.get("app_version", ""))[:20],
            "applications": len(apps) if isinstance(apps, list) else 0,
            "goals": len(data.get("goals") or []), "dates": len(data.get("dates") or [])}


def _columns(db, table: str) -> list[str]:
    return [r["name"] for r in db.rows(f"PRAGMA table_info({table})")]


def _rows(value) -> list[dict]:
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(r, dict) for r in value):
        raise RestoreError("That export is damaged (a list isn't as the app writes it).")
    return value


def _scalar(v):
    if v is None or isinstance(v, (str, int, float)) and not isinstance(v, bool):
        return v
    if isinstance(v, bool):
        return int(v)
    raise RestoreError("That export is damaged (a value isn't as the app writes it).")


def apply(db, data: dict) -> dict:
    """Replaces the app's data with the export's. Returns how many of each were put back."""
    tables = {t: [] for t in TABLES}
    for app in _rows(data.get("applications")):
        tables["events"] += [{**e, "application_id": app.get("id")} for e in _rows(app.get("events"))]
        tables["applications"].append({k: v for k, v in app.items() if k != "events"})
    for t in ("goals", "goal_log", "dates"):
        tables[t] = _rows(data.get(t))
    extra = data.get("tables") or {}
    if not isinstance(extra, dict):
        raise RestoreError("That export is damaged (a list isn't as the app writes it).")
    for t in ("ad_reads", "contacts", "emails", "ai_usage"):
        tables[t] = _rows(extra.get(t))
    if any(not isinstance(r.get("id"), int) for r in tables["applications"]):
        raise RestoreError("That export is damaged (a job has no number).")
    kept = data.get("store") or {}
    if not isinstance(kept, dict):
        raise RestoreError("That export is damaged (a list isn't as the app writes it).")
    kept = {k: v for k, v in kept.items() if isinstance(k, str) and KEYS.match(k) and isinstance(v, str)}

    counts, known = {}, {t: set(_columns(db, t)) for t in TABLES}
    old_keys = [r["key"] for r in db.rows("SELECT key FROM settings") if KEYS.match(r["key"])]
    try:
        _write(db, tables, known, kept, old_keys, counts)
    except Exception as exc:                 # the database refused a row: nothing was changed
        if type(exc).__name__ in ("IntegrityError", "OperationalError", "InterfaceError", "DataError"):
            raise RestoreError("That export is damaged (its parts don't fit together). Nothing was changed.") from None
        raise
    # A version-1 export has the profile and settings outside "store": through the usual checks.
    if "profile" not in kept and isinstance(data.get("profile"), dict):
        store.put_profile(db, data["profile"])
    if not any(k.startswith("pref.") for k in kept) and isinstance(data.get("settings"), dict):
        settings = {k: v for k, v in data["settings"].items() if k in store.SETTINGS}
        try:
            store.put_settings(db, settings)
        except store.StoreError:
            pass                    # settings out of range: the defaults stay
    return counts


def _write(db, tables, known, kept, old_keys, counts):
    with db.transaction() as conn:
        for t in reversed(TABLES):
            conn.execute(f"DELETE FROM {t}")
        for key in old_keys:
            conn.execute("DELETE FROM settings WHERE key = ?", (key,))
        for t in TABLES:
            cols = known[t]
            for row in tables[t]:
                use = [c for c in row if c in cols]
                if not use:
                    continue
                conn.execute(f"INSERT INTO {t} ({', '.join(use)}) VALUES ({', '.join('?' * len(use))})",
                             [_scalar(row[c]) for c in use])
            counts[t] = len(tables[t])
        for k, v in kept.items():
            conn.execute("INSERT INTO settings (key, value) VALUES (?, ?)", (k, v))
