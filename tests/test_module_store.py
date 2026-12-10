# SPDX-FileCopyrightText: 2026 John Romkey
#
# SPDX-License-Identifier: MIT

"""Unit tests for ModuleStore persistence to flash."""

import json

import pytest
import storage

from give_me_a_sign.module import ModuleStore

TIMEZONE = {
    "timezone": "America/Los_Angeles",
    "transitions": [{"timestamp": 100, "offset": -28800}],
}


@pytest.fixture(name="save_file")
def _save_file(tmp_path, monkeypatch):
    path = tmp_path / "data.json"
    monkeypatch.setattr(ModuleStore, "SAVE_FILE", str(path))
    storage.reset()
    return path


def test_persistent_key_survives_a_restart(save_file):
    store = ModuleStore(persistent_keys=("timezone",))
    store.set_item("timezone", TIMEZONE)

    restarted = ModuleStore(persistent_keys=("timezone",))
    assert restarted.get_item("timezone") == TIMEZONE
    # restored data must not look freshly received
    assert restarted.is_updated("timezone") is False


def test_save_leaves_flash_read_only_again(save_file):
    ModuleStore(persistent_keys=("timezone",)).set_item("timezone", TIMEZONE)
    assert storage.remount_calls == [("/", False), ("/", True)]


def test_non_persistent_key_is_not_written(save_file):
    store = ModuleStore(persistent_keys=("timezone",))
    store.set_item("weather", {"temperature": 70})
    assert not save_file.exists()


def test_stores_sharing_the_file_keep_each_others_keys(save_file):
    ModuleStore(persistent_keys=("timezone",)).set_item("timezone", TIMEZONE)
    ModuleStore(persistent_keys=("ota",)).set_item("ota", {"url": "x"})

    saved = json.loads(save_file.read_text())
    assert saved["timezone"]["data"] == TIMEZONE
    assert saved["ota"]["data"] == {"url": "x"}


def test_refused_remount_is_reported(save_file, monkeypatch, capsys):
    def refuse(path, readonly):
        raise RuntimeError("Cannot remount path when visible via USB.")

    monkeypatch.setattr(storage, "remount", refuse)
    ModuleStore(persistent_keys=("timezone",)).set_item("timezone", TIMEZONE)

    assert not save_file.exists()
    assert "visible via USB" in capsys.readouterr().out


def test_failed_write_is_reported_and_flash_made_read_only(
    save_file, monkeypatch, capsys
):
    monkeypatch.setattr(ModuleStore, "SAVE_FILE", str(save_file.parent / "no" / "x"))
    ModuleStore(persistent_keys=("timezone",)).set_item("timezone", TIMEZONE)

    assert "write:" in capsys.readouterr().out
    assert storage.remount_calls == [("/", False), ("/", True)]


def test_successful_save_is_reported(save_file, capsys):
    ModuleStore(persistent_keys=("timezone",)).set_item("timezone", TIMEZONE)
    assert "store: saved timezone" in capsys.readouterr().out
