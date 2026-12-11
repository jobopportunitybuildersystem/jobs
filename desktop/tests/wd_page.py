# SPDX-License-Identifier: AGPL-3.0-or-later
"""A small Playwright-like page on top of WebDriver (Selenium), so the checks written for Playwright
(core/tests/ui_walk.py, the API helpers in windows_e2e.py) also drive WebKitGTK: the engine of the
Linux app's window, which Playwright can't reach. Only what those checks use is here.

Page errors and failed /api/ calls are collected inside the page (WebDriver has no events for them):
see WATCH. They are read after each action and handed to the page.on("pageerror") callback.
"""

from __future__ import annotations

import json
import re
import time

from selenium.common.exceptions import JavascriptException, StaleElementReferenceException, WebDriverException
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support.select import Select

# Runs in the page after every load: keeps page errors and failed /api/ calls for the test to read.
WATCH = """
if (!window.__jobsWatch) {
  window.__jobsWatch = true; window.__jobsErrs = []; window.__jobsBad = [];
  addEventListener('error', (e) => window.__jobsErrs.push(String(e.message || e.error)));
  addEventListener('unhandledrejection', (e) => window.__jobsErrs.push('unhandled: ' + String(e.reason && (e.reason.stack || e.reason))));
  const f = window.fetch;
  window.fetch = async (...a) => { const r = await f(...a);
    try { const u = String(a[0].url || a[0]); if (u.includes('/api/') && r.status >= 400)
      window.__jobsBad.push(((a[1] && a[1].method) || 'GET') + ' ' + u.split('/api/')[1] + ' -> ' + r.status); } catch (e) {}
    return r; };
}"""

VISIBLE = "const r = e.getBoundingClientRect(), s = getComputedStyle(e); return r.width > 0 && r.height > 0 && s.visibility !== 'hidden';"


class Locator:
    def __init__(self, page: "Page", find, pick=None, desc=""):
        self.page, self._find, self._pick, self.desc = page, find, pick, desc

    # -- choosing elements -------------------------------------------------------------------
    def _all(self) -> list:
        els = self._find()
        return [els[self._pick]] if self._pick is not None and -len(els) <= self._pick < len(els) else ([] if self._pick is not None else els)

    def _one(self, timeout: float = 20):
        end = time.time() + timeout
        while True:
            try:
                els = self._all()
                if els:
                    return els[0]
            except (StaleElementReferenceException, WebDriverException):
                pass
            if time.time() > end:
                raise TimeoutError(f"not found: {self.desc}")
            time.sleep(0.2)

    def nth(self, i: int) -> "Locator":
        return Locator(self.page, self._find, i, f"{self.desc}[{i}]")

    @property
    def first(self) -> "Locator":
        return self.nth(0)

    @property
    def last(self) -> "Locator":
        return self.nth(-1)

    def all(self) -> list["Locator"]:
        return [self.nth(i) for i in range(len(self._find()))]

    def count(self) -> int:
        return len(self._all())

    def filter(self, has_text: str | re.Pattern = "") -> "Locator":
        find = self._find
        test = (lambda s: bool(has_text.search(s))) if isinstance(has_text, re.Pattern) else (lambda s: has_text in s)
        return Locator(self.page, lambda: [e for e in find() if test(e.text)], None, f"{self.desc} with {has_text!r}")

    def locator(self, css: str) -> "Locator":
        parent = self
        css, visible = _css(css)
        return Locator(self.page, lambda: [e for p in parent._all() for e in p.find_elements(By.CSS_SELECTOR, css)
                                           if not visible or self.page._visible(e)], None, f"{self.desc} {css}")

    def get_by_role(self, role: str, name: str = "", exact: bool = False) -> "Locator":
        parent = self
        return Locator(self.page, lambda: [e for p in parent._all() for e in _buttons(self.page, p, name, exact)], None, f"button {name!r}")

    def get_by_label(self, text: str, exact: bool = False) -> "Locator":
        return self.page.get_by_label(text, exact, within=self)

    # -- actions -----------------------------------------------------------------------------
    def click(self, timeout: float = 20000) -> None:
        e = self._one(timeout / 1000)
        self.page.driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", e)
        try:
            e.click()
        except WebDriverException:
            self.page.driver.execute_script("arguments[0].click();", e)
        self.page._drain()

    def fill(self, value: str) -> None:
        e = self._one()
        # Typing would also work, but setting the value + an input event is what the app listens to.
        self.page.driver.execute_script(
            "const e = arguments[0]; e.focus(); e.value = arguments[1];"
            "e.dispatchEvent(new Event('input', {bubbles: true})); e.dispatchEvent(new Event('change', {bubbles: true}));", e, value)

    def press(self, key: str) -> None:
        self._one().send_keys({"Enter": Keys.ENTER, "Escape": Keys.ESCAPE, "Tab": Keys.TAB}.get(key, key))
        self.page._drain()

    def check(self) -> None:
        e = self._one()
        if not e.is_selected():
            self.page.driver.execute_script("arguments[0].click();", e)

    def is_checked(self) -> bool:
        return self._one().is_selected()

    def is_enabled(self) -> bool:
        return self._one().is_enabled()

    def inner_text(self, timeout: float = 20000) -> str:
        return self.page.driver.execute_script("return arguments[0].innerText;", self._one(timeout / 1000))

    def input_value(self) -> str:
        return self._one().get_attribute("value") or ""

    def evaluate(self, js: str):
        return self.page.driver.execute_script(f"return ({js})(arguments[0]);", self._one())

    def select_option(self, value=None, index: int | None = None) -> None:
        sel = Select(self._one())
        sel.select_by_index(index) if index is not None else sel.select_by_value(value)
        self.page.driver.execute_script("arguments[0].dispatchEvent(new Event('change', {bubbles: true}));", self._one())

    def set_input_files(self, path: str) -> None:
        self._one().send_keys(path)
        self.page._drain()

    def screenshot(self, path: str) -> None:
        self._one().screenshot(path)


def _css(css: str) -> tuple[str, bool]:
    """Playwright's ':visible' isn't CSS: it is removed here and checked separately."""
    return css.replace(":visible", ""), ":visible" in css


def _buttons(page: "Page", root, name: str, exact: bool) -> list:
    els = root.find_elements(By.CSS_SELECTOR, "button, [role=button], input[type=submit], input[type=button]")
    out = []
    for e in els:
        label = (e.get_attribute("aria-label") or e.text or e.get_attribute("value") or "").strip()
        if (label == name if exact else name.lower() in label.lower()) and page._visible(e):
            out.append(e)
    return out


class Keyboard:
    def __init__(self, page: "Page"):
        self.page = page

    def press(self, key: str) -> None:
        self.page.driver.switch_to.active_element.send_keys({"Escape": Keys.ESCAPE, "Enter": Keys.ENTER}.get(key, key))


class Page:
    """The Playwright Page methods the checks use, on a Selenium driver."""

    def __init__(self, driver):
        self.driver = driver
        self.keyboard = Keyboard(self)
        self._listeners: dict[str, list] = {"pageerror": []}
        self.api_failures: list[str] = []

    # -- page errors -------------------------------------------------------------------------
    def on(self, event: str, fn) -> None:
        self._listeners.setdefault(event, []).append(fn)

    def _watch(self) -> None:
        try:
            self.driver.execute_script(WATCH)
        except WebDriverException:
            pass

    def _drain(self) -> None:
        try:
            errs, bad = self.driver.execute_script(
                "const e = window.__jobsErrs || [], b = window.__jobsBad || []; window.__jobsErrs = []; window.__jobsBad = []; return [e, b];")
        except WebDriverException:
            return
        self._watch()
        self.api_failures += bad
        for err in errs:
            for fn in self._listeners["pageerror"]:
                fn(err)

    def _visible(self, e) -> bool:
        try:
            return bool(self.driver.execute_script(f"const e = arguments[0]; {VISIBLE}", e))
        except WebDriverException:
            return False

    # -- navigation --------------------------------------------------------------------------
    def goto(self, url: str) -> None:
        self.driver.get(url)
        self._watch()

    def reload(self) -> None:
        self.driver.refresh()
        time.sleep(0.5)
        self._watch()

    @property
    def url(self) -> str:
        return self.driver.current_url

    # -- finding -----------------------------------------------------------------------------
    def locator(self, css: str) -> Locator:
        css, visible = _css(css)
        return Locator(self, lambda: [e for e in self.driver.find_elements(By.CSS_SELECTOR, css) if not visible or self._visible(e)],
                       None, css)

    def get_by_role(self, role: str, name: str = "", exact: bool = False) -> Locator:
        if role != "button":
            raise NotImplementedError(role)
        return Locator(self, lambda: _buttons(self, self.driver, name, exact), None, f"button {name!r}")

    def get_by_label(self, text: str, exact: bool = False, within: Locator | None = None) -> Locator:
        def find():
            roots = within._all() if within else [self.driver]
            out = []
            for root in roots:
                for lab in root.find_elements(By.CSS_SELECTOR, "label"):
                    t = lab.text.strip()
                    if (t == text if exact else text.lower() in t.lower()) and lab.get_attribute("for"):
                        out += self.driver.find_elements(By.ID, lab.get_attribute("for"))
                out += [e for e in root.find_elements(By.CSS_SELECTOR, "[aria-label]")
                        if (e.get_attribute("aria-label") == text if exact else text.lower() in e.get_attribute("aria-label").lower())]
            return out
        return Locator(self, find, None, f"label {text!r}")

    def get_by_text(self, text) -> Locator:
        test = (lambda s: bool(text.search(s))) if isinstance(text, re.Pattern) else (lambda s: text in s)
        return Locator(self, lambda: [e for e in self.driver.find_elements(By.CSS_SELECTOR, "body *")
                                      if test(e.text) and not e.find_elements(By.XPATH, "./*")], None, f"text {text!r}")

    # -- waiting and scripts -----------------------------------------------------------------
    def evaluate(self, js: str, arg=None):
        js = js.strip()
        is_fn = js.startswith(("(", "async", "function")) and "=>" in js[:80] or js.startswith(("function", "async function"))
        body = f"Promise.resolve(({js})(arguments[0]))" if is_fn else f"Promise.resolve(({js}))"
        script = ("const done = arguments[arguments.length - 1];"
                  f"{body}.then((v) => done({{ok: v === undefined ? null : v}}), (e) => done({{err: String(e && (e.stack || e))}}));")
        res = self.driver.execute_async_script(script, arg)
        if res and "err" in res:
            raise JavascriptException(res["err"])
        return res["ok"] if res else None

    def wait_for_timeout(self, ms: int) -> None:
        time.sleep(ms / 1000)
        self._drain()

    def wait_for_function(self, js: str, arg=None, timeout: int = 30000) -> None:
        end = time.time() + timeout / 1000
        while time.time() < end:
            try:
                if self.driver.execute_script(f"return !!(({js})(arguments[0]));", arg):
                    self._drain()
                    return
            except WebDriverException:
                pass
            time.sleep(0.25)
        self._drain()
        raise TimeoutError(f"waited {timeout} ms for {js[:80]}")

    def wait_for_selector(self, css: str, timeout: int = 30000) -> None:
        self.locator(css)._one(timeout / 1000)

    def wait_for_load_state(self) -> None:
        time.sleep(0.5)

    def select_option(self, css: str, value: str) -> None:
        self.locator(css).select_option(value)

    def screenshot(self, path: str, full_page: bool = False) -> None:
        self.driver.save_screenshot(path)

    def set_viewport_size(self, size: dict) -> None:
        # The window's outer size; close enough for layout checks (the Tauri window has no browser bars).
        self.driver.set_window_size(size["width"], size["height"])

    def close(self) -> None:
        self.driver.quit()


def dumps(x) -> str:
    return json.dumps(x, ensure_ascii=False)
