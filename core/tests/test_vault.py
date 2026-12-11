# SPDX-License-Identifier: AGPL-3.0-or-later
"""Vault slots and the encrypted database, without the HTTP layer."""

import sqlite3
import time

import pytest

from jobs_core import vault as vault_mod
from jobs_core.db import Database, DatabaseError
from jobs_core.vault import Vault, VaultError, new_data_key, new_recovery_key


def test_password_slot_round_trip(data_folder):
    key = new_data_key()
    v = Vault(data_folder)
    v.login_mode = "password"
    v.add_password_slot(key, "correct horse battery")
    v.save()
    loaded = Vault(data_folder).load()
    assert loaded.open_password("correct horse battery") == key
    with pytest.raises(VaultError):
        loaded.open_password("wrong password!!")


def test_vault_file_holds_no_key_in_clear(data_folder):
    key = new_data_key()
    v = Vault(data_folder)
    v.login_mode = "password"
    v.add_password_slot(key, "correct horse battery")
    v.save()
    raw = (data_folder / "vault.json").read_bytes()
    assert key.hex().encode() not in raw and key not in raw


def test_recovery_key_format_and_typing_tolerance(data_folder):
    rk = new_recovery_key()
    assert len(rk) == 39 and rk.count("-") == 7  # 8 groups of 4
    key = new_data_key()
    v = Vault(data_folder)
    v.add_recovery_slot(key, rk)
    sloppy = rk.lower().replace("-", " ")
    assert v.open_recovery(sloppy) == key


def test_password_plus_key_needs_both(data_folder):
    key = new_data_key()
    prf = b"\x01" * 32
    v = Vault(data_folder)
    v.add_key_slot(key, prf, {"id": "x"}, password="correct horse battery")
    assert v.open_key(prf, password="correct horse battery") == key
    with pytest.raises(VaultError):
        v.open_key(prf, password="wrong password!!")  # right key, wrong password
    with pytest.raises(VaultError):
        v.open_key(b"\x02" * 32, password="correct horse battery")  # right password, wrong key
    with pytest.raises(VaultError):
        v.open_password("correct horse battery")  # no password-only slot exists


def test_slot_cannot_be_relabelled(data_folder):
    key = new_data_key()
    v = Vault(data_folder)
    v.add_password_slot(key, "correct horse battery")
    v.slots[0].kind = "recovery"  # tampering with vault.json
    with pytest.raises(VaultError):
        v.open_recovery("correct horse battery")


def test_database_is_really_encrypted(data_folder):
    key = new_data_key()
    db = Database(data_folder / "jobs.db", key)
    db.set("secret_note", "find me if you can")
    assert db.cipher_version()  # SQLCipher is active
    db.close()
    raw = (data_folder / "jobs.db").read_bytes()
    assert not raw.startswith(b"SQLite format 3")
    assert b"find me if you can" not in raw
    with pytest.raises(sqlite3.DatabaseError):  # plain SQLite can't read it
        sqlite3.connect(data_folder / "jobs.db").execute("SELECT * FROM settings").fetchall()
    with pytest.raises(DatabaseError):  # nor can SQLCipher with another key
        Database(data_folder / "jobs.db", new_data_key())
    assert Database(data_folder / "jobs.db", key).get("secret_note") == "find me if you can"


def test_real_argon2_cost_is_reasonable(monkeypatch):
    """The production setting (RFC 9106: 64 MiB, t=3, p=4) must stay usable."""
    monkeypatch.setattr(vault_mod, "ARGON2_PARAMS", {"time_cost": 3, "memory_cost": 64 * 1024, "parallelism": 4})
    start = time.perf_counter()
    vault_mod.password_key("correct horse battery", b"0" * 16)
    elapsed = time.perf_counter() - start
    print(f"Argon2id at full cost: {elapsed:.2f} s")
    assert elapsed < 5  # generous: CI machines are slow
