# SPDX-FileCopyrightText: 2026 John Romkey
#
# SPDX-License-Identifier: MIT
"""MatrixPortal S3 watchdog reset: a 64x32 matrix plus flash reads. Save as code.py."""
import os
import random
import time

import board
import displayio
import framebufferio
import microcontroller
import rgbmatrix

if microcontroller.cpu.reset_reason == microcontroller.ResetReason.WATCHDOG:
    print("Reset by the watchdog. Waiting 10 s for USB serial to reconnect...")
    time.sleep(10)
print("reset reason:", microcontroller.cpu.reset_reason)

displayio.release_displays()
matrix = rgbmatrix.RGBMatrix(
    width=64,
    height=32,
    bit_depth=2,
    rgb_pins=[
        board.MTX_R1,
        board.MTX_G1,
        board.MTX_B1,
        board.MTX_R2,
        board.MTX_G2,
        board.MTX_B2,
    ],
    addr_pins=[board.MTX_ADDRA, board.MTX_ADDRB, board.MTX_ADDRC, board.MTX_ADDRD],
    clock_pin=board.MTX_CLK,
    latch_pin=board.MTX_LAT,
    output_enable_pin=board.MTX_OE,
)
display = framebufferio.FramebufferDisplay(matrix)
# A still image: the matrix interrupt keeps scanning it, nothing is redrawn.
group = displayio.Group()
group.append(
    displayio.TileGrid(displayio.Bitmap(64, 32, 1), pixel_shader=displayio.Palette(1))
)
display.root_group = group

# Files of at least 4 KB, so reads land on many flash sectors.
files = []
for path in ["/" + name for name in os.listdir("/")] + [
    "/lib/" + name for name in os.listdir("/lib")
]:
    stat = os.stat(path)
    if stat[6] >= 4096 and not stat[0] & 0x4000:
        files.append((path, stat[6]))

start = time.monotonic()
next_status = start
while True:
    # Read 512 bytes from a random place in a random file, then statvfs.
    path, size = random.choice(files)
    with open(path, "rb") as file:
        file.seek(random.randrange(size - 512))
        file.read(512)
    os.statvfs("/")
    time.sleep(0.05)

    if time.monotonic() >= next_status:
        next_status += 10
        print("up", int(time.monotonic() - start), "s")
