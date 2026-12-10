# SPDX-FileCopyrightText: 2026 John Romkey
#
# SPDX-License-Identifier: MIT

"""
give-me-a-sign/breadcrumb - what the sign was doing when it last reset
======================================================================

A watchdog reset or a core crash happens inside CircuitPython itself, so
Python never gets to print or raise. The only way to learn which call hung is
to have written it down beforehand, somewhere that outlives the reset.

``alarm.sleep_memory`` is that place: it keeps its contents across software
resets, watchdog resets and core panics, and loses them when power is removed
or after a brown-out reset.

:func:`mark` records the step about to run. On the next boot :func:`previous`
names the step that was in progress when the last run ended.

The same memory carries the safe-mode reason. ``code.py`` does not run in safe
mode and the reason is gone once the sign leaves it, so ``safemode.py`` (see
``examples/safemode.py``) writes it here before resetting.

* Author: John Romkey
"""

import supervisor

try:
    import alarm

    _BOARD_MEMORY = alarm.sleep_memory
except (ImportError, AttributeError, NotImplementedError):
    _BOARD_MEMORY = None

# Memory layout. examples/safemode.py cannot rely on this package being
# importable in safe mode, so it repeats these offsets; keep them in step.
MAGIC = b"GS"
AT_CURRENT = 2
AT_PREVIOUS = 3
AT_SAFE_STATE = 4
AT_SAFE_LENGTH = 5
AT_SAFE_TEXT = 6
SAFE_TEXT_MAX = 32
SIZE = AT_SAFE_TEXT + SAFE_TEXT_MAX

SAFE_NONE = 0
# written by safemode.py, not yet seen by a normal boot
SAFE_PENDING = 1
# belongs to the boot now running
SAFE_REPORTED = 2

# Steps. UNKNOWN is zero so that memory cleared by a power loss reads as
# "nothing recorded" rather than as a real step.
UNKNOWN = 0
APP = 1
RESTART = 2
WIFI_CONNECT = 3
NTP = 4
HA_LOOP = 5
STATVFS = 6
MEM_FREE = 7
AP_INFO = 8
DIAG_PUBLISH = 9
TIME_PUBLISH = 10
MQTT_LOOP = 11

NAMES = (
    "unknown",
    "app",
    "restart",
    "wifi_connect",
    "ntp",
    "ha_loop",
    "statvfs",
    "mem_free",
    "ap_info",
    "diag_publish",
    "time_publish",
    "mqtt_loop",
)

_memory = bytearray(SIZE)


def _is_fresh_boot() -> bool:
    """False after a soft reload, which leaves the last reset's record valid."""
    runtime = getattr(supervisor, "runtime", None)
    reasons = getattr(supervisor, "RunReason", None)
    if runtime is None or reasons is None:
        return True
    return runtime.run_reason == reasons.STARTUP


def attach(memory, fresh: bool) -> None:
    """
    Use *memory* as the record and roll it over for this run.

    On a *fresh* boot the step left behind by the last run becomes the
    previous step, and a safe-mode reason waiting to be reported becomes this
    boot's. A soft reload keeps both, the same way ``reset_reason`` does.
    """
    global _memory  # pylint: disable=global-statement
    if memory is None or len(memory) < SIZE:
        memory = bytearray(SIZE)
    _memory = memory

    if bytes(_memory[0 : len(MAGIC)]) != MAGIC:
        _memory[0:SIZE] = bytes(SIZE)
        _memory[0 : len(MAGIC)] = MAGIC
    elif fresh:
        _memory[AT_PREVIOUS] = _memory[AT_CURRENT]
        pending = _memory[AT_SAFE_STATE] == SAFE_PENDING
        _memory[AT_SAFE_STATE] = SAFE_REPORTED if pending else SAFE_NONE

    _memory[AT_CURRENT] = APP


def mark(step: int) -> None:
    """Record *step* as what the sign is about to do."""
    _memory[AT_CURRENT] = step


def previous() -> str:
    """Name of the step in progress when the last run ended."""
    step = _memory[AT_PREVIOUS]
    if step < len(NAMES):
        return NAMES[step]
    return NAMES[UNKNOWN]


def safe_mode_reason() -> str:
    """
    Why the sign was in safe mode just before this boot, ``NONE`` if it was
    not. Only known when ``safemode.py`` is installed to record it.
    """
    if _memory[AT_SAFE_STATE] != SAFE_REPORTED:
        return "NONE"
    length = min(_memory[AT_SAFE_LENGTH], SAFE_TEXT_MAX)
    text = bytes(_memory[AT_SAFE_TEXT : AT_SAFE_TEXT + length])
    try:
        return str(text, "ascii") or "unknown"
    except (UnicodeError, ValueError):
        return "unknown"


attach(_BOARD_MEMORY, _is_fresh_boot())
