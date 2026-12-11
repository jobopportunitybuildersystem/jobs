# SPDX-License-Identifier: AGPL-3.0-or-later
"""Windows test of the real installer, run by CI on a Windows runner (no Windows PC needed for these parts).

Installs the .exe silently, starts the app with WebView2's debugging port on, and drives the real app
window with Playwright: setup and unlock (password + recovery key, password + authenticator code), start
over, the local AI engine on Windows, the speech engine on a real recording, the microphone in the window
(a fake microphone), the main pages, the setup wizard screen by screen, and closing (no core left running). Screenshots and results.json go to
e2e-out/ (uploaded by CI). Security-key modes need a person with a key: they stay on Tiago's list.

Usage: python windows_e2e.py <folder with the installer> <jfk.wav>
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import time
import traceback
import urllib.request
from pathlib import Path

import pyotp
from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "core" / "tests"))
from ui_walk import walk_wizard  # noqa: E402  (the same wizard walk as the Linux test)

OUT = Path("e2e-out")
PORT = 9222
PASSWORD = "correct horse battery staple"
RESULTS: list[dict] = []


def check(name: str):
    """Runs one check; records pass/fail with the reason, and goes on with the next one."""
    def wrap(fn):
        t0 = time.time()
        try:
            note = fn()
            RESULTS.append({"check": name, "ok": True, "note": note or "", "seconds": round(time.time() - t0)})
        except Exception as exc:  # noqa: BLE001  (a test report: every failure is written down)
            RESULTS.append({"check": name, "ok": False, "note": f"{type(exc).__name__}: {exc}",
                            "trace": traceback.format_exc()[-1500:], "seconds": round(time.time() - t0)})
        print(("PASS " if RESULTS[-1]["ok"] else "FAIL ") + name + ": " + RESULTS[-1]["note"], flush=True)
        return fn
    return wrap


def install(folder: Path) -> Path:
    setup = next(folder.rglob("*-setup.exe"))
    subprocess.run([str(setup), "/S"], check=True, timeout=300)
    local = Path(os.environ["LOCALAPPDATA"])
    for core in [*local.glob("*/jobs-core*.exe"), *local.glob("Programs/*/jobs-core*.exe")]:
        exes = [p for p in core.parent.glob("*.exe") if p.name.lower() not in ("uninstall.exe", core.name.lower())]
        if exes:
            return exes[0]
    raise RuntimeError("installed app not found under %LOCALAPPDATA%")


def wait_cdp(app: subprocess.Popen, seconds=240) -> None:
    end = time.time() + seconds
    while time.time() < end:
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json/version", timeout=2).read()
            return
        except OSError:
            if app.poll() is not None:
                break
            time.sleep(1)
    raise RuntimeError("the app window's debugging port never opened. " + diagnose(app))


def diagnose(app: subprocess.Popen) -> str:
    """What was going on, for the report: the app's exit code, what runs, the data folder and its logs."""
    data = Path(os.environ["APPDATA"]) / "jobopportunitybuildersystem-jobs"
    files = [str(f.relative_to(data)) for f in data.rglob("*")][:40] if data.exists() else []
    logs = ""
    for f in sorted(data.rglob("*.log")) if data.exists() else []:
        logs += f"\n--- {f.name} ---\n" + f.read_text("utf-8", "replace")[-1500:]
    ps = r"""
Get-CimInstance Win32_Process -Filter "name='msedgewebview2.exe'" | ForEach-Object {
  $c = [string]$_.CommandLine; "$($_.ProcessId) parent $($_.ParentProcessId): " + $c.Substring(0, [Math]::Min(400, $c.Length)) }
Get-NetTCPConnection -State Listen | Where-Object { $_.LocalPort -ge 1024 } | ForEach-Object {
  "listen $($_.LocalAddress):$($_.LocalPort) pid $($_.OwningProcess)" }
"""
    procs = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True).stdout
    return (f"\n{procs}\napp exit code: {app.poll()}; desktop: {processes('jobs-desktop.exe')}; core: {processes('jobs-core.exe')}; "
            f"webview: {len(processes('msedgewebview2.exe'))} process(es); data folder: {files}{logs}")


def api(page, path: str, body=None, method: str | None = None) -> dict:
    return page.evaluate("""async ([path, body, method]) => {
      const r = await fetch('/api/' + path, {method: method || (body === null ? 'GET' : 'POST'),
        headers: {'Content-Type': 'application/json', 'X-Jobs-Token': sessionStorage.getItem('jobsToken') || ''},
        body: body === null ? undefined : JSON.stringify(body)});
      let data = null; try { data = await r.json(); } catch (e) {}
      return {status: r.status, data};
    }""", [path, body, method])


def retry(page, path: str, body=None) -> dict:
    """Like a person: after a wrong try the app makes you wait a moment (it says how long)."""
    for _ in range(5):
        r = api(page, path, body)
        if r["status"] != 429:
            return r
        time.sleep(3)
    return r


def go(page, base: str, route: str) -> None:
    """Opens a page of the app as after unlocking (skips the start-up animation)."""
    page.evaluate("sessionStorage.setItem('jobsBooted', '1')")
    page.goto(base + "#/" + route)
    page.reload()
    page.wait_for_timeout(3000)


def ok(r: dict, what: str) -> dict:
    if r["status"] >= 400:
        raise RuntimeError(f"{what}: HTTP {r['status']} {r['data']}")
    return r["data"]


def processes(name: str) -> list[str]:
    out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {name}", "/NH"], capture_output=True, text=True).stdout
    return [line for line in out.splitlines() if name.lower() in line.lower()]


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # the Windows console can't print "🎤"
    folder, jfk = Path(sys.argv[1]), Path(sys.argv[2])
    OUT.mkdir(exist_ok=True)
    exe = install(folder)
    print("Installed:", exe, flush=True)
    args = f"--remote-debugging-port={PORT} --use-fake-device-for-media-stream --use-fake-ui-for-media-stream"
    # The shell adds this standard WebView2 variable to its own arguments (desktop/src-tauri/src/main.rs).
    app = subprocess.Popen([str(exe)], env=dict(os.environ, WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=args))
    shot = lambda page, n: page.screenshot(path=str(OUT / f"{n}.png"), full_page=True)

    with sync_playwright() as p:
        state: dict = {}

        @check("App starts: window and core")
        def _():
            wait_cdp(app)
            browser = p.chromium.connect_over_cdp(f"http://127.0.0.1:{PORT}")
            # Playwright may show WebView2's page as "about:blank" until it navigates again: ask the page itself.
            end = time.time() + 90
            page, last, seen, tries = None, "", "", 0
            while time.time() < end and page is None:
                pages = [pg for c in browser.contexts for pg in c.pages]
                if not pages and tries % 5 == 4:
                    # Since early Dec 2026 the Windows runner's WebView2 sometimes lists no pages to a
                    # connection made while the window was loading (the same installer passed, then
                    # failed): connecting again makes Playwright attach to the page that's there now.
                    browser.close()
                    browser = p.chromium.connect_over_cdp(f"http://127.0.0.1:{PORT}")
                    pages = [pg for c in browser.contexts for pg in c.pages]
                tries += 1
                seen = f"{len(browser.contexts)} context(s), pages: {[pg.url for pg in pages]}"
                for pg in pages:
                    try:
                        if "127.0.0.1" in pg.evaluate("location.href"):
                            page = pg
                            break
                    except Exception as exc:  # noqa: BLE001  (a page still loading)
                        last = f"{type(exc).__name__}: {str(exc)[:300]}"
                time.sleep(1)
            if page is None:
                targets = urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json/list", timeout=5).read().decode()[:400]
                raise RuntimeError(f"no app page; Playwright sees {seen}; last error: {last or 'none'}; targets: {targets}")
            page.wait_for_load_state()
            page.wait_for_timeout(3000)
            state.update(browser=browser, page=page, base=page.evaluate("location.origin") + "/")
            shot(page, "01-first-screen")
            return f"core page at {state['base']}; jobs-core running: {bool(processes('jobs-core.exe'))}"

        page = state.get("page")
        if page is None:
            json.dump(RESULTS, open(OUT / "results.json", "w"), indent=1)
            return 1

        @check("Setup: password + recovery key; lock and unlock both ways")
        def _():
            ok(api(page, "setup/begin", {"login_mode": "password", "password": PASSWORD}), "begin")
            fin = ok(api(page, "setup/finish", {"create_recovery": True}), "finish")
            key = fin.get("recovery_key") or next((v for v in fin.values() if isinstance(v, str) and len(v) > 20), None)
            ok(api(page, "lock", {}), "lock")
            if api(page, "unlock", {"password": "wrong password here"})["status"] != 401:
                raise RuntimeError("a wrong password was not refused")
            ok(retry(page, "unlock", {"password": PASSWORD}), "unlock with password")
            ok(api(page, "lock", {}), "lock")
            ok(api(page, "unlock/recovery", {"recovery_key": key}), "unlock with recovery key")
            return "recovery key returned: " + ("yes" if key else "NO")

        @check("Pages render (dashboard, CV, Interviews, Profile, Settings)")
        def _():
            ok(api(page, "settings", {"setup_complete": True, "setup_step": 0}, "PUT"), "settings")
            ok(api(page, "profile", {"name": "Ana Teste", "region": "Braga", "target_titles": ["Técnica de apoio"]}, "PUT"), "profile")
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            for n, route in enumerate(["", "cv", "prep", "profile", "settings"], 2):
                go(page, state["base"], route)
                shot(page, f"{n:02d}-{route or 'dashboard'}")
            if errors:
                raise RuntimeError("; ".join(errors[:3]))
            return "no page errors"

        @check("Start over, then password + authenticator code (wrong code refused)")
        def _():
            ok(api(page, "lock", {}), "lock")  # start over is for a forgotten login: only from the locked screen
            ok(api(page, "start-over", {"confirm": True}), "start over")
            page.wait_for_timeout(2000)
            begin = ok(api(page, "setup/begin", {"login_mode": "password_totp", "password": PASSWORD}), "begin")
            totp = pyotp.TOTP(begin["totp_secret"])
            ok(api(page, "setup/finish", {"create_recovery": False, "totp_code": totp.now()}), "finish")
            ok(api(page, "lock", {}), "lock")
            r = ok(retry(page, "unlock", {"password": PASSWORD}), "unlock")
            if not r.get("totp_pending"):
                raise RuntimeError("no code was asked after the password")
            bad = "000000" if totp.now() != "000000" else "111111"
            if api(page, "unlock/totp", {"code": bad})["status"] != 401:
                raise RuntimeError("a wrong code was not refused")
            ok(retry(page, "unlock/totp", {"code": totp.now()}), "right code")
            ok(api(page, "settings", {"setup_complete": True, "setup_step": 0}, "PUT"), "settings")
            return "ok"

        @check("Local AI engine on Windows: download, unpack, graphics card check")
        def _():
            started = None
            for accel in ("vulkan", "cpu"):
                r = api(page, "ai/local/download", {"accel": accel})
                if r["status"] < 400:
                    started = accel
                    break
            if not started:
                raise RuntimeError(f"no engine download started: {r['data']}")
            end = time.time() + 900
            while time.time() < end:
                st = ok(api(page, "ai/local/download"), "status")
                if st.get("state") in ("done", "error", "cancelled"):
                    break
                time.sleep(3)
            if st.get("state") != "done":
                raise RuntimeError(f"engine download: {st}")
            card = ok(api(page, "ai/local/check", {}), "card check")
            return f"engine {started}; devices: {[d.get('name') for d in card.get('devices', [])]}; recommended: {card.get('recommended')}"

        @check("Speech engine on Windows: model download and a real recording to text")
        def _():
            ok(api(page, "speech/download", {"model": "base"}), "download")
            end = time.time() + 600
            while time.time() < end:
                st = ok(api(page, "speech"), "status")
                if st["download"].get("state") in ("done", "error", "cancelled"):
                    break
                time.sleep(2)
            if not st["ready"]:
                raise RuntimeError(f"speech model: {st['download']}")
            t0 = time.time()
            text = ok(api(page, "speech/transcribe", {"data": base64.b64encode(jfk.read_bytes()).decode()}), "transcribe")["text"]
            if "fellow americans" not in text.lower():
                raise RuntimeError(f"unexpected text: {text!r}")
            return f"{time.time() - t0:.1f} s: {text}"

        @check("Microphone in the window (fake microphone) for a spoken answer")
        def _():
            go(page, state["base"], "prep")
            page.locator("#mock").get_by_role("button", name="Start").click()
            page.wait_for_selector(".mock-q", timeout=10000)
            page.get_by_role("button", name="🎤 Speak").click()
            page.wait_for_timeout(3000)
            page.get_by_role("button", name="■ Stop").click()
            end = time.time() + 120
            while time.time() < end and "Turning" in page.inner_text(".speak"):
                time.sleep(1)
            state_text = page.inner_text(".speak")
            shot(page, "07-spoken-answer")
            if not any(x in state_text for x in ("Added to your answer", "No words heard")):
                raise RuntimeError(f"after recording: {state_text!r}")
            return state_text.strip()

        @check("Setup wizard in the window: every step from a fresh start, Back keeps choices")
        def _():
            ok(api(page, "lock", {}), "lock")
            ok(api(page, "start-over", {"confirm": True}), "start over")  # a fresh install's first screen
            page.reload()
            passed = walk_wizard(page, log=lambda line: print("  " + line, flush=True))
            shot(page, "20-after-wizard")
            return f"{len(passed) - 1} steps, finished"

        @check("Closing the window stops the core")
        def _():
            try:
                state["browser"].close()
            except Exception:  # noqa: BLE001  (only disconnects from the window)
                pass
            subprocess.run(["taskkill", "/IM", exe.name], capture_output=True)  # like clicking ✕ (no /F)
            end = time.time() + 30
            while time.time() < end and (processes("jobs-core.exe") or processes(exe.name)):
                time.sleep(1)
            left = processes("jobs-core.exe") + processes(exe.name)
            if left:
                raise RuntimeError(f"still running: {left}")
            return "nothing left running"

    if app.poll() is None:
        app.kill()
    json.dump(RESULTS, open(OUT / "results.json", "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    failed = [r["check"] for r in RESULTS if not r["ok"]]
    print(f"\n{len(RESULTS) - len(failed)} of {len(RESULTS)} checks passed." + (f" Failed: {failed}" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
