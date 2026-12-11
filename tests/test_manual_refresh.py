# SPDX-FileCopyrightText: 2026 John Romkey
#
# SPDX-License-Identifier: MIT

"""Unit tests for the DISPLAY_MANUAL_REFRESH display mode."""

import sys
from unittest import mock

import pytest

from give_me_a_sign import breadcrumb

# Hardware modules sign.py imports that have no host stub. Installed only if
# missing, before the import, so other tests' stubs win.
for _name in (
    "digitalio",
    "rtc",
    "wifi",
    "socketpool",
    "adafruit_ntp",
    "adafruit_display_text.bitmap_label",
):
    sys.modules.setdefault(_name, mock.MagicMock())

from give_me_a_sign import sign  # pylint: disable=wrong-import-position


class _Display:
    def __init__(self):
        self.auto_refresh = True
        self.root_group = None
        self.width = 64
        self.height = 32
        self.refreshes = 0

    def refresh(self):
        self.refreshes += 1


def _app(monkeypatch, manual):
    monkeypatch.setenv("DISPLAY_MANUAL_REFRESH", "1" if manual else "0")
    monkeypatch.setattr(sign, "Platform", mock.MagicMock())
    monkeypatch.setattr(sign.GiveMeASign, "_setup_buttons", lambda self: None)
    monkeypatch.setattr(sign.GiveMeASign, "_setup_rtc", lambda self: None)
    monkeypatch.setattr(sign, "load_config", lambda logger: {"rotation": []})
    return sign.GiveMeASign(_Display())


@pytest.fixture(name="clock")
def _clock(monkeypatch):
    now = [10_000_000_000]
    monkeypatch.setattr(sign.time, "monotonic_ns", lambda: now[0])
    return now


@pytest.fixture(name="memory")
def _memory():
    original = breadcrumb._memory
    breadcrumb.attach(bytearray(64), fresh=True)
    yield
    breadcrumb._memory = original


def test_auto_refresh_is_left_alone_by_default(monkeypatch):
    app = _app(monkeypatch, manual=False)
    assert app.display.auto_refresh is True
    assert app.display_refresh_mode == "auto"

    app.refresh_display(force=True)
    assert app.display.refreshes == 0


def test_manual_mode_turns_auto_refresh_off(monkeypatch):
    app = _app(monkeypatch, manual=True)
    assert app.display.auto_refresh is False
    assert app.display_refresh_mode == "manual"


def test_manual_refresh_is_paced(monkeypatch, clock, memory):
    app = _app(monkeypatch, manual=True)

    app.refresh_display()
    app.refresh_display()
    assert app.display.refreshes == 1

    clock[0] += sign.MANUAL_REFRESH_INTERVAL_NS
    app.refresh_display()
    assert app.display.refreshes == 2


def test_forced_refresh_ignores_the_pace(monkeypatch, clock, memory):
    app = _app(monkeypatch, manual=True)
    app.refresh_display()
    app.refresh_display(force=True)
    assert app.display.refreshes == 2


def test_showing_a_screen_draws_it_at_once(monkeypatch, clock, memory):
    app = _app(monkeypatch, manual=True)
    app.refresh_display()

    # e.g. the startup splash, shown just before a blocking WiFi connect
    app.show_group(object())
    assert app.display.refreshes == 2


def test_refresh_keeps_the_callers_step_on_record(monkeypatch, clock, memory):
    app = _app(monkeypatch, manual=True)
    breadcrumb.mark(breadcrumb.MODULE_SHOW, 2)

    app.refresh_display(force=True)
    assert breadcrumb.current() == (breadcrumb.MODULE_SHOW, 2)


def test_a_hang_inside_refresh_is_named(monkeypatch, clock, memory):
    app = _app(monkeypatch, manual=True)

    def hang():
        # the watchdog would reset here; look at what was recorded
        assert breadcrumb.current()[0] == breadcrumb.DISPLAY_REFRESH

    app.display.refresh = hang
    app.refresh_display(force=True)
