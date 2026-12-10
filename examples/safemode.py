# SPDX-FileCopyrightText: 2026 John Romkey
#
# SPDX-License-Identifier: MIT

"""
Record why CircuitPython entered safe mode, then restart the sign.

Copy this to the root of CIRCUITPY next to code.py.

CircuitPython runs safemode.py instead of code.py when it enters safe mode
after a hard fault, brown-out or similar. Without it a headless sign sits
dark until someone power-cycles it, and the reason is lost: it can only be
read here, and a power cycle clears it.

This writes the reason into alarm.sleep_memory, which survives the reset
below, and give_me_a_sign reports it at the next boot. It is not run for a
safe mode requested by pressing the button during boot.
"""

import time

import microcontroller
import supervisor

# Layout shared with give_me_a_sign/breadcrumb.py, repeated here because safe
# mode is no place to depend on the library importing cleanly.
_MAGIC = b"GS"
_AT_SAFE_STATE = 4
_AT_SAFE_LENGTH = 5
_AT_SAFE_TEXT = 6
_SAFE_TEXT_MAX = 32
_SIZE = _AT_SAFE_TEXT + _SAFE_TEXT_MAX
_SAFE_PENDING = 1

reason = supervisor.runtime.safe_mode_reason
name = str(reason).rsplit(".", 1)[-1]
print("safe mode:", name)

try:
    import alarm

    memory = alarm.sleep_memory
    if len(memory) >= _SIZE:
        if bytes(memory[0 : len(_MAGIC)]) != _MAGIC:
            memory[0:_SIZE] = bytes(_SIZE)
            memory[0 : len(_MAGIC)] = _MAGIC
        text = bytes(name, "ascii")[:_SAFE_TEXT_MAX]
        memory[_AT_SAFE_TEXT : _AT_SAFE_TEXT + len(text)] = text
        memory[_AT_SAFE_LENGTH] = len(text)
        memory[_AT_SAFE_STATE] = _SAFE_PENDING
except Exception as error:  # pylint: disable=broad-exception-caught
    print("could not record safe mode reason:", error)

# Safe mode asked for by code stays put: whoever asked wants the sign stopped.
if reason != supervisor.SafeModeReason.PROGRAMMATIC:
    # long enough to read the message on serial, and to keep a fault that
    # recurs at every boot from becoming a tight reset loop
    time.sleep(10)
    microcontroller.reset()
