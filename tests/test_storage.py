import json

import pytest

import storage
from storage import ConfigError, parse_color


@pytest.mark.parametrize("value,expected", [
    ("#42f7f7", 0x42F7F7), ("42F7F7", 0x42F7F7), ("0x42f7f7", 0x42F7F7), ("#fff", 0xFFFFFF),
    (0x123456, 0x123456),
])
def test_parse_color_valid(value, expected):
    assert parse_color(value) == expected


@pytest.mark.parametrize("value", ["", "red", "#12345", None, True, -1, 0x1000000, "#gggggg"])
def test_parse_color_invalid_falls_back(value):
    assert parse_color(value, default=7) == 7


@pytest.mark.parametrize("name", ["..", "../x", "a/b", "", "a b", "x" * 65])
def test_bad_panel_names_rejected(name):
    with pytest.raises(ConfigError):
        storage.panel_path(name)


@pytest.mark.parametrize("name", ["../x.json", "x.py", "x", "a/b.json"])
def test_bad_config_names_rejected(name):
    with pytest.raises(ConfigError):
        storage.config_path(name)


def test_all_shipped_configs_load(data_dir):
    assert storage.list_panels() == ["billing", "general", "main", "people", "support"]
    for panel in storage.list_panels():
        storage.load_panel(panel)
    assert "receipt_config.json" in storage.list_configs()
    for name in storage.list_configs():
        storage.load_config(name)


def test_panel_lookup_is_case_insensitive(data_dir):
    assert storage.load_panel("Billing") == storage.load_panel("billing")


def test_save_json_is_atomic_and_leaves_no_temp_files(data_dir):
    path = storage.config_path("new.json")
    storage.save_json(path, {"a": 1})
    assert json.load(open(path)) == {"a": 1}
    assert not [p for p in (data_dir / "configs").iterdir() if p.name.startswith(".tmp-")]


def test_form_fields_accepts_old_key():
    assert storage.form_fields({"form_options": [{"label": "A"}, {"label": ""}]}) == [{"label": "A"}]
    assert storage.form_fields({"form_fields": [{"label": "B"}], "form_options": [{"label": "A"}]}) == [{"label": "B"}]
    assert storage.form_fields({}) == []
