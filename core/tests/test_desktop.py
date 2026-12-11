# SPDX-License-Identifier: AGPL-3.0-or-later
"""App menu entry for AppImage and toolbx installs."""

import sys

import pytest

from jobs_core import desktop

linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux app menus only")


@linux_only
def test_appimage_gets_a_menu_entry_and_icon(tmp_path, monkeypatch):
    image = tmp_path / "My Apps" / "JOBS.AppImage"
    image.parent.mkdir()
    image.write_bytes(b"x")
    monkeypatch.setenv("APPIMAGE", str(image))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    assert desktop.status() == {"available": True, "installed": False}
    assert desktop.install()["installed"]
    entry = (tmp_path / "share" / "applications" / f"{desktop.APP_ID}.desktop").read_text()
    assert f'Exec="{image}"' in entry and "Name=J.O.B.S." in entry
    icon = tmp_path / "share" / "icons" / "hicolor" / "256x256" / "apps" / f"{desktop.APP_ID}.png"
    assert icon.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n" and f"Icon={icon}" in entry
    assert desktop.remove() == {"available": True, "installed": False} and not icon.exists()


@linux_only
def test_toolbx_and_normal_installs(tmp_path, monkeypatch):
    monkeypatch.delenv("APPIMAGE", raising=False)
    assert desktop.launcher(tmp_path) is None  # normal install: the package already did it
    (tmp_path / ".toolboxenv").write_text("")
    (tmp_path / ".containerenv").write_text('engine="podman"\nname="fedora-toolbox-41"\n')
    assert desktop.launcher(tmp_path) == 'toolbox run -c "fedora-toolbox-41" jobs-desktop'


def test_quoting_follows_the_desktop_entry_spec():
    assert desktop._quote('/a b/$x"y') == '"/a b/\\$x\\"y"'
