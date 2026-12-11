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
# Added after examples/safemode.py shipped, so they go after the bytes it
# knows about instead of moving them.
AT_CURRENT_DETAIL = AT_SAFE_TEXT + SAFE_TEXT_MAX
AT_PREVIOUS_DETAIL = AT_CURRENT_DETAIL + 1
SIZE = AT_PREVIOUS_DETAIL + 1

# detail byte when a step has nothing more to say
NO_DETAIL = 255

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
DIAG_PRINT = 12
DIAG_TIME = 13
DIAG_ADDRESS = 14
DIAG_DISPLAY = 15
DIAG_JSON = 16
GC = 17
BUTTONS = 18
SIDE_EFFECT = 19
BACKGROUND = 20
ALWAYS_LOOP = 21
INTERRUPT_SHOW = 22
INTERRUPT_LOOP = 23
IP_SCREEN = 24
ROTATION = 25
COMPOSED = 26
MODULE_LOOP = 27
MODULE_SHOW = 28
DISPLAY_MASK = 29
DISPLAY_REFRESH = 30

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
    "diag_print",
    "diag_time",
    "diag_address",
    "diag_display",
    "diag_json",
    "gc",
    "buttons",
    "side_effect",
    "background",
    "always_loop",
    "interrupt_show",
    "interrupt_loop",
    "ip_screen",
    "rotation",
    "composed",
    "module_loop",
    "module_show",
    "display_mask",
    "display_refresh",
)

# steps whose detail byte is a module's place in the registry
MODULE_STEPS = (
    SIDE_EFFECT,
    BACKGROUND,
    ALWAYS_LOOP,
    INTERRUPT_SHOW,
    INTERRUPT_LOOP,
    MODULE_LOOP,
    MODULE_SHOW,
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
        _memory[AT_PREVIOUS_DETAIL] = _memory[AT_CURRENT_DETAIL]
        pending = _memory[AT_SAFE_STATE] == SAFE_PENDING
        _memory[AT_SAFE_STATE] = SAFE_REPORTED if pending else SAFE_NONE

    _memory[AT_CURRENT] = APP
    _memory[AT_CURRENT_DETAIL] = NO_DETAIL


def mark(step: int, detail: int = NO_DETAIL) -> None:
    """
    Record *step* as what the sign is about to do. *detail* is one byte
    saying which: a module's registry index, or a rotation entry's position.
    """
    _memory[AT_CURRENT] = step
    _memory[AT_CURRENT_DETAIL] = detail


def current():
    """The step being recorded now and its detail, to pass back to :func:`mark`."""
    return _memory[AT_CURRENT], _memory[AT_CURRENT_DETAIL]


def previous() -> str:
    """Name of the step in progress when the last run ended."""
    step = _memory[AT_PREVIOUS]
    if step < len(NAMES):
        return NAMES[step]
    return NAMES[UNKNOWN]


def describe(module_names=()) -> str:
    """
    :func:`previous` with its detail, e.g. ``module_loop:clock`` or
    ``composed:3`` (the rotation entry). *module_names* are the registered
    modules' names in registry order; a module was recorded by its place in
    that order, so the name is only right if the order matches last run's.
    """
    name = previous()
    step = _memory[AT_PREVIOUS]
    detail = _memory[AT_PREVIOUS_DETAIL]
    if detail == NO_DETAIL:
        return name
    if step in MODULE_STEPS:
        if detail < len(module_names):
            return f"{name}:{module_names[detail]}"
        return f"{name}:{detail}"
    if step == COMPOSED:
        return f"{name}:{detail}"
    return name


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
