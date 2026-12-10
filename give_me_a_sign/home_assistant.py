# SPDX-FileCopyrightText: 2023-2026 John Romkey
#
# SPDX-License-Identifier: MIT

"""
give_me_a_sign.home_assistant — Home Assistant MQTT autodiscovery
=================================================================

* Author: John Romkey
"""

import json
import time
import os

from ._version import __version__


class HomeAssistant:
    """
    Home Assistant Autodiscovery module
    Publishes messages to MQTT that inform Home Assistant of functionality in GiveMeASign
    """

    def __init__(self, mac_address, mqtt_client, base_topic):
        """Initialize Home Assistant MQTT autodiscovery manager

        Args:
            mac_address (str): Device MAC address (e.g., "34:85:18:b1:ef:28")
            mqtt_client: MQTT client object with publish() method
            base_topic (str): the sign's MQTT topic base, shared with SignMQTT
                so that command/state topics match its subscriptions
        """
        self._name = "GiveMeASign - " + os.getenv("SIGN_NAME", mac_address)
        self._mac_address = mac_address
        self._mqtt_client = mqtt_client
        self._modules = None
        mac_clean = mac_address.replace(":", "_")
        self._device_id = f"givemeasign_{mac_clean}"
        self._base_topic = base_topic
        self._availability_topic = f"{self._base_topic}/available"
        self._last_advertisement_time = None  # None -> publish immediately
        self._advertisement_interval = 3600  # 1 hour in seconds

    def set_mqtt_client(self, mqtt_client):
        """Point discovery/publish at a new client after MQTT is rebuilt (e.g. WiFi restore)."""
        self._mqtt_client = mqtt_client

    def set_modules(self, modules):
        """Provide the module registry for collecting HA entity descriptors."""
        self._modules = modules

    #: Entity components a module may declare through ``ha_entities()``.
    COMPONENTS = ("text", "button", "sensor", "update")

    def _module_entities(self):
        """Collect module-declared entities, resolving their MQTT topics.

        A module names its endpoint and topic suffixes rather than full
        topics, so the base topic stays in one place. Returns a dict of
        component name -> {entity key: config}.
        """
        entities = {component: {} for component in HomeAssistant.COMPONENTS}
        if self._modules is None:
            return entities

        for module in self._modules.modules():
            for descriptor in module.ha_entities():
                component = descriptor.get("component")
                if component not in entities:
                    continue
                config = dict(descriptor["config"])

                endpoint = config.pop("endpoint", None)
                if endpoint is not None:
                    config["command_topic"] = f"{self._base_topic}/module/{endpoint}"

                for suffix_key, topic_key in (
                    ("state_topic_suffix", "state_topic"),
                    ("json_attributes_topic_suffix", "json_attributes_topic"),
                ):
                    suffix = config.pop(suffix_key, None)
                    if suffix is not None:
                        config[topic_key] = f"{self._base_topic}/{suffix}"

                entities[component][descriptor["key"]] = config

        return entities

    def _text_entities(self):
        entities = {}
        for key, config in self._module_entities()["text"].items():
            entry = dict(config)
            entry.setdefault("icon", "mdi:text")
            entities[key] = entry
        return entities

    def create_autodiscovery_config(
        self,
    ):  # pylint: disable=too-many-locals,too-many-branches,too-many-statements
        """Generate Home Assistant MQTT autodiscovery configuration"""

        device_info = {
            "identifiers": [self._device_id],
            "name": self._name,
            "model": "Adafruit MatrixPortal S3",
            "manufacturer": "Espressif",
            "sw_version": __version__,
            "connections": [["mac", self._mac_address]],
        }

        sensors = {
            "python_version": {
                "name": "Python Version",
                "value_template": "{{ value_json.python_version }}",
                "icon": "mdi:language-python",
            },
            "free_memory": {
                "name": "Free Memory",
                "value_template": "{{ (value_json.free_memory / 1024 / 1024) | round(2) }}",
                "unit_of_measurement": "MiB",
                "device_class": "data_size",
                "state_class": "measurement",
                "icon": "mdi:memory",
            },
            "flash_free": {
                "name": "Flash Free",
                "value_template": "{{ (value_json.flash_free / 1024 / 1024) | round(2) }}",
                "unit_of_measurement": "MiB",
                "device_class": "data_size",
                "state_class": "measurement",
                "icon": "mdi:harddisk",
            },
            "flash_size": {
                "name": "Flash Size",
                "value_template": "{{ (value_json.flash_size / 1024 / 1024) | round(2) }}",
                "unit_of_measurement": "MiB",
                "device_class": "data_size",
                "state_class": "measurement",
                "icon": "mdi:harddisk",
            },
            "last_update": {
                "name": "Last Update",
                "value_template": "{{ value_json.time_utc_iso }}",
                "device_class": "timestamp",
                "icon": "mdi:clock",
            },
            "timezone_offset": {
                "name": "Timezone Offset",
                "value_template": "{{ (value_json.timezone_offset / 3600) | round(1) }}",
                "unit_of_measurement": "hours",
                "state_class": "measurement",
                "icon": "mdi:clock-time-eight",
            },
            "time_utc": {
                "name": "Current Timezone UTC",
                "value_template": "{{ value_json.time_utc }}",
                "unit_of_measurement": "seconds",
                "icon": "mdi:clock",
            },
        }

        diagnostics = {
            "board": {
                "name": "Device Board",
                "value_template": "{{ value_json.board }}",
                "icon": "mdi:developer-board",
            },
            "circuitpython_version": {
                "name": "CircuitPython Version",
                "value_template": "{{ value_json.circuitpython_version }}",
                "icon": "mdi:information",
            },
            "wifi_rssi": {
                "name": "WiFi RSSI",
                "value_template": "{{ value_json.wifi_rssi }}",
                "unit_of_measurement": "dBm",
                "device_class": "signal_strength",
                "state_class": "measurement",
                "icon": "mdi:wifi",
            },
            "wifi_ssid": {
                "name": "WiFi SSID",
                "value_template": "{{ value_json.wifi_ssid }}",
                "icon": "mdi:wifi",
            },
            "wifi_bssid": {
                "name": "WiFi BSSID",
                "value_template": "{{ value_json.wifi_bssid }}",
                "icon": "mdi:wifi",
            },
            "ip_address": {
                "name": "IP Address",
                "value_template": "{{ value_json.ipv4address }}",
                "icon": "mdi:ip-network",
            },
            "display_resolution": {
                "name": "Display Resolution",
                "value_template": "{{ value_json.display_width }}x{{ value_json.display_height }}",
                "icon": "mdi:monitor",
            },
            "uptime": {
                "name": "Uptime",
                "value_template": "{{ value_json.uptime | int }}",
                "unit_of_measurement": "s",
                "device_class": "duration",
                "state_class": "measurement",
                "icon": "mdi:clock",
            },
            "rtc_status": {
                "name": "RTC",
                "value_template": "{{ value_json.rtc }}",
                "icon": "mdi:clock-outline",
            },
            "reset_reason": {
                "name": "Reset Reason",
                "value_template": "{{ value_json.reset_reason }}",
                "icon": "mdi:restart-alert",
            },
            "safe_mode_reason": {
                "name": "Safe Mode Reason",
                "value_template": "{{ value_json.safe_mode_reason }}",
                "icon": "mdi:shield-alert",
            },
            "reset_step": {
                "name": "Last Step Before Reset",
                "value_template": "{{ value_json.reset_step }}",
                "icon": "mdi:foot-print",
            },
        }

        module_entities = self._module_entities()
        text_inputs = {}
        for text_key, text_config in module_entities["text"].items():
            entry = dict(text_config)
            entry.setdefault("icon", "mdi:text")
            text_inputs[text_key] = entry

        module_sensors = module_entities["sensor"]

        buttons = {
            "reboot": {
                "name": "Reboot Device",
                "command_topic": f"{self._base_topic}/reboot",
                "payload_press": "reboot",
                "icon": "mdi:restart",
            },
            "publish_data": {
                "name": "Publish Data Store",
                "command_topic": f"{self._base_topic}/data/publish",
                "payload_press": "publish",
                "icon": "mdi:database-export",
                "entity_category": "diagnostic",
            },
        }

        for button_key, button_config in module_entities["button"].items():
            entry = dict(button_config)
            entry.setdefault("payload_press", "press")
            entry.setdefault("icon", "mdi:gesture-tap-button")
            buttons[button_key] = entry

        switches = {
            "display": {
                "name": "Matrix display",
                "command_topic": f"{self._base_topic}/display/set",
                "state_topic": f"{self._base_topic}/display/state",
                "payload_on": "ON",
                "payload_off": "OFF",
                "icon": "mdi:monitor",
                "entity_category": "config",
            }
        }

        datetimes = {
            "device_time": {
                "name": "Device Time",
                "command_topic": f"{self._base_topic}/time/set",
                "state_topic": f"{self._base_topic}/time/state",
                "icon": "mdi:clock-edit",
                "entity_category": "config",
            }
        }

        autodiscovery_messages = []

        for sensor_key, sensor_config in sensors.items():
            topic = f"homeassistant/sensor/{self._device_id}/{sensor_key}/config"

            payload = {
                "name": sensor_config["name"],
                "state_topic": f"{self._base_topic}/diagnostics",
                "value_template": sensor_config["value_template"],
                "icon": sensor_config["icon"],
                "unique_id": f"{self._device_id}_{sensor_key}",
                "availability_topic": self._availability_topic,
                "payload_available": "online",
                "payload_not_available": "offline",
                "device": device_info
                if sensor_key == "python_version"
                else {"identifiers": [self._device_id]},
            }

            if "unit_of_measurement" in sensor_config:
                payload["unit_of_measurement"] = sensor_config["unit_of_measurement"]
            if "device_class" in sensor_config:
                payload["device_class"] = sensor_config["device_class"]
            if "state_class" in sensor_config:
                payload["state_class"] = sensor_config["state_class"]

            autodiscovery_messages.append({"topic": topic, "payload": payload})

        for diagnostic_key, diagnostic_config in diagnostics.items():
            topic = f"homeassistant/sensor/{self._device_id}/{diagnostic_key}/config"

            payload = {
                "name": diagnostic_config["name"],
                "state_topic": f"{self._base_topic}/diagnostics",
                "value_template": diagnostic_config["value_template"],
                "icon": diagnostic_config["icon"],
                "unique_id": f"{self._device_id}_{diagnostic_key}",
                "entity_category": "diagnostic",
                "availability_topic": self._availability_topic,
                "payload_available": "online",
                "payload_not_available": "offline",
                "device": {"identifiers": [self._device_id]},
            }

            if "unit_of_measurement" in diagnostic_config:
                payload["unit_of_measurement"] = diagnostic_config[
                    "unit_of_measurement"
                ]
            if "device_class" in diagnostic_config:
                payload["device_class"] = diagnostic_config["device_class"]
            if "state_class" in diagnostic_config:
                payload["state_class"] = diagnostic_config["state_class"]

            autodiscovery_messages.append({"topic": topic, "payload": payload})

        for text_key, text_config in text_inputs.items():
            topic = f"homeassistant/text/{self._device_id}/{text_key}/config"
            topic_notify = f"homeassistant/notify/{self._device_id}/{text_key}/config"

            payload = {
                "name": text_config["name"],
                "command_topic": text_config["command_topic"],
                "icon": text_config["icon"],
                "unique_id": f"{self._device_id}_{text_key}",
                "availability_topic": self._availability_topic,
                "payload_available": "online",
                "payload_not_available": "offline",
                "device": {"identifiers": [self._device_id]},
            }
            for extra in (
                "state_topic",
                "entity_category",
                "max",
                "min",
                "mode",
                "pattern",
                "retain",
            ):
                if extra in text_config:
                    payload[extra] = text_config[extra]

            autodiscovery_messages.append({"topic": topic, "payload": payload})

            # A text entity that isn't a message destination (a firmware URL,
            # say) has no business showing up as a notify target.
            if not text_config.get("notify", True):
                continue

            # unique_id must be unique across the whole MQTT integration, so the
            # notify entity can't share the text entity's id
            notify_payload = dict(payload)
            notify_payload["unique_id"] = f"{self._device_id}_{text_key}_notify"
            if text_key == "message":
                # Home Assistant's notify service typically sends {"message": "..."}.
                # Map that to the plain-text payload expected by this command topic.
                notify_payload["command_template"] = "{{ value_json.message }}"
            autodiscovery_messages.append(
                {"topic": topic_notify, "payload": notify_payload}
            )

        for sensor_key, sensor_config in module_sensors.items():
            topic = f"homeassistant/sensor/{self._device_id}/{sensor_key}/config"

            payload = {
                "name": sensor_config["name"],
                "state_topic": sensor_config["state_topic"],
                "icon": sensor_config.get("icon", "mdi:information-outline"),
                "unique_id": f"{self._device_id}_{sensor_key}",
                "availability_topic": self._availability_topic,
                "payload_available": "online",
                "payload_not_available": "offline",
                "device": {"identifiers": [self._device_id]},
            }
            for extra in (
                "json_attributes_topic",
                "value_template",
                "entity_category",
                "device_class",
                "state_class",
                "unit_of_measurement",
            ):
                if extra in sensor_config:
                    payload[extra] = sensor_config[extra]

            autodiscovery_messages.append({"topic": topic, "payload": payload})

        for update_key, update_config in module_entities["update"].items():
            topic = f"homeassistant/update/{self._device_id}/{update_key}/config"

            payload = {
                "name": update_config["name"],
                "state_topic": update_config["state_topic"],
                "command_topic": update_config["command_topic"],
                "unique_id": f"{self._device_id}_{update_key}",
                "availability_topic": self._availability_topic,
                "payload_available": "online",
                "payload_not_available": "offline",
                "device": {"identifiers": [self._device_id]},
            }
            for extra in (
                "payload_install",
                "device_class",
                "icon",
                "entity_category",
            ):
                if extra in update_config:
                    payload[extra] = update_config[extra]

            autodiscovery_messages.append({"topic": topic, "payload": payload})

        for button_key, button_config in buttons.items():
            topic = f"homeassistant/button/{self._device_id}/{button_key}/config"

            payload = {
                "name": button_config["name"],
                "command_topic": button_config["command_topic"],
                "payload_press": button_config["payload_press"],
                "icon": button_config["icon"],
                "unique_id": f"{self._device_id}_{button_key}",
                "availability_topic": self._availability_topic,
                "payload_available": "online",
                "payload_not_available": "offline",
                "device": {"identifiers": [self._device_id]},
            }
            if "entity_category" in button_config:
                payload["entity_category"] = button_config["entity_category"]

            autodiscovery_messages.append({"topic": topic, "payload": payload})

        for switch_key, switch_config in switches.items():
            topic = f"homeassistant/switch/{self._device_id}/{switch_key}/config"

            payload = {
                "name": switch_config["name"],
                "command_topic": switch_config["command_topic"],
                "state_topic": switch_config["state_topic"],
                "payload_on": switch_config["payload_on"],
                "payload_off": switch_config["payload_off"],
                "icon": switch_config["icon"],
                "unique_id": f"{self._device_id}_{switch_key}",
                "availability_topic": self._availability_topic,
                "payload_available": "online",
                "payload_not_available": "offline",
                "device": {"identifiers": [self._device_id]},
            }
            if "entity_category" in switch_config:
                payload["entity_category"] = switch_config["entity_category"]

            autodiscovery_messages.append({"topic": topic, "payload": payload})

        for datetime_key, datetime_config in datetimes.items():
            topic = f"homeassistant/datetime/{self._device_id}/{datetime_key}/config"

            payload = {
                "name": datetime_config["name"],
                "command_topic": datetime_config["command_topic"],
                "state_topic": datetime_config["state_topic"],
                "icon": datetime_config["icon"],
                "unique_id": f"{self._device_id}_{datetime_key}",
                "availability_topic": self._availability_topic,
                "payload_available": "online",
                "payload_not_available": "offline",
                "device": {"identifiers": [self._device_id]},
            }
            if "entity_category" in datetime_config:
                payload["entity_category"] = datetime_config["entity_category"]

            autodiscovery_messages.append({"topic": topic, "payload": payload})

        return autodiscovery_messages

    def publish_advertisements(self):
        """Publish all autodiscovery advertisements to Home Assistant"""
        print("Publishing Home Assistant autodiscovery advertisements...")

        advertisements = self.create_autodiscovery_config()

        for message in advertisements:
            topic = message["topic"]
            payload = json.dumps(message["payload"])

            # Publish with retain=True so Home Assistant can discover after restart
            self._mqtt_client.publish(topic, payload, retain=True, qos=1)

        print(f"Published {len(advertisements)} autodiscovery messages")

    def publish_online_status(self):
        """Publish 'online' status to availability topic"""
        self._mqtt_client.publish(
            self._availability_topic, "online", retain=True, qos=1
        )
        print("Published online status to availability topic")

    def loop(self):
        """Main loop - call this regularly from your main program loop"""
        # monotonic clock: time.time() jumps when NTP corrects the RTC, which
        # could delay or spam the hourly advertisements
        current_time = time.monotonic_ns() // 1_000_000_000

        # Check if it's time to publish advertisements (once per hour)
        if (
            self._last_advertisement_time is None
            or current_time - self._last_advertisement_time
            >= self._advertisement_interval
        ):
            self.publish_advertisements()
            self.publish_online_status()
            self._last_advertisement_time = current_time
