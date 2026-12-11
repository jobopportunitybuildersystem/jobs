# SPDX-License-Identifier: AGPL-3.0-or-later
"""The data key and the slots that unlock it.

How the encryption works, in plain words:

* The database is encrypted with one random 256-bit **data key**. It is created once
  at setup and never changes, so changing the password does not re-encrypt everything.
* The data key is never stored as is. It is stored several times, each copy locked
  ("wrapped") with AES-256-GCM under a different **slot key**:
    - password slot:          slot key from the password (Argon2id)
    - recovery slot:          slot key from the recovery key (Argon2id), optional
    - security-key slot:      slot key from the security key's PRF/hmac-secret output (HKDF)
    - password+key slot:      slot key from BOTH, so neither alone opens the data
* Opening any one slot gives back the data key. Which slots exist depends on the
  login mode the user picked at setup.

The slots live in ``vault.json`` next to the database. That file holds no secrets in
the clear: an attacker who copies it still has to guess the password (slowed down by
Argon2id) or hold the security key. Deleting or editing it can only lock the user out,
which is why the recovery key exists.

Honest limit: Python cannot reliably wipe secrets from memory. While the app is
unlocked, the data key is in the core's memory, like in any app that shows your data.
"""

from __future__ import annotations

import base64
import json
import os
import secrets
from dataclasses import dataclass
from pathlib import Path

from argon2.low_level import Type, hash_secret_raw
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

VAULT_VERSION = 1
KEY_LEN = 32  # 256-bit keys everywhere

# Argon2id cost: RFC 9106 section 4, "second recommended option" (64 MiB, 3 passes,
# 4 lanes). Takes well under a second on a normal laptop and makes guessing costly.
ARGON2_PARAMS = {"time_cost": 3, "memory_cost": 64 * 1024, "parallelism": 4}

# Login modes the user can pick at setup (each shown with pros/cons in the UI).
LOGIN_MODES = {
    "password": "Password only",
    "password_totp": "Password + authenticator code (TOTP). The code locks the app window only.",
    "password_key": "Password + security key. Both are needed to decrypt the data.",
    "key_only": "Security key (with its PIN or Windows Hello) instead of a password.",
}


class VaultError(Exception):
    """Wrong password/key, missing slot, or a damaged vault file."""


def b64e(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def b64d(text: str) -> bytes:
    return base64.b64decode(text.encode("ascii"))


# ---------------------------------------------------------------------------
# Slot keys
# ---------------------------------------------------------------------------

def password_key(password: str, salt: bytes, params: dict | None = None) -> bytes:
    """Stretch a password (or recovery key) into a 256-bit key with Argon2id."""
    p = params or ARGON2_PARAMS
    return hash_secret_raw(
        secret=password.encode("utf-8"),
        salt=salt,
        time_cost=p["time_cost"],
        memory_cost=p["memory_cost"],
        parallelism=p["parallelism"],
        hash_len=KEY_LEN,
        type=Type.ID,
    )


def hkdf(material: bytes, salt: bytes, info: bytes) -> bytes:
    """Derive a 256-bit key from material that is already random (e.g. a PRF output)."""
    return HKDF(algorithm=hashes.SHA256(), length=KEY_LEN, salt=salt, info=info).derive(material)


def new_recovery_key() -> str:
    """A 160-bit random recovery key, shown as 8 groups of 4 letters/digits.

    Base32 avoids look-alike characters such as 0/O and 1/l, so it can be typed back
    from a printout.
    """
    raw = base64.b32encode(secrets.token_bytes(20)).decode("ascii")  # 32 characters
    return "-".join(raw[i : i + 4] for i in range(0, 32, 4))


def normalise_recovery_key(text: str) -> str:
    """Accept the recovery key with or without dashes/spaces, any letter case."""
    return "".join(ch for ch in text.upper() if ch.isalnum())


# ---------------------------------------------------------------------------
# The vault file
# ---------------------------------------------------------------------------

@dataclass
class Slot:
    """One wrapped copy of the data key."""

    id: str
    kind: str  # "password" | "recovery" | "key" | "password+key"
    salt: bytes
    nonce: bytes
    wrapped: bytes
    kdf_params: dict | None = None  # Argon2 cost, for slots that use a password
    credential: dict | None = None  # security key data: credential id, rp id, PRF salt

    def aad(self) -> bytes:
        # The slot id and kind are bound to the ciphertext, so a slot can't be
        # relabelled (e.g. a "key" slot passed off as a "password" slot).
        return f"jobs-vault-v{VAULT_VERSION}|{self.id}|{self.kind}".encode()

    def to_json(self) -> dict:
        out = {
            "id": self.id,
            "kind": self.kind,
            "salt": b64e(self.salt),
            "nonce": b64e(self.nonce),
            "wrapped": b64e(self.wrapped),
        }
        if self.kdf_params:
            out["kdf_params"] = self.kdf_params
        if self.credential:
            out["credential"] = self.credential
        return out

    @classmethod
    def from_json(cls, d: dict) -> "Slot":
        return cls(
            id=d["id"],
            kind=d["kind"],
            salt=b64d(d["salt"]),
            nonce=b64d(d["nonce"]),
            wrapped=b64d(d["wrapped"]),
            kdf_params=d.get("kdf_params"),
            credential=d.get("credential"),
        )


def _wrap(slot_key: bytes, data_key: bytes, slot: Slot) -> None:
    slot.nonce = os.urandom(12)
    slot.wrapped = AESGCM(slot_key).encrypt(slot.nonce, data_key, slot.aad())


def _unwrap(slot_key: bytes, slot: Slot) -> bytes:
    try:
        return AESGCM(slot_key).decrypt(slot.nonce, slot.wrapped, slot.aad())
    except InvalidTag:
        # Same message for every failure so it doesn't reveal which part was wrong.
        raise VaultError("Could not unlock: wrong password, recovery key or security key.")


class Vault:
    """Reads and writes vault.json and opens its slots."""

    FILE_NAME = "vault.json"

    def __init__(self, folder: Path):
        self.path = folder / self.FILE_NAME
        self.login_mode: str | None = None
        self.slots: list[Slot] = []

    # -- file -------------------------------------------------------------

    def exists(self) -> bool:
        return self.path.exists()

    def load(self) -> "Vault":
        try:
            data = json.loads(self.path.read_text("utf-8"))
            if data.get("version") != VAULT_VERSION:
                raise VaultError(f"Unsupported vault version: {data.get('version')}")
            self.login_mode = data["login_mode"]
            self.slots = [Slot.from_json(s) for s in data["slots"]]
        except (OSError, ValueError, KeyError) as exc:
            raise VaultError(f"The vault file is missing or damaged: {exc}") from exc
        return self

    def save(self) -> None:
        data = {
            "version": VAULT_VERSION,
            "login_mode": self.login_mode,
            "slots": [s.to_json() for s in self.slots],
        }
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), "utf-8")
        os.replace(tmp, self.path)  # atomic: never leaves a half-written vault

    def has(self, kind: str) -> bool:
        return any(s.kind == kind for s in self.slots)

    def slot(self, kind: str) -> Slot:
        for s in self.slots:
            if s.kind == kind:
                return s
        raise VaultError(f"This vault has no {kind} slot.")

    # -- adding slots (setup) -----------------------------------------------

    def _new_slot(self, kind: str, **extra) -> Slot:
        return Slot(id=secrets.token_hex(8), kind=kind, salt=os.urandom(16), nonce=b"", wrapped=b"", **extra)

    def add_password_slot(self, data_key: bytes, password: str) -> None:
        slot = self._new_slot("password", kdf_params=dict(ARGON2_PARAMS))
        _wrap(password_key(password, slot.salt, slot.kdf_params), data_key, slot)
        self.slots.append(slot)

    def add_recovery_slot(self, data_key: bytes, recovery_key: str) -> None:
        slot = self._new_slot("recovery", kdf_params=dict(ARGON2_PARAMS))
        _wrap(password_key(normalise_recovery_key(recovery_key), slot.salt, slot.kdf_params), data_key, slot)
        self.slots.append(slot)

    def add_key_slot(self, data_key: bytes, prf_output: bytes, credential: dict, password: str | None = None) -> None:
        """Security-key slot. With a password, both are needed (password+key)."""
        if password is None:
            slot = self._new_slot("key", credential=credential)
            slot_key = hkdf(prf_output, slot.salt, b"jobs/slot/key")
        else:
            slot = self._new_slot("password+key", credential=credential, kdf_params=dict(ARGON2_PARAMS))
            slot_key = hkdf(password_key(password, slot.salt, slot.kdf_params) + prf_output, slot.salt, b"jobs/slot/password+key")
        _wrap(slot_key, data_key, slot)
        self.slots.append(slot)

    # -- opening slots (unlock) ---------------------------------------------

    def open_password(self, password: str) -> bytes:
        s = self.slot("password")
        return _unwrap(password_key(password, s.salt, s.kdf_params), s)

    def open_recovery(self, recovery_key: str) -> bytes:
        s = self.slot("recovery")
        return _unwrap(password_key(normalise_recovery_key(recovery_key), s.salt, s.kdf_params), s)

    def open_key(self, prf_output: bytes, password: str | None = None) -> bytes:
        if password is None:
            s = self.slot("key")
            return _unwrap(hkdf(prf_output, s.salt, b"jobs/slot/key"), s)
        s = self.slot("password+key")
        return _unwrap(hkdf(password_key(password, s.salt, s.kdf_params) + prf_output, s.salt, b"jobs/slot/password+key"), s)


def new_data_key() -> bytes:
    return secrets.token_bytes(KEY_LEN)
