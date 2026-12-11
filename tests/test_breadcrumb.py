# SPDX-FileCopyrightText: 2026 John Romkey
#
# SPDX-License-Identifier: MIT

"""Unit tests for the reset breadcrumb and the safe-mode reason record."""

import runpy
import sys
import types
from pathlib import Path

import pytest

from give_me_a_sign import breadcrumb

_SAFEMODE_PY = Path(__file__).resolve().parent.parent / "examples" / "safemode.py"


@pytest.fixture(name="memory")
def _memory():
    """Sleep memory as it is after a power loss; restores the module's own."""
    original = breadcrumb._memory
    yield bytearray(64)
    breadcrumb._memory = original


class _Reset(Exception):
    pass


def _run_safemode_py(monkeypatch, memory, reason="HARD_FAULT"):
    """Run examples/safemode.py against *memory* as CircuitPython would."""

    def reset():
        raise _Reset()

    reasons = types.SimpleNamespace(
        PROGRAMMATIC="supervisor.SafeModeReason.PROGRAMMATIC"
    )
    fakes = {
        "alarm": types.SimpleNamespace(sleep_memory=memory),
        "microcontroller": types.SimpleNamespace(reset=reset),
        "supervisor": types.SimpleNamespace(
            runtime=types.SimpleNamespace(
                safe_mode_reason=f"supervisor.SafeModeReason.{reason}"
            ),
            SafeModeReason=reasons,
        ),
        "time": types.SimpleNamespace(sleep=lambda seconds: None),
    }
    for name, module in fakes.items():
        monkeypatch.setitem(sys.modules, name, module)
    runpy.run_path(str(_SAFEMODE_PY))


def test_power_loss_reads_as_unknown(memory):
    breadcrumb.attach(memory, fresh=True)
    assert breadcrumb.previous() == "unknown"
    assert breadcrumb.safe_mode_reason() == "NONE"


def test_step_in_progress_is_reported_after_reset(memory):
    breadcrumb.attach(memory, fresh=True)
    breadcrumb.mark(breadcrumb.STATVFS)

    # the watchdog fires here; the next boot attaches to the same memory
    breadcrumb.attach(memory, fresh=True)
    assert breadcrumb.previous() == "statvfs"


def test_finished_step_is_not_blamed(memory):
    breadcrumb.attach(memory, fresh=True)
    breadcrumb.mark(breadcrumb.MQTT_LOOP)
    breadcrumb.mark(breadcrumb.APP)

    breadcrumb.attach(memory, fresh=True)
    assert breadcrumb.previous() == "app"


def test_soft_reload_keeps_the_last_resets_record(memory):
    breadcrumb.attach(memory, fresh=True)
    breadcrumb.mark(breadcrumb.AP_INFO)
    breadcrumb.attach(memory, fresh=True)
    breadcrumb.mark(breadcrumb.MQTT_LOOP)

    # an auto-reload is not a reset: reset_reason is unchanged, so this is too
    breadcrumb.attach(memory, fresh=False)
    assert breadcrumb.previous() == "ap_info"


def test_out_of_range_step_reads_as_unknown(memory):
    breadcrumb.attach(memory, fresh=True)
    memory[breadcrumb.AT_CURRENT] = 250
    breadcrumb.attach(memory, fresh=True)
    assert breadcrumb.previous() == "unknown"


def test_every_step_has_a_name():
    steps = [
        value
        for name, value in vars(breadcrumb).items()
        if name.isupper() and isinstance(value, int) and name in _STEP_NAMES
    ]
    assert sorted(steps) == list(range(len(breadcrumb.NAMES)))


_STEP_NAMES = {name.upper() for name in breadcrumb.NAMES}


def test_module_step_names_the_module(memory):
    breadcrumb.attach(memory, fresh=True)
    breadcrumb.mark(breadcrumb.MODULE_LOOP, 1)

    breadcrumb.attach(memory, fresh=True)
    assert breadcrumb.previous() == "module_loop"
    assert breadcrumb.describe(("clock", "weather")) == "module_loop:weather"


def test_module_missing_from_this_boot_falls_back_to_its_index(memory):
    breadcrumb.attach(memory, fresh=True)
    breadcrumb.mark(breadcrumb.BACKGROUND, 7)

    breadcrumb.attach(memory, fresh=True)
    assert breadcrumb.describe(("clock",)) == "background:7"


def test_composed_step_reports_the_rotation_entry(memory):
    breadcrumb.attach(memory, fresh=True)
    breadcrumb.mark(breadcrumb.COMPOSED, 3)

    breadcrumb.attach(memory, fresh=True)
    assert breadcrumb.describe(("clock",)) == "composed:3"


def test_mark_without_detail_clears_the_last_one(memory):
    breadcrumb.attach(memory, fresh=True)
    breadcrumb.mark(breadcrumb.MODULE_LOOP, 1)
    breadcrumb.mark(breadcrumb.GC)

    breadcrumb.attach(memory, fresh=True)
    assert breadcrumb.describe(("clock", "weather")) == "gc"


def test_memory_from_before_details_existed_reads_cleanly(memory):
    # sleep memory written by the first breadcrumb version has zeros where
    # the detail bytes now live; that must not read as "module 0"
    breadcrumb.attach(memory, fresh=True)
    memory[breadcrumb.AT_CURRENT] = breadcrumb.MQTT_LOOP
    memory[breadcrumb.AT_CURRENT_DETAIL] = 0

    breadcrumb.attach(memory, fresh=True)
    assert breadcrumb.describe(("clock",)) == "mqtt_loop"


def test_missing_or_short_memory_falls_back(memory):
    breadcrumb.attach(None, fresh=True)
    breadcrumb.mark(breadcrumb.NTP)
    assert breadcrumb.previous() == "unknown"

    breadcrumb.attach(bytearray(4), fresh=True)
    breadcrumb.mark(breadcrumb.NTP)
    assert breadcrumb.previous() == "unknown"


def test_safemode_py_reason_reaches_the_next_boot(monkeypatch, memory):
    breadcrumb.attach(memory, fresh=True)
    breadcrumb.mark(breadcrumb.MQTT_LOOP)

    with pytest.raises(_Reset):
        _run_safemode_py(monkeypatch, memory, "HARD_FAULT")

    breadcrumb.attach(memory, fresh=True)
    assert breadcrumb.safe_mode_reason() == "HARD_FAULT"
    # safe mode must not disturb what code.py was doing when it faulted
    assert breadcrumb.previous() == "mqtt_loop"


def test_safemode_py_works_on_cleared_memory(monkeypatch, memory):
    # a brown-out clears sleep memory before safemode.py runs
    with pytest.raises(_Reset):
        _run_safemode_py(monkeypatch, memory, "BROWNOUT")

    breadcrumb.attach(memory, fresh=True)
    assert breadcrumb.safe_mode_reason() == "BROWNOUT"


def test_safe_mode_reason_is_reported_for_one_boot_only(monkeypatch, memory):
    with pytest.raises(_Reset):
        _run_safemode_py(monkeypatch, memory, "HARD_FAULT")

    breadcrumb.attach(memory, fresh=True)
    breadcrumb.attach(memory, fresh=False)
    assert breadcrumb.safe_mode_reason() == "HARD_FAULT"

    # an ordinary restart later must not look like another safe-mode exit
    breadcrumb.attach(memory, fresh=True)
    assert breadcrumb.safe_mode_reason() == "NONE"


def test_safemode_py_stays_in_requested_safe_mode(monkeypatch, memory):
    _run_safemode_py(monkeypatch, memory, "PROGRAMMATIC")

    breadcrumb.attach(memory, fresh=True)
    assert breadcrumb.safe_mode_reason() == "PROGRAMMATIC"
