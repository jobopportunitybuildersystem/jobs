# SPDX-License-Identifier: AGPL-3.0-or-later
"""Security keys and Windows Hello, handled by the core (not by the app window).

Why here and not in the window: on Linux neither Tauri's web engine (WebKitGTK) nor
Electron supports WebAuthn, so passkeys can't work inside the window there. Yubico's
python-fido2 talks to the key directly over USB on Linux and macOS, and uses Windows'
own WebAuthn API (Windows Hello, security keys) on Windows.

What we use from the key: the PRF extension (built on CTAP2 "hmac-secret"). Given a
fixed salt, the key returns 32 bytes that only that key can produce for that salt.
vault.py turns those bytes into a slot key. No server is involved, so there is no
signature to check: a fake device can't produce the right PRF output, and then the
slot simply doesn't open.

Things that must be tested on real hardware (cannot be tested in CI):
  * YubiKey on Fedora: needs the usual udev rule giving the logged-in user access to
    FIDO devices (systemd ships one; Fedora has it).
  * Windows: whether Windows Hello and security keys return PRF through the Windows
    API on the tester's Windows version.
"""

from __future__ import annotations

import os
import secrets
import sys
from typing import Any

from fido2.client import ClientError, DefaultClientDataCollector, Fido2Client, UserInteraction
from fido2.hid import CtapHidDevice

# The "relying party" a credential belongs to. For a local app it only has to be
# stable; it is never looked up on the internet.
RP_ID = "jobs.jobopportunitybuildersystem.local"
ORIGIN = f"https://{RP_ID}"
TIMEOUT_MS = 30_000


class SecurityKeyError(Exception):
    pass


class _PinFromApp(UserInteraction):
    """Gives the key the PIN the user typed in the app (if the key asks for one)."""

    def __init__(self, pin: str | None):
        self._pin = pin

    def request_pin(self, permissions, rp_id):
        return self._pin or None  # None = cancel, the app then asks for the PIN

    def request_uv(self, permissions, rp_id):
        return True


def _collector() -> DefaultClientDataCollector:
    # Our RP ID is not a real web domain, so skip the browser-style domain check.
    return DefaultClientDataCollector(ORIGIN, verify=lambda rp_id, origin: True)


def _client(pin: str | None):
    if sys.platform == "win32":
        from fido2.client.windows import WindowsClient

        if WindowsClient.is_available():
            # Windows shows its own dialog (Windows Hello or security key + PIN).
            return WindowsClient(_collector(), allow_hmac_secret=True)
    devices = list(CtapHidDevice.list_devices())
    if not devices:
        raise SecurityKeyError("No security key found. Plug it in and try again.")
    return Fido2Client(devices[0], _collector(), user_interaction=_PinFromApp(pin))


def available() -> dict:
    """What the UI can offer: Windows' own API, or the USB keys we can see."""
    info: dict[str, Any] = {"windows_api": False, "usb_keys": 0}
    if sys.platform == "win32":
        try:
            from fido2.client.windows import WindowsClient

            info["windows_api"] = WindowsClient.is_available()
        except Exception:  # noqa: BLE001 - any failure just means "not available"
            pass
    try:
        info["usb_keys"] = len(list(CtapHidDevice.list_devices()))
    except Exception:  # noqa: BLE001 - e.g. no permission to USB devices
        pass
    return info


def _prf_value(ext_results, field: str):
    """Read prf.enabled or prf.results.first, whichever shape python-fido2 returns."""
    prf = getattr(ext_results, "prf", None)
    if prf is None:
        return None
    if field == "enabled":
        return prf.get("enabled") if isinstance(prf, dict) else getattr(prf, "enabled", None)
    results = prf.get("results") if isinstance(prf, dict) else getattr(prf, "results", None)
    if results is None:
        return None
    first = results.get("first") if isinstance(results, dict) else getattr(results, "first", None)
    if isinstance(first, str):  # dict form is base64url text
        from fido2.utils import websafe_decode

        first = websafe_decode(first)
    return first


def evaluate(credential: dict, pin: str | None = None) -> bytes:
    """Ask the key for its PRF output for this credential's salt (one touch)."""
    from fido2.utils import websafe_decode

    client = _client(pin)
    try:
        selection = client.get_assertion(
            {
                "rpId": RP_ID,
                "challenge": os.urandom(32),  # unused: nothing verifies it, see module notes
                "timeout": TIMEOUT_MS,
                "allowCredentials": [{"type": "public-key", "id": websafe_decode(credential["id"])}],
                "userVerification": credential["uv"],
                "extensions": {"prf": {"eval": {"first": websafe_decode(credential["prf_salt"])}}},
            }
        )
        response = selection.get_response(0)
    except ClientError as exc:
        raise SecurityKeyError(f"The security key did not answer: {exc}") from exc
    output = _prf_value(response.client_extension_results, "results")
    if not output:
        raise SecurityKeyError("This key or this system did not return a PRF result.")
    return output


def enroll(require_uv: bool, pin: str | None = None) -> tuple[dict, bytes]:
    """Register a new credential on the key and return (credential info, PRF output).

    require_uv: True for "security key alone" (the key's PIN or Windows Hello is then
    always needed), False for "password + key" (a touch is enough, the password is the
    other factor). The choice is stored, because the key returns a different PRF output
    with and without user verification.

    Two touches: one to create the credential, one to read its PRF output (most keys
    don't return PRF output at creation time).
    """
    from fido2.utils import websafe_encode

    uv = "required" if require_uv else "discouraged"
    client = _client(pin)
    try:
        reg = client.make_credential(
            {
                "rp": {"id": RP_ID, "name": "J.O.B.S."},
                "user": {"id": secrets.token_bytes(16), "name": "jobs-local-user", "displayName": "J.O.B.S."},
                "challenge": os.urandom(32),
                "timeout": TIMEOUT_MS,
                "pubKeyCredParams": [
                    {"type": "public-key", "alg": -7},    # ES256
                    {"type": "public-key", "alg": -8},    # EdDSA
                    {"type": "public-key", "alg": -257},  # RS256 (Windows Hello)
                ],
                "authenticatorSelection": {"userVerification": uv, "residentKey": "discouraged"},
                "extensions": {"prf": {}},
            }
        )
    except ClientError as exc:
        raise SecurityKeyError(f"Could not register the security key: {exc}") from exc
    if _prf_value(reg.client_extension_results, "enabled") is False:
        raise SecurityKeyError("This key does not support PRF/hmac-secret, so it can't protect the data.")
    credential = {
        "id": websafe_encode(reg.raw_id),
        "prf_salt": websafe_encode(secrets.token_bytes(32)),
        "uv": uv,
    }
    return credential, evaluate(credential, pin)
