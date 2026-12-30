# SPDX-FileCopyrightText: 2026 John Romkey
#
# SPDX-License-Identifier: MIT
"""
Minimal watchdog-reset reproducer for the MatrixPortal S3.

Give Me A Sign resets with reason WATCHDOG on CircuitPython 11.0.0 but not on
11.0.0-beta.0. Bisecting the firmware builds pinned it on adafruit/circuitpython
PR #11963, which moved the RGBMatrix object, including the Protomatter state
the matrix timer interrupt reads on every row, from internal RAM into PSRAM.
That interrupt runs even during flash operations, when PSRAM is unreachable.

This script has none of the sign's code. It drives the matrix and, under the
flags below, adds the two kinds of load that might set the fault off:

- flash: reading (and optionally writing) CIRCUITPY, which turns the flash
  cache off for each operation
- Wi-Fi: heavy MQTT traffic, and optionally reconnecting Wi-Fi repeatedly

Run it with one load at a time, then both, on 11.0.0 and on a good build
(11.0.0-beta.0, or the 343ad5f build) as a control. TEST_MATRIX = false is the
other control: if the resets need the matrix, they should stop.

Setup: copy this file to CIRCUITPY/code.py and add the flags you want from
settings-additions.toml in this directory to CIRCUITPY/settings.toml. Needs adafruit_minimqtt
and adafruit_display_text in /lib for the Wi-Fi test and the on-screen text.

Results: every boot prints how the last run ended: the reset reason, how long
it ran, and which step it was in. They survive a watchdog reset in
alarm.sleep_memory. With MQTT on, the same line is published retained to
<MQTT_TOPIC_PREFIX>/wdt_test/<mac>/last_run, and a status line every
STATUS_INTERVAL_S to .../status.
"""

import gc
import os
import random
import struct
import time

import alarm
import board
import displayio
import framebufferio
import microcontroller
import rgbmatrix
import supervisor
import terminalio

supervisor.runtime.autoreload = False


def setting(key, default):
    """Typed settings.toml value, as give_me_a_sign reads them."""
    getter = getattr(supervisor, "get_setting", None)
    if getter is not None:
        return getter(key, default)
    value = os.getenv(key)
    if value is None:
        return default
    if isinstance(default, bool):
        return str(value).strip().lower() in ("1", "true", "yes", "on")
    if isinstance(default, int):
        try:
            return int(value)
        except ValueError:
            return default
    return value


# --- flags -----------------------------------------------------------------
# The matrix: off is the control run (no matrix interrupt at all).
TEST_MATRIX = setting("TEST_MATRIX", True)
# Redraw something every frame, so displayio keeps writing the framebuffer.
TEST_MATRIX_ANIMATE = setting("TEST_MATRIX_ANIMATE", True)

# Random reads from files on CIRCUITPY, plus os.statvfs(), which Give Me A
# Sign calls with each diagnostics publish. Each read that misses CircuitPython's
# sector cache is a flash operation with the cache off.
TEST_FLASH_READ = setting("TEST_FLASH_READ", False)
FLASH_READ_INTERVAL_MS = setting("FLASH_READ_INTERVAL_MS", 50)

# Rewrite a small file. Needs CIRCUITPY not held over USB (eject it, or run
# off a USB power supply), and wears the flash: keep the interval long.
TEST_FLASH_WRITE = setting("TEST_FLASH_WRITE", False)
FLASH_WRITE_INTERVAL_S = setting("FLASH_WRITE_INTERVAL_S", 10)

# Publish to an MQTT broker as fast as asked and subscribe to our own topic,
# so Wi-Fi carries traffic both ways. Uses the same MQTT_* settings as the sign.
TEST_WIFI_MQTT = setting("TEST_WIFI_MQTT", False)
MQTT_MESSAGES_PER_S = setting("MQTT_MESSAGES_PER_S", 20)
MQTT_PAYLOAD_BYTES = setting("MQTT_PAYLOAD_BYTES", 512)

# Drop and rejoin Wi-Fi. Connecting is where the Wi-Fi driver does its own
# work on the other core, including any flash access it needs.
TEST_WIFI_RECONNECT = setting("TEST_WIFI_RECONNECT", False)
WIFI_RECONNECT_INTERVAL_S = setting("WIFI_RECONNECT_INTERVAL_S", 30)

STATUS_INTERVAL_S = setting("STATUS_INTERVAL_S", 10)

# After a watchdog reset, wait this long before reporting it, so USB serial
# has reconnected and the report isn't lost.
WATCHDOG_REPORT_DELAY_S = setting("WATCHDOG_REPORT_DELAY_S", 10)

MATRIX_WIDTH = setting("MATRIX_WIDTH", 64)
MATRIX_PANEL_HEIGHT = setting("MATRIX_PANEL_HEIGHT", 32)
MATRIX_TILE = setting("MATRIX_TILE", 1)
MATRIX_SERPENTINE = setting("MATRIX_SERPENTINE", True)
MATRIX_BIT_DEPTH = setting("MATRIX_BIT_DEPTH", 2)

# --- what the last run was doing, kept across a watchdog reset -------------
# alarm.sleep_memory survives software and watchdog resets, not power loss.
# Layout: magic, boot count, seconds run, step. Give Me A Sign uses the same
# memory differently, so its breadcrumb reads garbage once after this runs.
_MAGIC = b"WT"
_LAYOUT = "<2sHIB"
_SIZE = struct.calcsize(_LAYOUT)
STEPS = (
    "idle",
    "display",
    "flash_read",
    "statvfs",
    "flash_write",
    "mqtt_publish",
    "mqtt_loop",
    "wifi_reconnect",
    "mqtt_connect",
)
(
    IDLE,
    DISPLAY,
    FLASH_READ,
    STATVFS,
    FLASH_WRITE,
    MQTT_PUBLISH,
    MQTT_LOOP,
    WIFI_RECONNECT,
    MQTT_CONNECT,
) = range(len(STEPS))

memory = alarm.sleep_memory
boot_count = 0
last_run = "first run since power-up"
if len(memory) >= _SIZE:
    magic, boot_count, ran_s, last_step = struct.unpack(_LAYOUT, bytes(memory[0:_SIZE]))
    if magic == _MAGIC:
        step_name = STEPS[last_step] if last_step < len(STEPS) else "unknown"
        last_run = f"ran {ran_s} s, ended in {step_name}"
    else:
        boot_count = 0
boot_count = (boot_count + 1) & 0xFFFF
start = time.monotonic()


def mark(step):
    """Record the step about to run, and how long this run has lasted."""
    if len(memory) >= _SIZE:
        ran = int(time.monotonic() - start)
        memory[0:_SIZE] = struct.pack(_LAYOUT, _MAGIC, boot_count, ran, step)


reset_reason = str(microcontroller.cpu.reset_reason).rsplit(".", 1)[-1]
flags = ", ".join(
    name
    for name, on in (
        ("matrix", TEST_MATRIX),
        ("animate", TEST_MATRIX and TEST_MATRIX_ANIMATE),
        ("flash_read", TEST_FLASH_READ),
        ("flash_write", TEST_FLASH_WRITE),
        ("wifi_mqtt", TEST_WIFI_MQTT),
        ("wifi_reconnect", TEST_WIFI_RECONNECT),
    )
    if on
)
# Adjacent f-strings don't compile on CircuitPython, so join them with +.
summary = (
    f"boot {boot_count}: reset reason {reset_reason}; previous run {last_run}; "
    + f"CircuitPython {os.uname().version}; tests: {flags or 'none'}"
)
if reset_reason == "WATCHDOG":
    # A reset drops the USB serial connection, and the computer takes a few
    # seconds to reopen it, so a report printed at once is lost. Say why we
    # are pausing first, for anyone reading the TX pin, which stays up.
    print(
        f"Reset by the watchdog. Waiting {WATCHDOG_REPORT_DELAY_S} s"
        + " for USB serial to reconnect before reporting..."
    )
    time.sleep(WATCHDOG_REPORT_DELAY_S)
    print("*** The last reset was caused by the WATCHDOG ***")
    start = time.monotonic()  # count this run's time from after the wait
print(summary)
mark(IDLE)

# --- the matrix ------------------------------------------------------------
display = None
frame = None
counter_label = None
if TEST_MATRIX:
    addr_pins = [board.MTX_ADDRA, board.MTX_ADDRB, board.MTX_ADDRC, board.MTX_ADDRD]
    if MATRIX_PANEL_HEIGHT == 64:
        addr_pins.append(board.MTX_ADDRE)
    displayio.release_displays()
    matrix = rgbmatrix.RGBMatrix(
        width=MATRIX_WIDTH,
        height=MATRIX_PANEL_HEIGHT * MATRIX_TILE,
        bit_depth=MATRIX_BIT_DEPTH,
        rgb_pins=[
            board.MTX_R1,
            board.MTX_G1,
            board.MTX_B1,
            board.MTX_R2,
            board.MTX_G2,
            board.MTX_B2,
        ],
        addr_pins=addr_pins,
        clock_pin=board.MTX_CLK,
        latch_pin=board.MTX_LAT,
        output_enable_pin=board.MTX_OE,
        tile=MATRIX_TILE,
        serpentine=MATRIX_SERPENTINE,
    )
    display = framebufferio.FramebufferDisplay(matrix, rotation=0)

    group = displayio.Group()
    frame = displayio.Bitmap(display.width, display.height, 4)
    palette = displayio.Palette(4)
    palette[0] = 0x000000
    palette[1] = 0x200000
    palette[2] = 0x002000
    palette[3] = 0x000020
    group.append(displayio.TileGrid(frame, pixel_shader=palette))
    try:
        from adafruit_display_text import label  # pylint: disable=ungrouped-imports

        counter_label = label.Label(terminalio.FONT, text="0", color=0x404040)
        counter_label.x = 2
        counter_label.y = 6
        group.append(counter_label)
    except ImportError:
        print("adafruit_display_text missing: no counter on the matrix")
    display.root_group = group

# --- flash -----------------------------------------------------------------
read_files = []
if TEST_FLASH_READ:
    # Every file at least a few sectors long, so reads land on many sectors.
    for directory in ("/", "/lib"):
        try:
            names = os.listdir(directory)
        except OSError:
            continue
        for name in names:
            candidate = directory.rstrip("/") + "/" + name
            try:
                stat = os.stat(candidate)
            except OSError:
                continue
            if stat[6] >= 4096 and not stat[0] & 0x4000:
                read_files.append((candidate, stat[6]))
    print(f"flash read: {len(read_files)} files to read from")

WRITE_FILE = "/wdt_test.bin"


def flash_read():
    """Read 512 bytes from a random place in a random file, then statvfs."""
    if read_files:
        path, size = random.choice(read_files)
        mark(FLASH_READ)
        with open(path, "rb") as file:
            file.seek(random.randrange(0, size - 512))
            file.read(512)
    mark(STATVFS)
    os.statvfs("/")
    mark(IDLE)


def flash_write():
    """Rewrite a 4 KB file; skipped with a message when USB holds CIRCUITPY."""
    import storage  # pylint: disable=import-outside-toplevel

    try:
        storage.remount("/", False)
    except RuntimeError as remount_error:
        print("flash write skipped:", remount_error)
        return
    try:
        mark(FLASH_WRITE)
        with open(WRITE_FILE, "wb") as file:
            file.write(os.urandom(4096))
    finally:
        storage.remount("/", True)
        mark(IDLE)


# --- Wi-Fi and MQTT ---------------------------------------------------------
mqtt = None
base_topic = None
received = 0
if TEST_WIFI_MQTT or TEST_WIFI_RECONNECT:
    import wifi  # pylint: disable=import-outside-toplevel

    if not wifi.radio.connected:
        wifi.radio.connect(os.getenv("wifi_ssid"), os.getenv("wifi_password"))
    print("Wi-Fi:", wifi.radio.ipv4_address)

if TEST_WIFI_MQTT:
    # pylint: disable=import-outside-toplevel
    import socketpool
    import adafruit_minimqtt.adafruit_minimqtt as MQTT

    mac = "".join("%02x" % b for b in wifi.radio.mac_address)
    base_topic = f"{os.getenv('MQTT_TOPIC_PREFIX') or 'givemeasign'}/wdt_test/{mac}"
    payload = "x" * MQTT_PAYLOAD_BYTES

    def on_message(_client, _topic, _message):
        global received  # pylint: disable=global-statement
        received += 1

    def mqtt_connect():
        global mqtt  # pylint: disable=global-statement
        mark(MQTT_CONNECT)
        mqtt = MQTT.MQTT(
            broker=os.getenv("MQTT_BROKER"),
            port=setting("MQTT_PORT", 1883),
            username=os.getenv("MQTT_USERNAME"),
            password=os.getenv("MQTT_PASSWORD"),
            socket_pool=socketpool.SocketPool(wifi.radio),
            socket_timeout=0.05,
        )
        mqtt.on_message = on_message
        mqtt.connect()
        mqtt.subscribe(f"{base_topic}/load")
        mark(IDLE)

    mqtt_connect()
    mqtt.publish(f"{base_topic}/last_run", summary, retain=True, qos=1)


def wifi_reconnect():
    """Leave and rejoin the network, then reconnect MQTT if it is in use."""
    mark(WIFI_RECONNECT)
    wifi.radio.stop_station()
    wifi.radio.connect(os.getenv("wifi_ssid"), os.getenv("wifi_password"))
    mark(IDLE)
    if TEST_WIFI_MQTT:
        mqtt_connect()


# --- main loop -------------------------------------------------------------
published = 0
errors = 0
frames = 0
now = time.monotonic()
next_read = now
next_write = now + FLASH_WRITE_INTERVAL_S
next_publish = now
next_reconnect = now + WIFI_RECONNECT_INTERVAL_S
next_status = now + STATUS_INTERVAL_S
publish_gap = 1 / MQTT_MESSAGES_PER_S if MQTT_MESSAGES_PER_S > 0 else 1

while True:
    now = time.monotonic()
    try:
        if TEST_MATRIX and TEST_MATRIX_ANIMATE:
            mark(DISPLAY)
            column = frames % frame.width
            for y in range(frame.height):
                frame[column, y] = 1 + (frames // frame.width) % 3
            if counter_label is not None and frames % 30 == 0:
                counter_label.text = str(int(now - start))
            frames += 1
            mark(IDLE)

        if TEST_FLASH_READ and now >= next_read:
            next_read = now + FLASH_READ_INTERVAL_MS / 1000
            flash_read()

        if TEST_FLASH_WRITE and now >= next_write:
            next_write = now + FLASH_WRITE_INTERVAL_S
            flash_write()

        if TEST_WIFI_RECONNECT and now >= next_reconnect:
            next_reconnect = now + WIFI_RECONNECT_INTERVAL_S
            wifi_reconnect()

        if TEST_WIFI_MQTT:
            # catch up in bursts rather than fall behind the asked-for rate
            while now >= next_publish:
                next_publish += publish_gap
                mark(MQTT_PUBLISH)
                mqtt.publish(f"{base_topic}/load", payload)
                published += 1
            mark(MQTT_LOOP)
            mqtt.loop(0.05)
            mark(IDLE)
    except Exception as error:  # pylint: disable=broad-exception-caught
        # a Python error is not what we are hunting: note it and carry on
        errors += 1
        mark(IDLE)
        print("error:", error)
        if TEST_WIFI_MQTT:
            next_publish = time.monotonic() + 5
            try:
                mqtt_connect()
            # pylint: disable-next=broad-exception-caught
            except Exception as reconnect_error:
                print("MQTT reconnect failed:", reconnect_error)

    if now >= next_status:
        next_status = now + STATUS_INTERVAL_S
        status = f"up {int(now - start)} s, published {published}, "
        if TEST_WIFI_MQTT:
            status += f"received {received}, "
        status += f"errors {errors}, free {gc.mem_free()}"  # pylint: disable=no-member
        print(status)
        if TEST_WIFI_MQTT:
            try:
                mqtt.publish(f"{base_topic}/status", status)
            except Exception:  # pylint: disable=broad-exception-caught
                pass
