# SPDX-FileCopyrightText: 2023-2026 John Romkey
#
# SPDX-License-Identifier: MIT

"""
give-me-a-sign/platform - networking for native-WiFi LED matrix boards
======================================================================

* Author: John Romkey
"""

import os
import time
import wifi
import socketpool
import microcontroller

import adafruit_ntp

from . import breadcrumb
from .mqtt import SignMQTT

WIFI_RETRY_MIN_S = 5
WIFI_RETRY_MAX_S = 90
# bound each connect attempt so a missing AP can't stall the loop for long
WIFI_CONNECT_TIMEOUT_S = 10


def _enum_name(value) -> str:
    """Last dotted part of a CircuitPython enum, e.g. ``BROWNOUT``."""
    if value is None:
        return "unknown"
    return str(value).rsplit(".", 1)[-1]


class Platform:
    """
    Platform functions for boards with native WiFi (e.g. Matrix Portal S3).

    Manages WiFi, NTP, and MQTT.
    """

    def __init__(self, app):
        self._app = app
        self._ntp = None
        self._mqtt = None
        self._socket_pool = None
        self._requests_session = None
        self._requests_pool = None
        self._wifi_next_retry_at = 0
        self._wifi_backoff_s = WIFI_RETRY_MIN_S
        self._wifi_restored_flag = False

    def _refresh_socket_pool_and_ntp(self):
        self._socket_pool = socketpool.SocketPool(wifi.radio)
        # short socket timeout: a failed sync stalls the display loop for
        # its duration (default would be 10 seconds)
        self._ntp = adafruit_ntp.NTP(self._socket_pool, tz_offset=0, socket_timeout=5)

    def wifi_connect(self) -> None:
        """
        Attempt to connect to wifi

        Just return if already connected
        """
        if not wifi.radio.connected:
            ssid = os.getenv("wifi_ssid")
            password = os.getenv("wifi_password")

            if ssid is None or password is None:
                print("wifi_ssid or wifi_password not set in secrets.toml")
                return

            # Catch broadly: if any connect error escaped, the caller's loop
            # would retry with no backoff and the blocking connect calls
            # would effectively freeze the display.
            breadcrumb.mark(breadcrumb.WIFI_CONNECT)
            try:
                wifi.radio.connect(ssid, password, timeout=WIFI_CONNECT_TIMEOUT_S)
            except (OSError, RuntimeError) as error:
                print("wifi failure:", error)
                return
            finally:
                breadcrumb.mark(breadcrumb.APP)

        self._refresh_socket_pool_and_ntp()
        self._wifi_backoff_s = WIFI_RETRY_MIN_S
        self._wifi_next_retry_at = 0

    def _try_wifi_reconnect(self) -> None:
        # monotonic_ns doesn't lose precision over long uptimes like monotonic does
        now = time.monotonic_ns()
        if now < self._wifi_next_retry_at:
            return

        ssid = os.getenv("wifi_ssid")
        password = os.getenv("wifi_password")
        if ssid is None or password is None:
            return

        print("WiFi reconnect attempt")
        try:
            breadcrumb.mark(breadcrumb.WIFI_CONNECT)
            wifi.radio.connect(ssid, password, timeout=WIFI_CONNECT_TIMEOUT_S)
            breadcrumb.mark(breadcrumb.APP)
        except (OSError, RuntimeError) as error:
            breadcrumb.mark(breadcrumb.APP)
            print("wifi reconnect failed:", error)
            self._wifi_next_retry_at = now + int(self._wifi_backoff_s * 1e9)
            self._wifi_backoff_s = min(self._wifi_backoff_s * 2, WIFI_RETRY_MAX_S)
            return

        self._refresh_socket_pool_and_ntp()
        self._wifi_backoff_s = WIFI_RETRY_MIN_S
        self._wifi_next_retry_at = 0
        self._wifi_restored_flag = True
        print("WiFi reconnected")

    def wifi_just_restored(self) -> bool:
        """One-shot for MQTT to rebuild its client with a fresh socket pool."""
        if self._wifi_restored_flag:
            self._wifi_restored_flag = False
            return True
        return False

    @property
    def reset_reason(self) -> str:
        """
        Why the microcontroller last reset, e.g. ``POWER_ON``, ``SOFTWARE``,
        ``BROWNOUT`` or ``WATCHDOG``. A crash that prints nothing is only
        distinguishable from a requested restart by this.
        """
        cpu = getattr(microcontroller, "cpu", None)
        return _enum_name(getattr(cpu, "reset_reason", None))

    @property
    def safe_mode_reason(self) -> str:
        """
        Why the sign was in safe mode just before this boot, ``NONE`` if it
        was not.

        ``supervisor.runtime.safe_mode_reason`` cannot answer this: code.py
        does not run in safe mode, and the reason is cleared on the way out.
        ``safemode.py`` records it for us instead, so without that file
        installed this is always ``NONE``.
        """
        return breadcrumb.safe_mode_reason()

    @property
    def reset_step(self) -> str:
        """
        What the sign was doing when the last run ended, e.g. ``mqtt_loop``
        or ``module_loop:clock``. ``restart`` is a reset the sign asked for;
        ``unknown`` means nothing was recorded, as after a power loss.

        A module is recorded by its place in the registry, so the name is
        only right if the same modules load in the same order as last run.
        """
        names = [module.NAME for module in self._app.modules.modules()]
        return breadcrumb.describe(names)

    @property
    def wifi_is_connected(self) -> bool:
        """
        True is WiFi is currently connected
        """
        return wifi.radio.connected

    @property
    def wifi_ssid(self) -> str:
        """
        Return the SSID of the current WiFi connection
        """
        return wifi.radio.ap_info.ssid

    @property
    def wifi_rssi(self) -> int:
        """
        Return the RSSI (signal strength) of the current WiFi connection
        """
        return wifi.radio.ap_info.rssi

    @property
    def wifi_bssid(self) -> str:
        """
        Return the BSSID of the current WiFi connection
        (the access point's MAC address)
        """
        return ":".join("%02x" % b for b in wifi.radio.ap_info.bssid)

    @property
    def wifi_mac_address(self) -> str:
        """
        Return the WiFi MAC address
        """
        return ":".join("%02x" % b for b in wifi.radio.mac_address)

    @property
    def wifi_ip_address(self):
        """
        Return the current IP address if connected to WiFi
        """
        return wifi.radio.ipv4_address

    def get_socket(self):
        """
        Return a socket pool tied to the current WiFi session.
        """
        if self._socket_pool is not None and self.wifi_is_connected:
            return self._socket_pool
        return socketpool.SocketPool(wifi.radio)

    def ntp_sync(self) -> int:
        """
        Get the current time in UTC from NTP
        """
        if self._ntp is None or not self.wifi_is_connected:
            return None

        breadcrumb.mark(breadcrumb.NTP)
        try:
            return self._ntp.datetime
        except (OSError, RuntimeError, ArithmeticError):
            return None
        finally:
            breadcrumb.mark(breadcrumb.APP)

    def start_mqtt(self) -> None:
        """Start the MQTT client."""
        self._mqtt = SignMQTT(self._app, self)

    @property
    def mqtt_base_topic(self):
        """The per-device MQTT topic base, or ``None`` before MQTT starts."""
        if self._mqtt is None:
            return None
        return self._mqtt.base_topic

    def mqtt_publish(self, topic, payload, retain=True, qos=1) -> bool:
        """Publish *payload* to *topic*; False when MQTT isn't usable."""
        if self._mqtt is None:
            return False
        return self._mqtt.publish(topic, payload, retain=retain, qos=qos)

    def get_requests_session(self):
        """
        Return an ``adafruit_requests`` session for HTTP(S) downloads.

        Built lazily and rebuilt whenever the socket pool changes, so a WiFi
        reconnect doesn't leave a session pointing at a dead pool.
        """
        if not self.wifi_is_connected:
            print("platform: no HTTP session - wifi is not connected")
            return None

        # pylint: disable=import-outside-toplevel
        try:
            import adafruit_connection_manager
            import adafruit_requests
        except ImportError as error:
            raise RuntimeError(
                f"{error}; install adafruit_requests and "
                "adafruit_connection_manager in /lib (circup install "
                "adafruit_requests)"
            ) from error

        pool = adafruit_connection_manager.get_radio_socketpool(wifi.radio)
        if self._requests_session is None or self._requests_pool is not pool:
            ssl_context = adafruit_connection_manager.get_radio_ssl_context(wifi.radio)
            self._requests_session = adafruit_requests.Session(pool, ssl_context)
            self._requests_pool = pool
            print("platform: built an HTTP session for downloads")
        return self._requests_session

    @property
    def mqtt_is_connected(self) -> bool:
        """Return whether the MQTT client is connected to its broker."""
        if self._mqtt is None:
            return False
        return self._mqtt.is_connected_to_broker()

    def loop(self) -> None:
        """
        Perform any repetitive tasks necessary

        Each subsystem is isolated so one failure can't starve the display
        state machine (an exception escaping here aborts the whole app loop
        iteration, every iteration, freezing the sign).
        """
        if not self.wifi_is_connected:
            self._try_wifi_reconnect()

        if self._mqtt:
            self._mqtt.loop()
