"""Configuration regressions using the isolated Home Assistant test runtime."""
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch

import importlib.util
import unittest

if importlib.util.find_spec("pytest_homeassistant_custom_component") is None:
    raise unittest.SkipTest("Home Assistant test runtime is not installed")

import pytest
pytest.importorskip("pytest_homeassistant_custom_component")
from homeassistant import config_entries
from pytest_homeassistant_custom_component.common import MockConfigEntry

DOMAIN = "loadmanager"
LOAD = {"name": "Heater", "entity_id": "switch.heater", "priority": 5,
        "estimated_power": 1000, "enabled": True}
CONFIG = {"name": "Loads", "power_sensor": "sensor.total", "contracted_power": 3000,
          "devices": [LOAD]}


def states(hass):
    hass.states.async_set("sensor.total", "4.2", {"unit_of_measurement": "kW"})
    hass.states.async_set("sensor.other", "100", {"unit_of_measurement": "W"})
    hass.states.async_set("switch.heater", "on")
    hass.states.async_set("switch.other", "off")
    hass.states.async_set("climate.room", "heat")


def entry(hass, options=None):
    result = MockConfigEntry(domain=DOMAIN, data=deepcopy(CONFIG), options=options or {})
    result.add_to_hass(hass)
    return result


async def test_setup_rejects_non_power_sensor_and_duplicate_load(hass):
    states(hass)
    hass.states.async_set("sensor.bad", "20", {"unit_of_measurement": "°C"})
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"],
        {"name": "Loads", "power_sensor": "sensor.bad", "contracted_power": 3000})
    assert result["errors"] == {"power_sensor": "invalid_power_sensor"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"],
        {"name": "Loads", "power_sensor": "sensor.total", "contracted_power": 3000})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], LOAD)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"add_another": True})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], LOAD)
    assert result["errors"] == {"entity_id": "duplicate_device"}


async def test_options_edit_load_preserves_settings(hass):
    states(hass)
    e = entry(hass, {"contracted_power": 4000, "timer_red_seconds": 15})
    result = await hass.config_entries.options.async_init(e.entry_id)
    assert result["type"] == "menu"
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "devices"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "choose_device"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"entity_id": "switch.heater"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {**LOAD, "priority": 10})
    assert result["type"] == "create_entry"
    assert e.options["contracted_power"] == 4000
    assert e.options["timer_red_seconds"] == 15
    assert e.options["devices"][0]["priority"] == 10


async def test_add_climate_mode_estimates(hass):
    states(hass)
    e = entry(hass)
    result = await hass.config_entries.options.async_init(e.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "devices"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "add_device"})
    result = await hass.config_entries.options.async_configure(result["flow_id"],
        {"name": "Room", "entity_id": "climate.room", "priority": 2,
         "estimated_power": 900, "power_cool": 1200, "power_dry": 400})
    assert result["type"] == "create_entry"
    assert e.options["devices"][1]["estimated_power"] == {"heat": 900, "cool": 1200, "dry": 400}


async def test_advanced_keeps_loads_and_rejects_reversed_thresholds(hass):
    states(hass)
    e = entry(hass, {"devices": [{**LOAD, "priority": 10}]})
    result = await hass.config_entries.options.async_init(e.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "advanced"})
    result = await hass.config_entries.options.async_configure(result["flow_id"],
        {"contracted_power": 3000, "yellow_factor": 1.3, "red_factor": 1.1})
    assert result["errors"] == {"base": "invalid_settings"}
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"contracted_power": 4000})
    assert result["type"] == "create_entry"
    assert e.options["devices"][0]["priority"] == 10


async def test_remove_last_load_is_blocked(hass):
    states(hass)
    e = entry(hass)
    result = await hass.config_entries.options.async_init(e.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "devices"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "remove_device"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"entity_id": "switch.heater"})
    assert result["reason"] == "last_device"
    assert len(e.data["devices"]) == 1


async def test_editing_shed_or_pending_loads_is_blocked(hass):
    states(hass)
    e = entry(hass)
    e.runtime_data = SimpleNamespace(pending_command={"entity_id": "switch.heater"}, devices_switched_off=[])
    result = await hass.config_entries.options.async_init(e.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "devices"})
    assert result["reason"] == "loads_busy"


async def test_reconfigure_overrides_old_options(hass):
    states(hass)
    e = entry(hass, {"power_sensor": "sensor.total", "contracted_power": 3000})
    with patch.object(hass.config_entries, "async_schedule_reload"):
        result = await hass.config_entries.flow.async_init(DOMAIN,
            context={"source": config_entries.SOURCE_RECONFIGURE, "entry_id": e.entry_id})
        result = await hass.config_entries.flow.async_configure(result["flow_id"],
            {"name": "Renamed", "power_sensor": "sensor.other", "contracted_power": 4000})
    assert result["reason"] == "reconfigure_successful"
    assert e.options["power_sensor"] == "sensor.other"
    assert e.options["contracted_power"] == 4000
    assert e.title == "Renamed"


async def test_remove_one_of_two_loads_preserves_advanced_settings(hass):
    states(hass)
    e = entry(hass, {"timer_red_seconds": 20, "devices": [LOAD, {**LOAD, "entity_id": "switch.other", "name": "Other"}]})
    result = await hass.config_entries.options.async_init(e.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "devices"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "remove_device"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"entity_id": "switch.other"})
    assert result["type"] == "create_entry"
    assert e.options["devices"] == [LOAD]
    assert e.options["timer_red_seconds"] == 20


async def test_recovery_flow_requires_confirmation_and_master_off(hass):
    states(hass)
    e = entry(hass)
    assert await hass.config_entries.async_setup(e.entry_id)
    await hass.async_block_till_done()
    c = e.runtime_data
    await c.async_set_active(True)
    c.pending_command = {"entity_id": "switch.heater", "target": "off", "expected_state": "off", "power": 1000}
    result = await hass.config_entries.options.async_init(e.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "recovery"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"confirm": False})
    assert result["errors"] == {"base": "confirm_required"}
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"confirm": True})
    assert result["errors"] == {"base": "disable_first"}
    await c.async_set_active(False)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"confirm": True})
    assert result["reason"] == "recovery_complete"
    assert c.pending_command is None
    assert c.is_active is False
    assert c.event_log.events == []
