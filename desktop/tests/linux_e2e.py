# SPDX-License-Identifier: AGPL-3.0-or-later
"""Linux test of the real .deb, run by CI on an Ubuntu runner (the Linux twin of windows_e2e.py).

Installs the .deb, starts the installed app on a virtual screen (Xvfb) and drives its real window
(WebKitGTK) through tauri-driver and WebKitWebDriver: the app-menu entry and icon, setup screen by
screen from a fresh start, the main tasks through the screens (checked in the saved data), every page
in English and Portuguese at several window sizes (no page errors, failed requests, squeezed boxes,
pages wider than the window or raw text keys), lock and unlock, the local AI engine on Linux, the
speech engine on a real recording, and closing (no core left running). Screenshots and results.json
go to e2e-out/ (uploaded by CI). Security-key modes need a person with a key: they stay on Tiago's list.

Usage: python linux_e2e.py <folder with the .deb> <jfk.wav>
Needs: webkit2gtk-driver, xvfb, tauri-driver (cargo install tauri-driver), pip install selenium.
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

from selenium import webdriver
from selenium.webdriver.common.options import ArgOptions

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "core" / "tests")]
from ui_walk import EN, PASSWORD, walk_wizard  # noqa: E402  (the same wizard walk as the other tests)
from wd_page import Page  # noqa: E402

OUT = Path("e2e-out")
APP = "/usr/bin/jobs-desktop"
PT = json.loads((HERE.parents[1] / "core" / "jobs_core" / "ui" / "i18n" / "pt-PT.json").read_text("utf-8"))
RESULTS: list[dict] = []
ROUTES = ["", "add", "add/manual", "pipeline", "job/1", "cv", "prep", "sources", "profile", "settings", "import", "ai", "review"]
SIZES = [(1366, 768), (1024, 700), (800, 600)]
# Layout problems a person would see. Text keys shown raw: words like "jobs.add" in the page.
LAYOUT = r"""(keys) => {
  const vis = (e) => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && !e.closest('[hidden], details:not([open]) > :not(summary)'); };
  const name = (e) => (e.getAttribute('aria-label') || e.placeholder || e.id || e.textContent || e.tagName).trim().slice(0, 40);
  const out = [];
  if (document.documentElement.scrollWidth > innerWidth + 1) out.push(`page wider than the window: ${document.documentElement.scrollWidth} > ${innerWidth}`);
  for (const e of document.querySelectorAll('input:not([type=checkbox]):not([type=radio]):not([type=file]):not([type=hidden]):not(.visually-hidden), select, textarea'))
    if (vis(e) && e.getBoundingClientRect().width < 70) out.push(`squeezed box (${Math.round(e.getBoundingClientRect().width)} px): ${name(e)}`);
  const text = document.body.innerText;
  for (const bad of ['undefined', 'NaN', '[object Object]']) if (text.includes(bad)) out.push(`shows "${bad}"`);
  const raw = (text.match(/\b[a-z][a-z_0-9]*\.[a-z_0-9.]+[a-z]\b/g) || []).filter((k) => keys.includes(k));
  if (raw.length) out.push(`raw text keys: ${[...new Set(raw)].slice(0, 5).join(', ')}`);
  return out;
}"""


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


# The same small API helpers as windows_e2e.py (that file needs Playwright; this one doesn't).
def api(page, path: str, body=None, method: str | None = None) -> dict:
    return page.evaluate("""async ([path, body, method]) => {
      const r = await fetch('/api/' + path, {method: method || (body === null ? 'GET' : 'POST'),
        headers: {'Content-Type': 'application/json', 'X-Jobs-Token': sessionStorage.getItem('jobsToken') || ''},
        body: body === null ? undefined : JSON.stringify(body)});
      let data = null; try { data = await r.json(); } catch (e) {}
      return {status: r.status, data};
    }""", [path, body, method])


def ok(r: dict, what: str) -> dict:
    if r["status"] >= 400:
        raise RuntimeError(f"{what}: HTTP {r['status']} {r['data']}")
    return r["data"]


def go(page, base: str, route: str) -> None:
    """Opens a page of the app as after unlocking (skips the start-up animation)."""
    page.evaluate("sessionStorage.setItem('jobsBooted', '1')")
    page.goto(base + "#/" + route)
    page.reload()
    page.wait_for_timeout(2500)


def cores() -> list[str]:
    out = subprocess.run(["pgrep", "-a", "-f", "jobs-core"], capture_output=True, text=True).stdout
    return [line for line in out.splitlines() if "pgrep" not in line]


def main() -> int:
    folder, jfk = Path(sys.argv[1]), Path(sys.argv[2])
    OUT.mkdir(exist_ok=True)
    deb = next(folder.rglob("*.deb"))
    subprocess.run([*(["sudo"] if os.geteuid() else []), "apt-get", "install", "-y", "-qq", str(deb.resolve())], check=True, timeout=600)
    print("Installed:", deb.name, flush=True)
    home = Path(tempfile.mkdtemp(prefix="jobs-home-"))  # a fresh user: setup starts at step 1
    env = dict(os.environ, HOME=str(home), XDG_DATA_HOME=str(home / ".local/share"), XDG_CONFIG_HOME=str(home / ".config"))
    xvfb = None
    if not env.get("DISPLAY"):
        xvfb = subprocess.Popen(["Xvfb", ":99", "-screen", "0", "1920x1080x24"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        env["DISPLAY"] = ":99"
        time.sleep(1)
    driver_bin = shutil.which("tauri-driver") or str(Path.home() / ".cargo/bin/tauri-driver")
    td = subprocess.Popen([driver_bin, "--port", "4444", "--native-driver", shutil.which("WebKitWebDriver") or "/usr/bin/WebKitWebDriver"],
                          env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(2)
    state: dict = {}
    shot = lambda page, n: page.screenshot(str(OUT / f"{n}.png"))

    @check("Installed: program, core, app-menu entry and icon")
    def _():
        desktop = Path("/usr/share/applications/JOBS.desktop")
        entry = desktop.read_text("utf-8")
        exec_line = next(line for line in entry.splitlines() if line.startswith("Exec="))
        icon = next(line for line in entry.splitlines() if line.startswith("Icon=")).split("=", 1)[1]
        icons = list(Path("/usr/share/icons/hicolor").glob(f"*/apps/{icon}.png"))
        if not icons or not Path("/usr/bin/jobs-core").exists():
            raise RuntimeError(f"icon files: {icons}; core: {Path('/usr/bin/jobs-core').exists()}")
        return f"{exec_line}; Icon={icon} ({len(icons)} sizes)"

    @check("App starts: window and core")
    def _():
        o = ArgOptions()
        o.set_capability("browserName", "wry")
        o.set_capability("tauri:options", {"application": APP})
        page = Page(webdriver.Remote("http://127.0.0.1:4444", options=o))
        page.wait_for_function("() => document.querySelector('#wstep')", timeout=90000)
        state.update(page=page, base=page.evaluate("location.origin") + "/")
        shot(page, "01-first-screen")
        return f"core page at {state['base']}; jobs-core running: {bool(cores())}; title: {page.evaluate('document.title')}"

    page = state.get("page")
    if page is None:
        td.terminate()
        json.dump(RESULTS, open(OUT / "results.json", "w"), indent=1)
        return 1
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)[:200]))

    @check("Setup wizard in the window: every step from a fresh start, Back keeps choices")
    def _():
        passed = walk_wizard(page, log=lambda line: print("  " + line, flush=True))
        shot(page, "02-after-wizard")
        return f"{len(passed) - 1} steps, finished"

    @check("Main tasks through the screens (checked in the saved data)")
    def _():
        base, btn = state["base"], lambda key: page.get_by_role("button", name=EN[key], exact=True)
        go(page, base, "add/manual")
        page.get_by_label(EN["jobs.role"], exact=True).fill("Técnico de manutenção")
        page.get_by_label(EN["jobs.company"], exact=True).fill("Continental")
        page.locator("input[placeholder='dd/mm/yyyy']").first.fill("25/12/2026")
        btn("add.to_pipeline").click()
        page.wait_for_timeout(2000)
        job = next(a for a in ok(api(page, "applications"), "list") if a["company"] == "Continental")
        if job["deadline"] != "2026-12-25":
            raise RuntimeError(f"deadline saved as {job['deadline']}")
        go(page, base, f"job/{job['id']}")
        btn("jobs.move.applied").click()
        page.wait_for_timeout(1500)
        btn("jobs.close").click()
        page.wait_for_timeout(800)
        dlg = page.locator("dialog[open]")
        if dlg.locator("input[type=radio]").count():
            dlg.locator("input[type=radio]").first.check()
        dlg.locator("button.btn-primary").last.click()
        page.wait_for_timeout(1500)
        stage = ok(api(page, f"applications/{job['id']}"), "job")["stage"]
        if stage != "closed":
            raise RuntimeError(f"after I applied + Close: {stage}")
        go(page, base, "profile")
        boxes = page.locator(".salary input")
        boxes.nth(0).fill("1800")
        boxes.nth(1).fill("2400")
        btn("common.save").first.click()
        page.wait_for_timeout(1500)
        go(page, base, "profile")
        kept = [page.locator(".salary input").nth(i).input_value() for i in range(2)]
        if kept != ["1800", "2400"]:
            raise RuntimeError(f"salary after reload: {kept}")
        go(page, base, "import")
        page.locator("textarea").first.fill("Company;Role;Status;Applied\nAcme Lda;Receptionist;Applied;03/11/2026")
        btn("import.use_paste").click()
        page.wait_for_timeout(1500)
        page.get_by_role("button", name="Import 1", exact=False).first.click()
        page.wait_for_timeout(2000)
        if not any(a["company"] == "Acme Lda" for a in ok(api(page, "applications"), "list")):
            raise RuntimeError("the CSV row wasn't imported")
        if errors:
            raise RuntimeError(f"page errors: {errors}")
        return "job by hand (dd/mm date) -> applied -> closed; salary kept; CSV row imported"

    @check("Every page, English and Portuguese, 3 window sizes: no errors, nothing squeezed or too wide")
    def _():
        problems = {}
        for lang in ("en", "pt-PT"):
            ok(api(page, "prefs", {"language": lang}, "PUT"), "language")  # as the Settings page does
            for w, h in SIZES:
                page.set_viewport_size({"width": w, "height": h})
                for route in ROUTES:
                    errors.clear()
                    page.api_failures.clear()
                    go(page, state["base"], route)
                    found = page.evaluate(LAYOUT, [k for k in EN if k != "settings.yml"]) + errors + page.api_failures
                    for p in found:
                        problems.setdefault(f"{route or 'home'}: {p}", []).append(f"{lang}@{w}")
                    if w == 1366:
                        shot(page, f"10-{lang}-{(route or 'home').replace('/', '_')}")
        page.set_viewport_size({"width": 1366, "height": 768})
        if problems:
            raise RuntimeError("; ".join(f"{k} ({', '.join(v[:3])})" for k, v in list(problems.items())[:8]))
        return f"{len(ROUTES)} pages x 2 languages x {len(SIZES)} sizes: no problems"

    @check("Lock and unlock in the window")
    def _():
        go(page, state["base"], "")
        page.get_by_role("button", name=PT["nav.lock"] if page.evaluate("document.documentElement.lang") == "pt-PT" else EN["nav.lock"],
                         exact=True).click()
        page.wait_for_timeout(1500)
        if ok(api(page, "status"), "status")["unlocked"]:
            raise RuntimeError("still unlocked after Lock")
        box = page.locator("input[type=password]").first
        box.fill(PASSWORD)
        box.press("Enter")
        page.wait_for_function("() => document.querySelector('nav')", timeout=30000)
        if not ok(api(page, "status"), "status")["unlocked"]:
            raise RuntimeError("not unlocked")
        return "locked with the button, unlocked with the password"

    @check("Local AI engine on Linux: download, unpack, graphics card check")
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

    @check("Speech engine on Linux: model download and a real recording to text (English answer, Portuguese app)")
    def _():
        # The app is in Portuguese here (the page check ends in pt-PT) and the recording is English: it
        # must stay English. Forcing the app's language once turned it into a made-up Portuguese text.
        ok(api(page, "prefs", {"language": "pt-PT"}, "PUT"), "language")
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

    @check("Closing the window stops the core")
    def _():
        page.close()
        end = time.time() + 30
        while time.time() < end and cores():
            time.sleep(1)
        if cores():
            raise RuntimeError(f"still running: {cores()}")
        return "nothing left running"

    td.terminate()
    if xvfb:
        xvfb.terminate()
    json.dump(RESULTS, open(OUT / "results.json", "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    return 0 if all(r["ok"] for r in RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
