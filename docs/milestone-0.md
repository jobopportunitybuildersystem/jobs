# Milestone 0 — spike

Goal: prove the base works on Linux and Windows before building features on it: desktop shell with the Python core inside, encrypted database, passkey/security-key login.

## Decisions (Tiago, 24 Nov 2026)

| Topic | Decision |
| --- | --- |
| Desktop shell | **Tauri v2.** Small installers, built-in signed updater (for later), system web engine. |
| Passkeys | Done **in the Python core** with Yubico's python-fido2, not in the window (see findings). |
| Login | **Every mode is a setup choice:** password · password + TOTP · password + security key · security key alone. |
| Recovery key | **Optional**, with a clear warning when skipped. |
| Commits | DCO sign-off with Tiago's GitHub no-reply address. |

## Findings (checked, with sources)

* **WebKitGTK (Tauri on Linux) has no WebAuthn**: WebKit bug [205350](https://bugs.webkit.org/show_bug.cgi?id=205350) is still open. **Electron has no Linux security-key support either**: Chromium only does WebAuthn natively on macOS and Windows ([Teams for Linux research](https://ismaelmartinez.github.io/teams-for-linux/development/research/webauthn-fido2-implementation-plan)). So passkeys inside the window would fail on Linux with either shell.
* **python-fido2 2.2** talks CTAP2 to USB keys on Linux/macOS and uses Windows' WebAuthn API (`webauthn.dll`, Windows Hello) on Windows, with PRF/hmac-secret support on both. BSD-2-Clause.
* **sqlcipher3 0.6.5** ships prebuilt wheels for Windows, macOS (arm64) and Linux (manylinux_2_28, so Fedora works). Reports `SQLCipher 4.20.0 community`. Wrapper license zlib; SQLCipher Community is BSD-style.
* **The GitHub connector can't write workflow files** (403). The CI file is in `ci/github-workflow.yml` until Tiago moves it to `.github/workflows/ci.yml`.

## What was built

* `core/jobs_core/vault.py` — random 256-bit data key; slots wrap it with AES-256-GCM. Password slots use Argon2id (RFC 9106, 64 MiB, t=3, p=4). Security-key slots use the key's PRF output (HKDF). "Password + key" mixes both, so neither alone opens the data.
* `core/jobs_core/db.py` — SQLCipher database opened with the raw data key.
* `core/jobs_core/fido.py` — security-key enrolment and PRF evaluation.
* `core/jobs_core/app.py` — local API + spike UI. Launch token, Host check (blocks DNS rebinding), no CORS, strict CSP, throttling after failures, TOTP with replay block and lock after 5 wrong codes. The TOTP requirement is read from **inside** the encrypted database, so editing `vault.json` can't skip it.
* `desktop/` — Tauri shell. Starts the core, opens the window on `127.0.0.1:<port>`, allows navigation only there, grants the page **no** Tauri APIs, stops the core on exit. The core also exits by itself if the shell dies (stdin pipe closes).
* CI — tests on Linux and Windows, then builds `.rpm`, `.deb`, `.AppImage` and a Windows `.exe` installer.

## Verified so far (in the Linux build workspace)

* 22 automated tests pass: every login mode, wrong password/key, recovery key, TOTP (wrong codes, lock-out, can't be skipped by editing vault.json), launch token, Host check, file really encrypted (no SQLite header, plain SQLite can't open it, text not findable in the file).
* The PyInstaller-bundled core runs and serves the UI.
* The Tauri app (release build) started headless: the window loaded `/`, `style.css`, `app.js` and `/api/status` from the core with the token. Killing the app also stopped the core.

**Not verifiable here, needs Tiago:** a real screen, a real YubiKey, and Windows.

## Known limits (honest list)

* **Security keys are untested on hardware.** The fake key in the tests behaves like hmac-secret, but real keys and Windows may differ.
* **Windows risk:** the key returns a different PRF output with and without PIN/biometric. If Windows sometimes asks for Windows Hello/PIN and sometimes not, "password + key" could fail to unlock. Must be tested.
* **Installers are unsigned**: Windows SmartScreen will warn ("Windows protected your PC" → More info → Run anyway). Signing is in the release milestone.
* The core is a PyInstaller one-file program (~32 MB): it unpacks itself at each start, so the first window takes a second or two.
* Test-build expiry and the startup integrity check are not in yet (release milestone).
* The UI and icon are placeholders. The real design comes in milestone 1.
* Password minimum is 12 characters, no other rules. Easy to change.
* TOTP on a local app only locks the window, not the data. This is shown in setup.
* No lock files yet (`Cargo.lock`, `package-lock.json`): CI resolves versions fresh. To add once pushing with git works.

## Test checklist for Tiago

Use a **throwaway password** and no real data. Uninstall afterwards if you like; the data folder is `~/.local/share/jobopportunitybuildersystem-jobs` (Linux) or `%APPDATA%\jobopportunitybuildersystem-jobs` (Windows). Delete it to start setup again.

**Fedora (`.rpm`)**
1. Install: `sudo dnf install ./JOBS-*.rpm`, start "JOBS" from the menu.
2. Setup with **Password only** + recovery key. Lock, unlock with password, lock, unlock with recovery key.
3. Delete the data folder. Setup with **Password + TOTP** (Aegis or similar). Lock, unlock, check a wrong code is refused.
4. Delete the data folder. Setup with **Password + security key** (YubiKey). Lock, unlock (password + touch). Try unlocking with the key unplugged: must fail.
5. Delete the data folder. Setup with **Security key alone** (YubiKey PIN). Lock, unlock.
6. Close the window, then check no `jobs-core` is left running: `pgrep -a jobs-core` prints nothing.

**Windows, tested automatically (27 Nov 2026)**: CI now installs the Windows `.exe` on a Windows runner and
drives the real app window (WebView2) — `desktop/tests/windows_e2e.py`, job "Windows app test", or rerun on
any build with the "Windows app test" workflow. All 8 checks pass: the app and core start; setup with
password + recovery key, wrong password refused, unlock with password and with the recovery key; the main
pages open with no errors; start over (from the locked screen), then password + authenticator code with a
wrong code refused; the local AI engine (Vulkan build) downloads, unpacks and checks for a graphics card;
the speech engine turns a real recording into text (11 s of audio in about 3 to 5 s); the microphone works in
the window (fake microphone); closing the window leaves no `jobs-core` running.
Found and fixed on the way: the speech engine would have flashed a black console window on Windows; Tauri
dropped WebView2's standard extra-arguments variable (now passed through when set).
**Still needs a person on Windows**: the security-key modes (Windows Hello and a YubiKey), the real
microphone prompt, how it looks and reads, and SmartScreen's warning for the unsigned installer.

**Windows (`.exe` installer)**: same steps 1–5. For security-key modes, try both **Windows Hello** and the **YubiKey** if you can. Also check no black console window appears next to the app. Step 6: Task Manager shows no `jobs-core`.

Report anything odd, with a screenshot if you can.
