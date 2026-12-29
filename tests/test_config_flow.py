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


def overview_input(result, **changes):
    schema = result["data_schema"]
    values = schema({str(k): {} for k in schema.schema if str(k).startswith("load_")})
    values.update(changes)
    return values


async def overview(hass, e):
    result = await hass.config_entries.options.async_init(e.entry_id)
    return await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "devices"})


async def test_load_icon_selector_and_clear(hass):
    states(hass)
    e = entry(hass)
    submit = hass.config_entries.options.async_configure
    original = hass.states.get("switch.heater")
    previous = None
    for changes in ({"icon": "mdi:radiator"}, {"icon": "mdi:water-boiler"}, {},
                    {"icon": "mdi:fan"}, {"icon": ""}):
        result = await overview(hass, e)
        fid = result["flow_id"]
        form = await submit(fid, overview_input(result, action="advanced", advanced_device="switch.heater"))
        field, selector = next((k, v) for k, v in form["data_schema"].schema.items() if str(k) == "icon")
        assert selector.selector_type == "icon"
        assert (field.description or {}).get("suggested_value") == previous
        values = {"name": "Heater", "entity_id": "switch.heater", "estimated_power": 1000}
        if not previous:
            invalid = await submit(fid, {**values, "icon": "bad icon"})
            assert invalid["errors"] == {"icon": "invalid_icon"}
        result = await submit(fid, {**values, **changes})
        assert result["step_id"] == "devices"
        assert e.options.get("devices", [LOAD])[0].get("icon") == previous
        await submit(fid, overview_input(result))
        previous = changes.get("icon") or None
        saved = e.options["devices"][0]
        assert saved.get("icon") == previous
        assert ("icon" in saved) == bool(previous)
        assert saved["estimated_power"] == 1000 and saved["priority"] == 1
        assert hass.states.get("switch.heater") is original


async def test_options_overview_reorders_and_preserves_settings(hass):
    states(hass)
    other = {**LOAD, "entity_id": "switch.other", "name": "Other", "priority": 9}
    e = entry(hass, {"contracted_power": 4000, "timer_red_seconds": 15, "devices": [LOAD, other]})
    result = await overview(hass, e)
    values = overview_input(result)
    values["load_2"].update(priority=1, enabled=False, name="Backup")
    result = await hass.config_entries.options.async_configure(result["flow_id"], values)
    assert result["type"] == "create_entry"
    assert e.options["contracted_power"] == 4000
    assert e.options["timer_red_seconds"] == 15
    assert [(d["name"], d["priority"], d["enabled"]) for d in e.options["devices"]] == [
        ("Backup", 1, False), ("Heater", 2, True)]


async def test_add_climate_mode_estimates_stays_draft_until_save(hass):
    states(hass)
    e = entry(hass)
    result = await overview(hass, e)
    result = await hass.config_entries.options.async_configure(result["flow_id"], overview_input(result, action="add"))
    result = await hass.config_entries.options.async_configure(result["flow_id"],
        {"name": "Room", "entity_id": "climate.room", "priority": 2,
         "estimated_power": 900, "power_cool": 1200, "power_dry": 400, "icon": "mdi:air-conditioner"})
    assert result["step_id"] == "devices"
    assert "devices" not in e.options
    result = await hass.config_entries.options.async_configure(result["flow_id"], overview_input(result))
    assert e.options["devices"][1]["icon"] == "mdi:air-conditioner"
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
    result = await overview(hass, e)
    result = await hass.config_entries.options.async_configure(result["flow_id"],
        overview_input(result, action="advanced", advanced_device="switch.heater"))
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"name": "Heater", "entity_id": "switch.heater", "remove": True})
    assert result["errors"] == {"base": "last_device"}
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
    result = await overview(hass, e)
    result = await hass.config_entries.options.async_configure(result["flow_id"],
        overview_input(result, action="advanced", advanced_device="switch.other"))
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"name": "Other", "entity_id": "switch.other", "remove": True})
    result = await hass.config_entries.options.async_configure(result["flow_id"], overview_input(result))
    assert result["type"] == "create_entry"
    assert e.options["devices"] == [{**LOAD, "priority": 1}]
    assert e.options["timer_red_seconds"] == 20


async def test_concurrent_editor_cannot_overwrite_saved_loads(hass):
    states(hass)
    e = entry(hass)
    first = await overview(hass, e)
    second = await overview(hass, e)
    values = overview_input(first)
    values["load_1"]["enabled"] = False
    await hass.config_entries.options.async_configure(first["flow_id"], values)
    result = await hass.config_entries.options.async_configure(second["flow_id"], overview_input(second))
    assert result["reason"] == "configuration_changed"
    assert e.options["devices"][0]["enabled"] is False


async def test_migration_adopts_new_order_once_without_losing_options(hass):
    from custom_components.loadmanager import async_migrate_entry
    states(hass)
    e = entry(hass, {"devices": [{**LOAD, "priority": 4}, {**LOAD, "entity_id": "switch.other", "priority": 1}], "contracted_power": 2500})
    assert await async_migrate_entry(hass, e)
    assert e.version == 3
    assert [(d["entity_id"], d["priority"]) for d in e.options["devices"]] == [("switch.other", 1), ("switch.heater", 2)]
    assert e.options["contracted_power"] == 2500
    assert await async_migrate_entry(hass, e)
    assert e.options["devices"][0]["entity_id"] == "switch.other"


async def test_recovery_flow_requires_confirmation_and_master_off(hass):
    states(hass)
    e = entry(hass)
    assert await hass.config_entries.async_setup(e.entry_id)
    await hass.async_block_till_done()
    c = e.runtime_data
    await c.async_set_active(True)
    c.pending_commands["switch.heater"] = {"entity_id": "switch.heater", "target": "off", "expected_state": "off", "power": 1000}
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

async def test_overview_rejects_empty_names_and_busy_save(hass):
    states(hass)
    e = entry(hass)
    result = await overview(hass, e)
    values = overview_input(result)
    values['load_1']['name'] = '  '
    result = await hass.config_entries.options.async_configure(result['flow_id'], values)
    assert result['errors'] == {'base': 'empty_name'}
    e.runtime_data = SimpleNamespace(pending_command=None, devices_switched_off=['switch.heater'])
    result = await hass.config_entries.options.async_configure(result['flow_id'], overview_input(result))
    assert result['reason'] == 'loads_busy'


async def test_translations_load_for_native_entities_and_overview_sections(hass):
    from homeassistant.helpers.translation import async_get_translations
    states(hass)
    e = entry(hass)
    assert await hass.config_entries.async_setup(e.entry_id)
    await hass.async_block_till_done()
    it = await async_get_translations(hass, 'it', 'entity', {DOMAIN})
    en = await async_get_translations(hass, 'en', 'entity', {DOMAIN})
    assert it['component.loadmanager.entity.sensor.zone.state.green'] == 'Consumo regolare'
    assert en['component.loadmanager.entity.sensor.zone.state.green'] == 'Normal consumption'
    assert it['component.loadmanager.entity.event.events.state_attributes.event_type.state.shed'] == 'Carico distaccato'
    assert en['component.loadmanager.entity.sensor.last_event.state.restored'] == 'Load restored'
    options = await async_get_translations(hass, 'it', 'options', {DOMAIN})
    assert options['component.loadmanager.options.step.devices.sections.load_1.data.enabled'] == 'Gestito'
    assert options['component.loadmanager.options.step.devices.sections.load_100.name'] == '{load_100}'


async def test_advanced_entity_replacement_does_not_duplicate_load(hass):
    states(hass)
    e = entry(hass)
    result = await overview(hass, e)
    result = await hass.config_entries.options.async_configure(result['flow_id'],
        overview_input(result, action='advanced', advanced_device='switch.heater'))
    result = await hass.config_entries.options.async_configure(result['flow_id'],
        {'name': 'Replacement', 'entity_id': 'switch.other', 'estimated_power': 2000})
    result = await hass.config_entries.options.async_configure(result['flow_id'], overview_input(result))
    assert len(e.options['devices']) == 1
    assert e.options['devices'][0]['entity_id'] == 'switch.other'
    assert e.options['devices'][0]['priority'] == 1


async def test_fractional_order_is_rejected_without_saving(hass):
    states(hass)
    e = entry(hass, {'devices': [LOAD, {**LOAD, 'entity_id': 'switch.other', 'priority': 9}]})
    result = await overview(hass, e)
    values = overview_input(result)
    values['load_1']['priority'] = 1.5
    result = await hass.config_entries.options.async_configure(result['flow_id'], values)
    assert result['errors'] == {'base': 'invalid_order'}
    assert e.options['devices'][0]['priority'] == 5


async def test_duration_in_advanced_settings(hass):
    states(hass)
    e = entry(hass, {"devices": [LOAD]})
    options = hass.config_entries.options
    flow = await options.async_init(e.entry_id)
    fid = flow["flow_id"]
    await options.async_configure(fid, {"next_step_id": "advanced"})
    result = await options.async_configure(fid, {"contracted_power": 1000, "hysteresis": 120})
    assert result["errors"] == {"base": "invalid_hysteresis"}
    result = await options.async_configure(fid, {"contracted_power": 1000, "hysteresis": 100,
                                                "suspension_minutes": 45, "max_power_age": 90})
    assert result["type"] == "create_entry"
    assert e.options["suspension_minutes"] == 45 and e.options["max_power_age"] == 90


@pytest.mark.parametrize(("minutes", "seconds"), [(0, 0), (1, 60), (1.5, 90), (1.99, 120)])
async def test_migrate_restore_duration_once(hass, minutes, seconds):
    from custom_components.loadmanager import async_migrate_entry
    e = MockConfigEntry(domain=DOMAIN, version=2, data={**CONFIG, "delay_restore_minutes": 2},
                        options={"delay_restore_minutes": minutes, "suspension_minutes": 45})
    e.add_to_hass(hass)
    for _ in range(2):
        assert await async_migrate_entry(hass, e)
        assert e.version == 3
        assert e.data["delay_restore_seconds"] == 120
        assert "delay_restore_minutes" not in e.data
        assert e.options == {"delay_restore_seconds": seconds, "suspension_minutes": 45}


async def test_whole_durations_in_advanced_and_protection(hass):
    states(hass)
    e = entry(hass)
    options = hass.config_entries.options
    fid = (await options.async_init(e.entry_id))["flow_id"]
    await options.async_configure(fid, {"next_step_id": "advanced"})
    keys = ("delay_restore_seconds", "timer_red_seconds", "timer_yellow_seconds",
            "loop_interval_seconds", "delay_between_switchoff", "exponential_pause_base", "max_power_age")
    result = await options.async_configure(fid, dict.fromkeys(keys, 19.5))
    assert result["errors"] == dict.fromkeys(keys, "whole_duration")
    result = await options.async_configure(fid, {"suspension_minutes": 1.5})
    assert result["errors"] == {"suspension_minutes": "whole_duration"}
    result = await options.async_configure(fid, {"delay_restore_seconds": 90, "suspension_minutes": 60})
    assert result["type"] == "create_entry"
    assert e.options["delay_restore_seconds"] == 90


async def test_protection_enabled_by_default_with_one_hour(hass):
    states(hass)
    e = entry(hass)
    options = hass.config_entries.options
    fid = (await options.async_init(e.entry_id))["flow_id"]
    form = await options.async_configure(fid, {"next_step_id": "advanced"})
    assert "cycle_protection" not in form["data_schema"].schema
    assert "suspension_minutes" in form["data_schema"].schema
    result = await options.async_configure(fid, {})
    assert result["type"] == "create_entry"
    assert "cycle_protection" not in e.options
    assert e.options["suspension_minutes"] == 60


async def test_upgrade_removes_disabled_flag_and_preserves_duration(hass):
    states(hass)
    e = MockConfigEntry(domain=DOMAIN, version=3, minor_version=1,
                        data={**CONFIG, "cycle_protection": False},
                        options={"cycle_protection": False, "suspension_minutes": 45})
    e.add_to_hass(hass)
    assert await hass.config_entries.async_setup(e.entry_id)
    assert e.minor_version == 3
    assert "cycle_protection" not in e.data
    assert e.options == {"suspension_minutes": 45}
    assert "cycle_protection" not in e.runtime_data.config


@pytest.mark.parametrize(("power", "expected"), [(3000, 50), (300, 30)])
async def test_migration_corrects_only_hysteresis(hass, power, expected):
    states(hass)
    e = MockConfigEntry(domain=DOMAIN, version=3, minor_version=2,
        data={**CONFIG, "contracted_power": power},
        options={"hysteresis": 4200, "timer_red_seconds": 90})
    e.add_to_hass(hass)
    assert await hass.config_entries.async_setup(e.entry_id)
    assert e.options == {"hysteresis": expected, "timer_red_seconds": 90}
    assert e.runtime_data.state_manager.hysteresis == expected
    assert e.runtime_data.settings_warnings == ["timer_red_seconds (1–60)"]


async def test_timer_limits_and_order(hass):
    from custom_components.loadmanager.config_flow import _advanced_schema, _global_errors
    from custom_components.loadmanager.validation import LIMITS
    import voluptuous as vol
    schema = _advanced_schema(CONFIG)
    for key, (low, high) in LIMITS.items():
        for value in (low-1, high+1):
            with pytest.raises(vol.Invalid):
                schema({key: value})
        for value in (low, high):
            assert schema({key: value})[key] == value
    assert _global_errors(hass, {**CONFIG, "timer_red_seconds": 30,
        "timer_yellow_seconds": 20}) == {"base": "timer_order"}


async def test_contract_reduction_offers_hysteresis_in_same_form(hass):
    states(hass)
    e = entry(hass, {"hysteresis": 200})
    flow = hass.config_entries.flow
    values = {"name": "Loads", "power_sensor": "sensor.total", "contracted_power": 300}
    with patch.object(hass.config_entries, "async_schedule_reload"):
        result = await flow.async_init(DOMAIN,
            context={"source": config_entries.SOURCE_RECONFIGURE, "entry_id": e.entry_id})
        fid = result["flow_id"]
        result = await flow.async_configure(fid, values)
        assert result["errors"] == {"base": "invalid_hysteresis"}
        assert "hysteresis" in result["data_schema"].schema
        result = await flow.async_configure(fid, {**values, "hysteresis": 30})
        assert result["reason"] == "reconfigure_successful"
        assert e.options["hysteresis"] == 30


@pytest.mark.parametrize("full", [True, False])
async def test_guided_recovery_only_when_needed(hass, full):
    states(hass)
    e = entry(hass)
    assert await hass.config_entries.async_setup(e.entry_id)
    c = e.runtime_data
    options = hass.config_entries.options
    result = await options.async_init(e.entry_id)
    assert "repair" not in result["menu_options"]
    options.async_abort(result["flow_id"])
    if full:
        c.storage_locked = c.storage_error = True
    else:
        await c.async_set_active(True)
        c.restore_blocks["switch.heater"] = "protected"
        c.devices_switched_off.append("switch.heater")
        c.suspended["switch.heater"] = 2000000000
    result = await options.async_init(e.entry_id)
    assert "repair" in result["menu_options"]
    fid = result["flow_id"]
    result = await options.async_configure(fid, {"next_step_id": "repair"})
    if not full:
        result = await options.async_configure(fid, {"load": "switch.heater"})
    assert result["step_id"] == "confirm_repair"
    result = await options.async_configure(fid, {"confirm": False})
    assert result["errors"] == {"base": "repair_confirm"}
    assert c.repair_targets
    result = await options.async_configure(fid, {"confirm": True})
    assert result["reason"] == "repair_complete"
    assert not c.is_active and not c.repair_targets and not c.devices_switched_off
    assert hass.states.get("switch.heater").state == "on"
    if not full:
        assert c.suspended["switch.heater"] == 2000000000
    assert await hass.config_entries.async_reload(e.entry_id)
    assert not e.runtime_data.is_active
    assert not e.runtime_data.repair_targets


@pytest.mark.parametrize(("key", "good"), [("loop_interval_seconds", 5),
    ("contracted_power", 3000), ("timer_yellow_seconds", 100), ("suspension_minutes", 60)])
async def test_fix_malformed_configuration(hass, key, good):
    states(hass)
    e = entry(hass, {key: "oops"})
    assert await hass.config_entries.async_setup(e.entry_id)
    c = e.runtime_data
    assert key in c.config_errors
    await c.async_set_active(True)
    assert not c.is_active and e.options[key] == "oops"
    options = hass.config_entries.options
    result = await options.async_init(e.entry_id)
    assert result["step_id"] == "fix_settings"
    await options.async_configure(result["flow_id"], {key: good})
    await hass.async_block_till_done()
    assert e.options[key] == good
    assert not e.runtime_data.config_errors


async def test_new_load_needs_power_source(hass):
    states(hass)
    flow = hass.config_entries.flow
    result = await flow.async_init(DOMAIN, context={"source": "user"})
    fid = result["flow_id"]
    await flow.async_configure(fid, {"name": "Test", "power_sensor": "sensor.total", "contracted_power": 3000})
    result = await flow.async_configure(fid, {**LOAD, "estimated_power": 0})
    assert result["errors"] == {"estimated_power": "missing_estimate"}
    result = await flow.async_configure(fid, {**LOAD, "estimated_power": 0, "power_sensor": "sensor.other"})
    assert result["step_id"] == "add_another"


@pytest.mark.parametrize("bad", [{"name": 42}, {"priority": 0}, {"priority": 101},
                                  {"estimated_power": {"invalid_mode": 200}}])
async def test_fix_device_with_guided_editor(hass, bad):
    states(hass)
    other = {**LOAD, "entity_id": "switch.other", "priority": 2}
    e = entry(hass, {"devices": [{**LOAD, **bad}, other]})
    assert await hass.config_entries.async_setup(e.entry_id)
    options = hass.config_entries.options
    result = await options.async_init(e.entry_id)
    assert result["step_id"] == "fix_device"
    await options.async_configure(result["flow_id"], {**LOAD, "priority": 1})
    await hass.async_block_till_done()
    assert not e.runtime_data.config_errors
    assert e.options["devices"][1] == other


@pytest.mark.parametrize("domain", ["switch", "climate", "input_boolean"])
@pytest.mark.parametrize("formats", ["both_legacy", "first_legacy", "second_legacy"])
async def test_guided_repair_duplicate_legacy_id(hass, domain, formats):
    states(hass)
    entity = f"{domain}.room"
    hass.states.async_set(entity, "heat" if domain == "climate" else "on")
    current = {**LOAD, "entity_id": entity}
    legacy = {**current, domain: entity}
    del legacy["entity_id"]
    first = current if formats == "second_legacy" else legacy
    second = current if formats == "first_legacy" else legacy
    e = entry(hass, {"devices": [first, {**second, "estimated_power": 0}]})
    assert await hass.config_entries.async_setup(e.entry_id)
    options = hass.config_entries.options
    result = await options.async_init(e.entry_id)
    assert result["step_id"] == "fix_device"
    assert result["description_placeholders"]["position"] == "2"
    result = await options.async_configure(result["flow_id"], current)
    assert result["errors"] == {"entity_id": "duplicate_device"}
    other = {**LOAD, "entity_id": "switch.other", "priority": 2}
    result = await options.async_configure(result["flow_id"], {**other, "estimated_power": 0})
    assert result["errors"] == {"estimated_power": "missing_estimate"}
    await options.async_configure(result["flow_id"], other)
    await hass.async_block_till_done()
    assert not e.runtime_data.config_errors
    assert [row["entity_id"] for row in e.options["devices"]] == [entity, "switch.other"]


async def test_estimate_alert_clears_after_options_reload(hass):
    states(hass)
    e = entry(hass, {"devices": [{**LOAD, "estimated_power": 0}]})
    assert await hass.config_entries.async_setup(e.entry_id)
    old = e.runtime_data
    assert "estimate" in old._alerts
    hass.config_entries.async_update_entry(e, options={"devices": [LOAD]})
    await hass.async_block_till_done()
    assert e.runtime_data is not old
    assert "estimate" not in e.runtime_data._alerts


async def test_selected_icon_survives_reload_and_restores_entity_fallback(hass):
    states(hass)
    e = entry(hass)
    assert await hass.config_entries.async_setup(e.entry_id)
    for value in ("mdi:radiator", None):
        old = e.runtime_data
        devices = [{**LOAD, "icon": value} if value else dict(LOAD)]
        hass.config_entries.async_update_entry(e, options={"devices": devices})
        await hass.async_block_till_done()
        assert e.runtime_data is not old
        assert e.runtime_data.managed_loads[0]["icon"] == value
        assert hass.states.get("switch.heater").attributes.get("icon") is None
