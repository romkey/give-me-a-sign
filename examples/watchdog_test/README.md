<!--
SPDX-FileCopyrightText: 2026 John Romkey

SPDX-License-Identifier: MIT
-->

# Watchdog reset test for the MatrixPortal S3

A minimal, standalone reproducer for the watchdog resets that started with
CircuitPython 11.0.0 on the Adafruit MatrixPortal S3 driving an RGB matrix.
It contains none of Give Me A Sign's code: just the matrix, plus optional
flash and Wi-Fi load you switch on with flags in `settings.toml`.

## The problem

With CircuitPython 11.0.0, a MatrixPortal S3 running Give Me A Sign resets
every so often with no error message. What we know:

- `microcontroller.cpu.reset_reason` after the reset is **`WATCHDOG`**. On the
  ESP32-S3 that means the interrupt watchdog (or another hardware watchdog)
  fired; CircuitPython 11.0.0 does not enable the task watchdog.
- There is no traceback and no output, because release builds of
  CircuitPython set `CONFIG_ESP_SYSTEM_PANIC_SILENT_REBOOT=y`.
- The reset is not tied to one place in the Python code: the sign's breadcrumb
  showed it in ordinary code (`app`), and on the serial console it often came
  just after `MQTT publishing diagnostics`. That code runs `os.statvfs("/")`,
  a flash access, and the sign is busy on Wi-Fi (MQTT) all the time.
- 11.0.0-beta.0 does not reset. 11.0.0 does.

## What the firmware bisect found

All builds are for the `adafruit_matrixportal_s3`, `en_US`, from the
[CircuitPython build archive](https://adafruit-circuit-python.s3.amazonaws.com/index.html?prefix=bin/adafruit_matrixportal_s3/en_US/).

| Firmware file (`adafruit-circuitpython-adafruit_matrixportal_s3-en_US-…`) | Commit | Result |
|---|---|---|
| `11.0.0-beta.0.uf2` | tag `11.0.0-beta.0` | good |
| `20261130-main-PR11988-3166ec7.uf2` | `3166ec7`, 76 commits after beta.0 | good |
| `20261204-main-PR12024-343ad5f.uf2` | `343ad5f`, 134 commits after `3166ec7` | **good** |
| `20261204-main-PR11963-07a0e1c.uf2` | `07a0e1c`, the merge of #11963 into `343ad5f` | **resets (WATCHDOG)** |
| `11.0.0.uf2` | tag `11.0.0`, 104 commits after `07a0e1c` | resets (WATCHDOG) |

`07a0e1c`'s first parent is `343ad5f`, so the only difference between the
last good build and the first bad one is one pull request:

- **[adafruit/circuitpython#11963](https://github.com/adafruit/circuitpython/pull/11963)
  "Remove fixed display limit"** (branch `tannewt/infinite_displays`),
  merged 2026-12-04 as
  [`07a0e1c943be49c3900e52280811e704c8f7631f`](https://github.com/adafruit/circuitpython/commit/07a0e1c943be49c3900e52280811e704c8f7631f).
  The 44 commits it brings in are
  [`343ad5f...07a0e1c`](https://github.com/adafruit/circuitpython/compare/343ad5f...07a0e1c).

## Suspected cause

This is a reading of the code, not yet confirmed on hardware; the test below
exists to confirm or rule it out.

**Before #11963** the `RGBMatrix` object came from a fixed array of display
buses in internal RAM
([`shared-bindings/rgbmatrix/RGBMatrix.c` at `343ad5f`, line 182](https://github.com/adafruit/circuitpython/blob/343ad5f695e0604cdc1e98d3151c52faa7bef2e7/shared-bindings/rgbmatrix/RGBMatrix.c#L182)):

```c
self = &allocate_display_bus_or_raise()->rgbmatrix;
```

**After #11963** it is allocated for each display by `displayio_native_init()`
([`shared-module/displayio/lifetime.c` at `07a0e1c`, line 112](https://github.com/adafruit/circuitpython/blob/07a0e1c943be49c3900e52280811e704c8f7631f/shared-module/displayio/lifetime.c#L112)):

```c
native = port_malloc_zero(size, false);
```

On the ESP32-S3, `port_malloc(size, false)` tries PSRAM first.

That object contains the Protomatter driver state (`self->protomatter`), and
the driver points its interrupt at it
([`shared-module/rgbmatrix/RGBMatrix.c`, line 188](https://github.com/adafruit/circuitpython/blob/07a0e1c943be49c3900e52280811e704c8f7631f/shared-module/rgbmatrix/RGBMatrix.c#L188)):

```c
_PM_protoPtr = &self->protomatter;
```

The matrix row timer interrupt reads that state thousands of times a second.
It is a *cache-safe* interrupt: CircuitPython's ESP-IDF config sets
`CONFIG_GPTIMER_ISR_CACHE_SAFE=y` and Protomatter marks its handlers
`IRAM_ATTR`, so it keeps running while flash is being written or read
through the low-level driver. During those operations the cache is off, and
PSRAM is reached through the same cache, so a cache-safe interrupt must keep
its code **and its data** in internal RAM. Before #11963 it did; after, its
data is in PSRAM.

Protomatter guards against this
([`src/arch/esp32-common.h`, line 171](https://github.com/adafruit/Adafruit_Protomatter/blob/0f51ca2347479228d8cb96fd3f410b032fe6dbad/src/arch/esp32-common.h#L171)):

```c
if (_PM_protoPtr && spi_flash_cache_enabled()) {
    _PM_row_handler(_PM_protoPtr);
```

but the check and the row work are not atomic. If the other core turns the
cache off after the check and while the row handler is running, the handler
touches PSRAM with the cache off. That stalls or faults the core inside an
interrupt, which would trip the interrupt watchdog. Because the timer fires so
often, a narrow window is still hit eventually, which fits resets at random
times and in no particular Python code.

What might turn the cache off: flash access (filesystem reads that miss the
sector cache, writes, `os.statvfs`) and the Wi-Fi driver, which does its own
work on the other core. This test tries each.

**Likely fix** (upstream): allocate the `RGBMatrix` object in internal RAM,
for example `port_malloc_zero(size, true)` for it, or let
`displayio_native_init()` ask for internal RAM for buses whose interrupts use
their state.

## What you need

- An Adafruit MatrixPortal S3 with a HUB75 panel (64×32 by default).
- The firmware you want to test (see the table above), flashed by
  double-tapping reset and copying the `.uf2` onto `MATRXS3BOOT`.
- In `CIRCUITPY/lib`:
  - `adafruit_minimqtt`, for the MQTT test;
  - `adafruit_display_text` (optional), which adds a seconds counter to the
    matrix so you can see it running.
- For the MQTT test, an MQTT broker the board can reach.

## Setting it up

1. Copy [`code.py`](code.py) to `CIRCUITPY/code.py`. If Give Me A Sign is on
   the board, keep a copy of its `code.py` first.
2. Make sure `CIRCUITPY/settings.toml` has your Wi-Fi and, for the MQTT test,
   broker settings. The names are the same ones Give Me A Sign uses:

   ```toml
   wifi_ssid = "your network"
   wifi_password = "your password"
   MQTT_BROKER = "broker.local"
   MQTT_PORT = 1883
   MQTT_USERNAME = "user"      # if the broker needs it
   MQTT_PASSWORD = "password"  # if the broker needs it
   MQTT_TOPIC_PREFIX = "givemeasign"
   ```

3. Add the test flags from
   [`settings-additions.toml`](settings-additions.toml) to `settings.toml`,
   and set the ones for the run you want. Any flag you leave out takes its
   default.
4. Reset the board. Change flags between runs by editing `settings.toml` and
   resetting.

## Flags

| Setting | Default | What it does |
|---|---|---|
| `TEST_MATRIX` | `true` | Drive the matrix. `false` is the control run: no matrix interrupt at all. |
| `TEST_MATRIX_ANIMATE` | `true` | Redraw a column every pass, so displayio keeps writing the framebuffer. |
| `TEST_FLASH_READ` | `false` | Read 512 bytes from a random place in a random file of 4 KB or more on CIRCUITPY (and `/lib`), then call `os.statvfs("/")`. |
| `FLASH_READ_INTERVAL_MS` | `50` | Time between flash reads. |
| `TEST_FLASH_WRITE` | `false` | Rewrite `/wdt_test.bin` (4 KB of random data). Only works when CIRCUITPY is not held by a computer over USB: eject it, or power the board from a USB charger. It prints "flash write skipped" otherwise. Wears the flash, so keep the interval long. |
| `FLASH_WRITE_INTERVAL_S` | `10` | Time between writes. |
| `TEST_WIFI_MQTT` | `false` | Publish to `<prefix>/wdt_test/<mac>/load` as fast as asked and subscribe to the same topic, so Wi-Fi carries traffic both ways. |
| `MQTT_MESSAGES_PER_S` | `20` | Messages published per second. |
| `MQTT_PAYLOAD_BYTES` | `512` | Size of each message. |
| `TEST_WIFI_RECONNECT` | `false` | Leave and rejoin Wi-Fi on a timer, and reconnect MQTT afterwards. |
| `WIFI_RECONNECT_INTERVAL_S` | `30` | Time between reconnects. |
| `STATUS_INTERVAL_S` | `10` | Time between status lines. |
| `WATCHDOG_REPORT_DELAY_S` | `10` | After a watchdog reset, how long to wait before reporting it, so USB serial has time to reconnect. |
| `MATRIX_WIDTH`, `MATRIX_PANEL_HEIGHT`, `MATRIX_TILE`, `MATRIX_SERPENTINE`, `MATRIX_BIT_DEPTH` | 64, 32, 1, true, 2 | Matrix geometry, as in Give Me A Sign. |

## Reading the results

After a watchdog reset the test pauses before it reports. A reset drops
the USB serial connection, and the computer takes a few seconds to reopen
it, so a report printed straight away would be lost. It first prints

```
Reset by the watchdog. Waiting 10 s for USB serial to reconnect before reporting...
```

so anyone reading the console on the board's TX pin, which doesn't drop,
knows why it has gone quiet. After `WATCHDOG_REPORT_DELAY_S` seconds it
prints `*** The last reset was caused by the WATCHDOG ***`, then the boot
line below, and starts the test. Other resets report at once.

Every boot prints one line, on the serial console and (with
`TEST_WIFI_MQTT` on) published retained to `<prefix>/wdt_test/<mac>/last_run`:

```
boot 7: reset reason WATCHDOG; previous run ran 412 s, ended in mqtt_loop; CircuitPython 11.0.0 on 2026-12-08; tests: matrix, animate, wifi_mqtt
```

- **boot** counts resets since power-up.
- **reset reason** is why the board last restarted. `WATCHDOG` is the
  failure. `POWER_ON` or `RESET_PIN` mean you power-cycled or pressed reset.
  `SOFTWARE` means a reload or `microcontroller.reset()`.
- **previous run** is how long the run before this boot lasted and which step
  it was in when it stopped: `idle`, `display`, `flash_read`, `statvfs`,
  `flash_write`, `mqtt_publish`, `mqtt_loop`, `wifi_reconnect` or
  `mqtt_connect`. These are kept in `alarm.sleep_memory`, which survives a
  watchdog reset but not a power cycle. Run time is updated at each step, so
  it is accurate to within a loop pass.

While running it prints a status line every `STATUS_INTERVAL_S` (also
published to `.../status` with MQTT on):

```
up 120 s, published 2400, received 2398, errors 0, free 1843216
```

Python errors (a dropped MQTT connection, say) are counted and printed, and
the test carries on; they are not what we are looking for.

To watch from another machine with Mosquitto:

```sh
mosquitto_sub -h broker.local -v -t 'givemeasign/wdt_test/+/last_run' -t 'givemeasign/wdt_test/+/status'
```

## Suggested runs

Run each for at least as long as the sign usually lasts before resetting on
11.0.0 (an hour is a reasonable start), first on `11.0.0.uf2` or the
`07a0e1c` build, then on `343ad5f` or `11.0.0-beta.0` as the control.

| Run | Flags to set | What it tells you |
|---|---|---|
| 1 | defaults (matrix only) | Does the matrix alone reset? |
| 2 | `TEST_FLASH_READ = true` | Do flash reads set it off? |
| 3 | `TEST_FLASH_WRITE = true` (CIRCUITPY ejected) | Do flash writes set it off? |
| 4 | `TEST_WIFI_MQTT = true` | Does Wi-Fi traffic set it off? |
| 5 | `TEST_WIFI_MQTT = true`, `TEST_WIFI_RECONNECT = true` | Does joining Wi-Fi set it off? |
| 6 | `TEST_FLASH_READ = true`, `TEST_WIFI_MQTT = true` | Both together, closest to the sign. |
| 7 | whichever run reset, with `TEST_MATRIX = false` | Is the matrix needed? |

If the explanation above is right:

- the resets happen on the bad builds and not on the good ones;
- they stop when `TEST_MATRIX = false`;
- they get more frequent with whichever load turns the flash cache off most
  often, which runs 2–6 sort out.

## Reporting upstream

An issue on [adafruit/circuitpython](https://github.com/adafruit/circuitpython/issues)
should include the board, the bisect table above (good `343ad5f`, bad
`07a0e1c`), the reset reason, which of the runs here reset and how long they
took, and the suspected cause. Attaching `code.py` and the flags used gives
the maintainers a reproducer that does not need Give Me A Sign.

## Notes

- Give Me A Sign's crash breadcrumb uses the same `alarm.sleep_memory`. The
  first time the sign boots after this test, its "last step" will be wrong
  once.
- `TEST_FLASH_WRITE` leaves `/wdt_test.bin` on CIRCUITPY. Delete it when you
  are done.
