# SPDX-License-Identifier: AGPL-3.0-or-later
"""The setup wizard in a real browser, from a fresh install to "Finish setup" (see ui_walk.py).

Needs Playwright and its Chromium (`pip install playwright`, `python -m playwright install chromium`);
CI installs them on Linux. Without them the test is skipped. JOBS_TEST_CHROME=<path> uses another
Chrome/Chromium instead of Playwright's own.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from ui_walk import STEP_COUNT, walk_wizard

sync_api = pytest.importorskip("playwright.sync_api")


@pytest.fixture
def core(tmp_path):
    """A core with an empty data folder, as on a fresh install."""
    token = "wizard-walk-token"
    env = {**os.environ, "JOBS_DATA_DIR": str(tmp_path), "JOBS_LAUNCH_TOKEN": token}
    proc = subprocess.Popen([sys.executable, "-m", "jobs_core"], env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, text=True)
    try:
        port = json.loads(proc.stdout.readline())["port"]
        yield f"http://127.0.0.1:{port}/#token={token}"
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def test_setup_wizard_every_step(core):
    with sync_api.sync_playwright() as p:
        try:
            browser = p.chromium.launch(executable_path=os.environ.get("JOBS_TEST_CHROME") or None)
        except Exception as exc:  # noqa: BLE001  (no browser on this machine)
            pytest.skip(f"no browser for Playwright: {str(exc).splitlines()[0]}")
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            page.goto(core)
            passed = walk_wizard(page)
        finally:
            browser.close()
    assert passed[-1] == "finished"
    assert len({h.split(".")[0] for h in passed[:-1]}) == STEP_COUNT
