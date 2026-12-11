# SPDX-License-Identifier: AGPL-3.0-or-later
"""Walks the setup wizard in a real browser window, the way a person does: from step 1 to
"Finish setup", pressing the buttons on the screen (no shortcuts through the API).

Used by tests/test_wizard_ui.py (Linux, every push) and by desktop/tests/windows_e2e.py (the
installed Windows app). Each step must show the next one; on steps that keep choices, the
walk goes Back once and checks the choice is still there. Any error in the page fails it.
"""

from __future__ import annotations

import json
from pathlib import Path

PASSWORD = "correct horse battery staple"
EN = json.loads((Path(__file__).resolve().parents[1] / "jobs_core" / "ui" / "i18n" / "en.json").read_text("utf-8"))
STEP_COUNT = 11


def walk_wizard(page, log=print) -> list[str]:
    """Runs the whole wizard on `page` (showing step 1). Returns the steps passed; raises on the first failure."""
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    passed: list[str] = []

    def heading() -> str:
        return page.locator("#wstep").inner_text(timeout=20_000)

    def press(key: str) -> None:
        page.get_by_role("button", name=EN[key], exact=True).last.click(timeout=20_000)

    def expect(n: int, after: str) -> None:
        try:
            page.wait_for_function("(n) => document.querySelector('#wstep')?.textContent.startsWith(n + '. ')",
                                   arg=n, timeout=20_000)
        except Exception:  # noqa: BLE001  (say which button failed, and why if the page knows)
            raise AssertionError(f"{after}: still on {heading()!r}; page errors: {errors or 'none'}") from None
        if errors:
            raise AssertionError(f"{after}: page errors: {errors}")
        passed.append(heading())
        log(f"ok {after} -> {passed[-1]}")

    def step(key: str, n: int) -> None:
        before = heading()
        press(key)
        expect(n, f"{EN[key]!r} on {before!r}")

    def back_keeps(n: int, locator: str) -> None:
        """Next, then Back: the choice made on step n must still be there."""
        step("common.next", n + 1)
        step("common.back", n)
        if not page.locator(locator).first.is_checked():
            raise AssertionError(f"step {n}: the choice was lost after Back")

    expect(1, "start")
    page.select_option("#lang", "en")               # the walk reads the English texts
    page.wait_for_timeout(500)
    step("common.next", 2)

    # 2. Login: password mode with a recovery key (the defaults), then the recovery key screen.
    boxes = page.locator(".wizard-body input[type=password]")
    boxes.nth(0).fill(PASSWORD)
    boxes.nth(1).fill(PASSWORD)
    press("common.continue")
    for _ in range(30):                             # recovery key: tick "I saved it", continue
        page.wait_for_timeout(1000)
        if heading().startswith("3. "):
            break
        for box in page.locator(".wizard-body input[type=checkbox]:visible").all():
            if not box.is_checked():
                box.check()
        # On a slow machine the login is still being made (its button busy): wait, don't click it.
        button = page.locator(".wizard-body button.btn-primary:visible").last
        if button.count() and button.is_enabled():
            button.click()
    expect(3, "login")

    page.locator(".preset-card input[value=max_privacy]").check()
    back_keeps(3, ".preset-card input[value=max_privacy]")
    step("common.next", 4)                          # 3 -> 4 (AI: any choice, including none)
    step("common.next", 5)
    step("common.skip_for_now", 6)                  # email
    step("common.skip_for_now", 7)                  # web search
    step("common.skip_for_now", 8)                  # notifications

    # 8. Profile: the fields setup can't skip.
    page.wait_for_selector(".profile-form input", timeout=20_000)
    ids = page.evaluate("Object.fromEntries([...document.querySelectorAll('.profile-form label')]"
                        ".map(l => [l.textContent.trim(), l.htmlFor]))")
    for key, value in [("name", "Ana Teste"), ("region", "Braga"), ("target_titles", "Técnica de apoio"),
                       ("skills", "Excel, atendimento")]:
        label = next(text for text in ids if text.startswith(EN[f"profile.{key}"]))
        page.locator(f"[id='{ids[label]}']").fill(value)
    step("common.next", 9)

    page.locator(".dealbreakers input[type=checkbox]").first.check()
    back_keeps(9, ".dealbreakers input[type=checkbox]")
    step("common.next", 10)
    step("common.next", 11)                         # CV: skippable
    before = heading()
    press("wizard.finish")
    try:
        page.wait_for_function("() => !document.querySelector('#wstep')", timeout=20_000)
    except Exception:  # noqa: BLE001
        raise AssertionError(f"'Finish setup' on {before!r}: wizard still showing; page errors: {errors or 'none'}") from None
    if errors:
        raise AssertionError(f"after finishing: page errors: {errors}")
    passed.append("finished")
    return passed
