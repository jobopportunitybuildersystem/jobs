# SPDX-License-Identifier: AGPL-3.0-or-later
"""The encrypted database (SQLite + SQLCipher).

SQLCipher encrypts every page of the file with AES-256 and checks each page with an
HMAC, so the file can be neither read nor silently edited without the data key.

We pass SQLCipher the random 256-bit data key directly (the "raw key" form
``x'...'``). Its own password stretching is skipped because the key is already
random; the slow, guess-resistant step happens in vault.py with Argon2id.
"""

from __future__ import annotations

import threading
from contextlib import contextmanager
from pathlib import Path

import sqlcipher3

DB_FILE_NAME = "jobs.db"
SCHEMA_VERSION = 5

# Version 1: settings only (milestone 0).
SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

# Each later version is one migration, run once and in order. Never edit a migration
# that has shipped: add a new one instead, or existing data folders break.
MIGRATIONS = {
    2: """
    -- One row per job: a lead the user hasn't decided on yet, or an application.
    CREATE TABLE applications (
        id             INTEGER PRIMARY KEY,
        company        TEXT NOT NULL DEFAULT '',
        role           TEXT NOT NULL DEFAULT '',
        url            TEXT NOT NULL DEFAULT '',
        source         TEXT NOT NULL DEFAULT '',
        location       TEXT NOT NULL DEFAULT '',
        work_type      TEXT NOT NULL DEFAULT '',   -- remote, hybrid, onsite or ''
        salary         TEXT NOT NULL DEFAULT '',
        deadline       TEXT NOT NULL DEFAULT '',   -- YYYY-MM-DD or ''
        description    TEXT NOT NULL DEFAULT '',
        contact        TEXT NOT NULL DEFAULT '',
        notes          TEXT NOT NULL DEFAULT '',
        next_step      TEXT NOT NULL DEFAULT '',
        next_step_date TEXT NOT NULL DEFAULT '',   -- YYYY-MM-DD or ''
        stage          TEXT NOT NULL,              -- see store.STAGES
        close_reason   TEXT NOT NULL DEFAULT '',   -- see store.CLOSE_REASONS
        created_at     TEXT NOT NULL,
        updated_at     TEXT NOT NULL
    );
    -- One row per stage change, with the day it happened. The progress chart counts these.
    CREATE TABLE events (
        id             INTEGER PRIMARY KEY,
        application_id INTEGER NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
        kind           TEXT NOT NULL,              -- a stage, or closed_<reason>
        day            TEXT NOT NULL               -- YYYY-MM-DD
    );
    CREATE INDEX events_day ON events(day);
    -- Weekly goals. counts = 'applications' (counted automatically) or 'manual'.
    CREATE TABLE goals (
        id     INTEGER PRIMARY KEY,
        name   TEXT NOT NULL,
        unit   TEXT NOT NULL DEFAULT '',
        target REAL NOT NULL,
        counts TEXT NOT NULL DEFAULT 'manual',
        sort   INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE goal_log (
        id      INTEGER PRIMARY KEY,
        goal_id INTEGER NOT NULL REFERENCES goals(id) ON DELETE CASCADE,
        day     TEXT NOT NULL,
        amount  REAL NOT NULL
    );
    -- The user's own dates for "Coming up", e.g. an exam.
    CREATE TABLE dates (
        id    INTEGER PRIMARY KEY,
        title TEXT NOT NULL,
        day   TEXT NOT NULL,
        note  TEXT NOT NULL DEFAULT ''
    );
    """,
    3: """
    -- One row per AI request, for the usage page and the optional monthly limit.
    CREATE TABLE ai_usage (
        id         INTEGER PRIMARY KEY,
        at         TEXT NOT NULL,               -- ISO time
        provider   TEXT NOT NULL,
        model      TEXT NOT NULL DEFAULT '',
        task       TEXT NOT NULL,
        tokens_in  INTEGER NOT NULL DEFAULT 0,
        tokens_out INTEGER NOT NULL DEFAULT 0,
        cost       REAL,                        -- US$, only when the service reports it
        online     INTEGER NOT NULL DEFAULT 1,
        ok         INTEGER NOT NULL DEFAULT 1
    );
    CREATE INDEX ai_usage_at ON ai_usage(at);
    -- What the AI found in a job ad, with a copy of the ad (ads often disappear later).
    -- Kept with the job, for interview preparation.
    CREATE TABLE ad_reads (
        id             INTEGER PRIMARY KEY,
        application_id INTEGER REFERENCES applications(id) ON DELETE CASCADE,
        created_at     TEXT NOT NULL,
        provider       TEXT NOT NULL DEFAULT '',
        model          TEXT NOT NULL DEFAULT '',
        ad_text        TEXT NOT NULL,
        result         TEXT NOT NULL            -- JSON, see ai/read_ad.py
    );
    CREATE INDEX ad_reads_app ON ad_reads(application_id);
    """,
    4: """
    -- Job-related emails only (see mail.py): replies from companies, kept encrypted like everything else.
    CREATE TABLE emails (
        id             INTEGER PRIMARY KEY,
        folder         TEXT NOT NULL,
        uid            INTEGER NOT NULL,
        message_id     TEXT NOT NULL DEFAULT '',
        received       TEXT NOT NULL,
        from_addr      TEXT NOT NULL DEFAULT '',
        from_name      TEXT NOT NULL DEFAULT '',
        subject        TEXT NOT NULL DEFAULT '',
        body           TEXT NOT NULL DEFAULT '',      -- plain text, quoted earlier messages removed
        application_id INTEGER REFERENCES applications(id) ON DELETE SET NULL,
        kind           TEXT NOT NULL DEFAULT '',      -- interview, rejection, offer, info, received, other, unclear
        kind_by        TEXT NOT NULL DEFAULT '',      -- code, ai, user
        quote          TEXT NOT NULL DEFAULT '',      -- the words that say so
        action         TEXT NOT NULL DEFAULT '',      -- JSON: the stage change made, for Undo
        status         TEXT NOT NULL DEFAULT 'new'    -- new, done, dismissed
    );
    CREATE INDEX emails_app ON emails(application_id);
    CREATE INDEX emails_status ON emails(status);
    """,
    5: """
    -- People met through a job: recruiters, interviewers, a referral. Kept with that job.
    CREATE TABLE contacts (
        id             INTEGER PRIMARY KEY,
        application_id INTEGER REFERENCES applications(id) ON DELETE CASCADE,
        name           TEXT NOT NULL,
        role           TEXT NOT NULL DEFAULT '',
        email          TEXT NOT NULL DEFAULT '',
        phone          TEXT NOT NULL DEFAULT '',
        link           TEXT NOT NULL DEFAULT '',
        notes          TEXT NOT NULL DEFAULT '',
        last_contact   TEXT NOT NULL DEFAULT ''      -- yyyy-mm-dd
    );
    CREATE INDEX contacts_app ON contacts(application_id);
    """,
}


class DatabaseError(Exception):
    pass


class Database:
    """One connection, shared by the API threads behind a lock."""

    def __init__(self, path: Path, data_key: bytes):
        self.path = path
        self._lock = threading.Lock()
        self._conn = sqlcipher3.connect(str(path), check_same_thread=False)
        # The key must be the very first statement on a SQLCipher connection.
        self._conn.execute(f"PRAGMA key = \"x'{data_key.hex()}'\"")
        try:
            # Reading the schema forces a decrypt; a wrong key fails right here.
            self._conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
        except sqlcipher3.DatabaseError as exc:
            self._conn.close()
            raise DatabaseError("The database could not be decrypted with this key.") from exc
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.executescript(SCHEMA)
        if self.get("schema_version") is None:
            self.set("schema_version", "1")
        self._migrate()

    def _migrate(self) -> None:
        current = int(self.get("schema_version") or 1)
        if current > SCHEMA_VERSION:
            # Data from a newer app version: refuse rather than damage it.
            self._conn.close()
            raise DatabaseError("This data was made by a newer version of J.O.B.S. Please update the app.")
        for version in range(current + 1, SCHEMA_VERSION + 1):
            with self._lock, self._conn:
                # executescript commits on its own; the version is written right after.
                self._conn.executescript(MIGRATIONS[version])
                self._conn.execute(
                    "INSERT INTO settings (key, value) VALUES ('schema_version', ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (str(version),))

    # -- plain queries, used by store.py -------------------------------------

    def rows(self, sql: str, params: tuple | list = ()) -> list[dict]:
        with self._lock:
            cur = self._conn.execute(sql, params)
            names = [d[0] for d in cur.description or []]
            return [dict(zip(names, r)) for r in cur.fetchall()]

    def row(self, sql: str, params: tuple | list = ()) -> dict | None:
        found = self.rows(sql, params)
        return found[0] if found else None

    def write(self, sql: str, params: tuple | list = ()) -> int:
        """Runs one change in its own transaction. Returns the new row id (for INSERT)."""
        with self._lock, self._conn:
            return self._conn.execute(sql, params).lastrowid

    @contextmanager
    def transaction(self):
        """Several changes that must all happen or none:
        `with db.transaction() as conn: conn.execute(...)`. Rolls back on any error."""
        with self._lock, self._conn:
            yield self._conn

    def cipher_version(self) -> str:
        """SQLCipher version, e.g. '4.6.1 community'. Proves encryption is really on."""
        with self._lock:
            row = self._conn.execute("PRAGMA cipher_version").fetchone()
        return row[0] if row else ""

    def get(self, key: str) -> str | None:
        with self._lock:
            row = self._conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def set(self, key: str, value: str) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )

    def delete(self, key: str) -> None:
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM settings WHERE key = ?", (key,))

    def close(self) -> None:
        with self._lock:
            self._conn.close()
