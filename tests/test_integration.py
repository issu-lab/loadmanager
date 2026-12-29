"""Home Assistant runtime smoke test (requires pytest-homeassistant-custom-component).

Run with a temp target that has pytest + pytest-homeassistant-custom-component:

  PYTHONPATH=<ha-test-libs>:<draft>/custom_components python3 -m pytest tests/test_integration.py
"""

from __future__ import annotations

import importlib.util
import unittest

if importlib.util.find_spec("pytest_homeassistant_custom_component") is None:
    raise unittest.SkipTest("Home Assistant test runtime is not installed")

import pytest

pytest.importorskip("pytest_homeassistant_custom_component")

from homeassistant.core import HomeAssistant  # noqa: E402
from homeassistant.helpers import entity_registry as er  # noqa: E402
from pytest_homeassistant_custom_component.common import MockConfigEntry  # noqa: E402

DOMAIN = "loadmanager"

CONFIG = {
    "power_sensor": "sensor.house_power",
    "contracted_power": 3000,
    "timer_red_seconds": 10,
    "timer_yellow_seconds": 100,
    "delay_between_switchoff": 5,
    "delay_restore_minutes": 1,
    "exponential_pause_base": 5,
    "loop_interval_seconds": 5,
    "devices": [],
}


async def test_setup_creates_native_entities(hass: HomeAssistant) -> None:
    hass.states.async_set("sensor.house_power", "100", {"unit_of_measurement": "W"})
    entry = MockConfigEntry(domain=DOMAIN, data=dict(CONFIG))
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    registry = er.async_get(hass)
    ours = [e for e in registry.entities.values() if e.config_entry_id == entry.entry_id]
    domains = sorted(e.domain for e in ours)
    # 11 sensors + 2 switches + 1 event
    assert domains == ["event"] + ["sensor"] * 11 + ["switch"] * 2, domains

    unique_ids = {e.unique_id for e in ours}
    assert f"{entry.entry_id}_zone" in unique_ids
    assert f"{entry.entry_id}_real_power" in unique_ids
    assert f"{entry.entry_id}_average_power" in unique_ids
    assert f"{entry.entry_id}_shed_devices" in unique_ids
    assert f"{entry.entry_id}_last_event" in unique_ids
    assert f"{entry.entry_id}_automation" in unique_ids
    assert f"{entry.entry_id}_aggressive" in unique_ids
    assert f"{entry.entry_id}_events" in unique_ids

    # no AppDaemon, no MQTT dependency
    assert entry.runtime_data is not None


async def test_unavailable_power_sensor_pauses_without_switching(hass: HomeAssistant) -> None:
    hass.states.async_set("sensor.house_power", "unavailable", {"unit_of_measurement": "W"})
    entry = MockConfigEntry(domain=DOMAIN, data=dict(CONFIG))
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    controller = entry.runtime_data
    assert controller.is_active is False
    await controller.async_set_active(True)
    await controller.async_tick()
    assert controller.zone == "unavailable"
    assert controller.devices_switched_off == []
    assert controller.real_power is None


async def test_unload(hass: HomeAssistant) -> None:
    hass.states.async_set("sensor.house_power", "100", {"unit_of_measurement": "W"})
    entry = MockConfigEntry(domain=DOMAIN, data=dict(CONFIG))
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def test_aggressive_switch_derives_from_normal(hass: HomeAssistant) -> None:
    hass.states.async_set("sensor.house_power", "100", {"unit_of_measurement": "W"})
    entry = MockConfigEntry(domain=DOMAIN, data=dict(CONFIG))
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    controller = entry.runtime_data
    sm = controller.state_manager
    normal_y, normal_r = sm.yellow_threshold, sm.red_threshold
    normal_ty, normal_tr = sm.timer_yellow_seconds, sm.timer_red_seconds

    assert controller.mode == "normal"
    await controller.async_set_aggressive(True)
    await hass.async_block_till_done()

    assert controller.aggressive is True
    assert controller.mode == "aggressive"
    assert sm.yellow_threshold < normal_y          # 3150 < 3300
    assert sm.red_threshold < normal_r             # 3450 < 3990
    assert sm.timer_yellow_seconds <= normal_ty    # /3 + floor
    assert sm.timer_red_seconds <= normal_tr
    # restoration untouched
    assert controller.restore_logic.delay_restore_seconds == 60
    assert controller.restore_logic.exponential_pause_base == 5

    await controller.async_set_aggressive(False)
    assert controller.mode == "normal"
    assert sm.yellow_threshold == normal_y and sm.timer_yellow_seconds == normal_ty


async def test_real_state_confirmation_controls_shed_bookkeeping(hass: HomeAssistant) -> None:
    """Use actual HA service/state machinery, with no physical device."""
    hass.states.async_set("sensor.house_power", "100", {"unit_of_measurement": "W"})
    hass.states.async_set("switch.simulated", "on")
    data = {**CONFIG, "devices": [{"name": "Simulated", "entity_id": "switch.simulated", "estimated_power": 1000}]}
    entry = MockConfigEntry(domain=DOMAIN, data=data)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    controller = entry.runtime_data
    await controller.async_set_active(True)
    calls = []

    async def accept_without_feedback(call):
        calls.append(call)

    hass.services.async_register("switch", "turn_off", accept_without_feedback)
    await controller._switch_off_step()
    assert controller.pending_command is not None
    assert controller.devices_switched_off == []
    assert controller.event_log.events == []
    await controller._switch_off_step()
    await hass.async_block_till_done()
    assert len(calls) == 1
    hass.states.async_set("switch.simulated", "off")
    await controller.async_tick()
    await hass.async_block_till_done()
    assert controller.pending_command is None
    assert controller.devices_switched_off == ["switch.simulated"]
    assert controller.event_log.events[0].type == "DISTACCO"


async def test_real_runtime_does_not_restore_using_zero_watts(hass: HomeAssistant) -> None:
    hass.states.async_set("sensor.house_power", "2.9", {"unit_of_measurement": "kW"})
    hass.states.async_set("sensor.simulated_power", "0", {"unit_of_measurement": "W"})
    hass.states.async_set("switch.simulated", "off")
    data = {**CONFIG, "startup_limit": 0, "devices": [{"name": "Simulated", "entity_id": "switch.simulated",
        "power_sensor": "sensor.simulated_power", "estimated_power": 1000}]}
    entry = MockConfigEntry(domain=DOMAIN, data=data)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    controller = entry.runtime_data
    await controller.async_set_active(True)
    controller.devices_switched_off = ["switch.simulated"]
    controller.restore_logic.ready_since["switch.simulated"] = 0
    calls = []

    async def record(call):
        calls.append(call)

    hass.services.async_register("switch", "turn_on", record)
    await controller.async_tick()
    await hass.async_block_till_done()
    assert controller.real_power == 2900
    assert calls == []
    assert controller.devices_switched_off == ["switch.simulated"]


async def test_enum_states_countdown_and_event_reason(hass):
    from custom_components.loadmanager.core import Event, Device
    from custom_components.loadmanager.sensor import ZoneSensor, LastEventSensor, DisconnectionCountdownSensor
    from homeassistant.helpers import entity_registry as er
    hass.states.async_set('sensor.house_power', '100', {'unit_of_measurement': 'W'})
    entry = MockConfigEntry(domain=DOMAIN, version=2, data=dict(CONFIG))
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    c = entry.runtime_data
    zone, last, timer = ZoneSensor(c), LastEventSensor(c), DisconnectionCountdownSensor(c)
    c.zone = 'unavailable'
    assert zone.native_value == 'power_unavailable'
    assert last.native_value == 'none'
    c.is_active = True
    c.zone = 'yellow'
    c.normalized_power = 3600
    c.state_manager.yellow_timer = 35
    assert timer.native_value == 0
    hass.states.async_set("switch.heater", "on")
    c.devices.append(Device(entity_id="switch.heater", name="Heater", entity_type="switch", priority=1))
    assert timer.native_value == 65
    c.pending_commands['switch.heater'] = {'entity_id': 'switch.heater', 'target': 'off'}
    assert timer.native_value == 0
    c.pending_commands.clear()
    c.event_log.add(Event(1000, 'DISTACCO', 'Heater', 1, 1500, 'yellow_threshold'))
    c._notify_entities()
    await hass.async_block_till_done()
    assert last.native_value == 'shed'
    assert last.extra_state_attributes['reason'] == 'yellow_threshold'
    registry = er.async_get(hass)
    entity_id = next(x.entity_id for x in registry.entities.values() if x.unique_id == f'{entry.entry_id}_events')
    event = hass.states.get(entity_id)
    assert event.attributes['event_type'] == 'shed'
    assert event.attributes['reason'] == 'yellow_threshold'


async def test_restore_progress_and_visible_intervention(hass, monkeypatch):
    """Diagnostics mirror gates, preserve timers, and explain indefinite waits."""
    from custom_components.loadmanager.core import Event
    from custom_components.loadmanager.sensor import (
        RestorationCountdownSensor, RestorationStatusSensor,
        InterventionDetailSensor, DisconnectionCountdownSensor,
    )
    hass.states.async_set('sensor.house_power', '100', {'unit_of_measurement': 'W'})
    hass.states.async_set('switch.heater', 'off')
    entry = MockConfigEntry(domain=DOMAIN, version=2, data={**CONFIG, 'devices': [{'entity_id': 'switch.heater', 'name': 'Heater', 'priority': 1, 'estimated_power': 1500, 'enabled': True}]})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    c = entry.runtime_data
    timer, status = RestorationCountdownSensor(c), RestorationStatusSensor(c)
    detail = InterventionDetailSensor(c)
    assert timer.native_value == 0
    assert status.native_value == 'off'
    assert DisconnectionCountdownSensor(c).native_value == 0
    c.is_active = True
    c.zone = 'green'
    c.normalized_power = c.average_power = 100
    assert status.native_value == 'idle'
    device = c.devices[0]
    hass.states.async_set(device.entity_id, 'off')
    c.devices_switched_off.append(device.entity_id)
    from types import SimpleNamespace
    monkeypatch.setattr('custom_components.loadmanager.restoration.time', SimpleNamespace(time=lambda: 1000, monotonic=lambda: 1000))
    c.restore_logic.report_switch_off(device, 998)
    assert status.native_value == 'backoff'
    assert timer.native_value == 3
    c.normalized_power = c.contracted_power
    assert status.native_value == "backoff"
    assert status.extra_state_attributes["missing_w"] is None
    c.normalized_power = 100
    assert c.restore_logic.ready_since == {}
    c.restore_logic.rejection_history[device.entity_id]['timestamp'] = 900
    assert status.native_value == 'checking'
    assert timer.native_value == 0
    c.restore_logic.ready_since[device.entity_id] = 980
    assert timer.native_value == 40
    assert status.native_value == 'countdown'
    c.normalized_power = c.contracted_power
    assert status.native_value == 'waiting_power'
    assert timer.native_value == 0
    assert c.restore_logic.ready_since[device.entity_id] == 980
    c.normalized_power = 100
    c.zone = 'unavailable'
    assert status.native_value == 'power_unavailable'
    assert timer.native_value == 0
    c.zone = 'green'
    hass.states.async_set(device.entity_id, 'unavailable')
    assert status.native_value == 'load_unavailable'
    c.pending_commands[device.entity_id] = {'entity_id': device.entity_id, 'target': 'on'}
    assert status.native_value == 'pending_command'
    assert timer.native_value == 0
    c.pending_commands.clear()
    c.event_log.add(Event(1000, 'DISTACCO', 'Heater', 1, 1500, 'red_threshold'))
    hass.config.language = 'it'
    assert 'Distacco: Heater' in detail.native_value
    assert 'ordine 1' in detail.native_value
    assert 'soglia rossa' in detail.native_value
    hass.config.language = 'fr'
    assert 'Disconnected: Heater' in detail.native_value
    assert 'red threshold' in detail.native_value
    c._notify_entities()
    await hass.async_block_till_done()
    from homeassistant.helpers import entity_registry as er
    registry = er.async_get(hass)
    detail_id = next(x.entity_id for x in registry.entities.values()
                     if x.unique_id == f'{entry.entry_id}_intervention_detail')
    assert 'Disconnected: Heater' in hass.states.get(detail_id).state
    assert len(hass.states.get(detail_id).state) <= 255


async def test_card_data_reload_and_margins(hass):
    from custom_components.loadmanager.sensor import RestorationStatusSensor

    hass.states.async_set("sensor.house_power", "2100", {"unit_of_measurement": "W"})
    hass.states.async_set("switch.heater", "off")
    load = dict(entity_id="switch.heater", name="Heater", priority=1, estimated_power=1200)
    entry = MockConfigEntry(domain=DOMAIN, version=2, data={**CONFIG, "devices": [load]})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    def sensor(key):
        entity_id = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_{key}")
        return hass.states.get(entity_id)

    assert sensor("managed_loads").state == "1"
    assert sensor("managed_loads").attributes["loads"][0]["state"] == "off"
    assert float(sensor("available_margin").state) == pytest.approx(1200)
    c = entry.runtime_data
    await c.async_set_aggressive(True)
    assert float(sensor("available_margin").state) == pytest.approx(1050)
    c.is_active = True
    c.zone = "green"
    c.average_power = 2000
    c.devices_switched_off.append("switch.heater")
    attrs = RestorationStatusSensor(c).extra_state_attributes
    assert (attrs["expected_w"], attrs["available_w"], attrs["missing_w"]) == (1200, 850, 350)
    c.normalized_power = 1500
    c.average_power = 1750.01
    status = RestorationStatusSensor(c)
    assert status.native_value == "waiting_power"
    assert status.extra_state_attributes["missing_w"] == 1
    c.average_power = 1750
    assert status.native_value == "checking"
    assert status.extra_state_attributes["missing_w"] is None
    c.normalized_power = 2100
    c.devices_switched_off.clear()
    c.average_power = 3500
    c._notify_entities()
    assert float(sensor("available_margin").state) == pytest.approx(-350)
    assert sensor("available_margin").attributes["instantaneous_margin"] == pytest.approx(1050)
    hass.states.async_set("sensor.house_power", "unavailable")
    await c.async_tick()
    assert sensor("available_margin").state == "unknown"
    hass.config_entries.async_update_entry(entry, options={"devices": [dict(load, name="New", enabled=False)]})
    await hass.async_block_till_done()
    assert sensor("managed_loads").state == "0"
    assert sensor("managed_loads").attributes["loads"][0]["name"] == "New"
    hass.config_entries.async_update_entry(entry, options={"devices": []})
    await hass.async_block_till_done()
    assert sensor("managed_loads").attributes["loads"] == []


async def test_frontend_module_survives_entry_reload(hass, monkeypatch):
    from pathlib import Path
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from homeassistant.components.frontend import DATA_EXTRA_MODULE_URL, UrlManager

    http = SimpleNamespace(async_register_static_paths=AsyncMock())
    monkeypatch.setattr(hass, "http", http, raising=False)
    hass.config.components.add("frontend")
    manager = hass.data[DATA_EXTRA_MODULE_URL] = UrlManager(lambda *_: None, [])
    entry = MockConfigEntry(domain=DOMAIN, version=2, data=dict(CONFIG))
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    http.async_register_static_paths.assert_awaited_once()
    resource, = http.async_register_static_paths.await_args.args[0]
    assert Path(resource.path).name == "loadmanager-card.js"
    assert Path(resource.path).is_file()
    assert resource.url_path == "/loadmanager/loadmanager-card-0.2.0b12.js"
    assert manager.urls == {resource.url_path}


async def test_card_served_by_ha_http(hass, hass_client_no_auth):
    """Use HA's actual HTTP router and load the optional frontend after setup."""
    from homeassistant.components.frontend import DATA_EXTRA_MODULE_URL, UrlManager
    from homeassistant.const import EVENT_COMPONENT_LOADED
    from homeassistant.setup import async_setup_component

    assert await async_setup_component(hass, "http", {"http": {}})
    entry = MockConfigEntry(domain=DOMAIN, version=2, data=dict(CONFIG))
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    manager = hass.data[DATA_EXTRA_MODULE_URL] = UrlManager(lambda *_: None, [])
    hass.bus.async_fire(EVENT_COMPONENT_LOADED, {"component": "frontend"})
    await hass.async_block_till_done()
    url, = manager.urls
    client = await hass_client_no_auth()
    response = await client.get(url)
    assert response.status == 200
    assert "javascript" in response.content_type
    assert "customElements.define(tag,LoadManagerCard)" in await response.text()


async def test_failed_ha_store_prevents_dispatch_and_recovers(hass, monkeypatch):
    from homeassistant.helpers.storage import Store
    from homeassistant.util.file import WriteError
    from custom_components.loadmanager.controller import LoadManagerController

    hass.states.async_set("sensor.house_power", "4500", {"unit_of_measurement": "W"})
    hass.states.async_set("switch.test", "on")
    c = LoadManagerController(hass, "storage", {**CONFIG, "devices": [
        {"name": "Test", "entity_id": "switch.test", "estimated_power": 500}]})
    c.is_active = True
    calls = []

    async def record(call):
        calls.append(call)

    async def fail(*args):
        raise WriteError("simulated failure")

    hass.services.async_register("switch", "turn_off", record)
    with monkeypatch.context() as m:
        m.setattr(Store, "_async_write_data", fail)
        await c._switch_off_step()
        assert c.storage_error and not calls and not c.pending_commands
    await c.async_tick()
    assert not c.storage_error and not calls
    await c._switch_off_step()
    await hass.async_block_till_done()
    assert len(calls) == 1


async def test_slow_device_handler_does_not_block_next_shed(hass):
    import asyncio
    from custom_components.loadmanager.controller import LoadManagerController

    hass.states.async_set("sensor.house_power", "4500", {"unit_of_measurement": "W"})
    devices = [{"name": name, "entity_id": f"switch.{name}", "priority": n}
               for n, name in enumerate(("first", "second"), 1)]
    for device in devices:
        hass.states.async_set(device["entity_id"], "on")
    c = LoadManagerController(hass, "slow", {**CONFIG, "devices": devices,
                              "startup_limit": 0, "delay_between_switchoff": 0})
    c.is_active = True
    release = asyncio.Event()
    calls = []

    async def slow(call):
        calls.append(call.data["entity_id"])
        await release.wait()

    hass.services.async_register("switch", "turn_off", slow)
    try:
        await c.async_tick()
        c._red_start -= 10
        await asyncio.wait_for(c.async_tick(), 2)
        await asyncio.wait_for(c.async_tick(), 2)
        assert len(c.pending_commands) == 1
        assert c.waiting_for_report
        hass.states.async_set("sensor.house_power", "4500", {"unit_of_measurement": "W"})
        await c.async_tick()
        assert len(c.pending_commands) == 2
    finally:
        release.set()
        await hass.async_block_till_done()
    assert calls == ["switch.first", "switch.second"]


async def test_countdown_uses_later_gate_and_preserves_elapsed_time(hass, monkeypatch):
    from custom_components.loadmanager import controller, sensor

    devices = [{"name": name, "entity_id": f"switch.{name}", "priority": n}
               for n, name in enumerate(("first", "second", "third"), 1)]
    for device in devices:
        hass.states.async_set(device["entity_id"], "on")
    hass.states.async_set("sensor.house_power", "4500", {"unit_of_measurement": "W"})
    c = controller.LoadManagerController(hass, "timers", {**CONFIG, "devices": devices,
        "startup_limit": 0, "delay_between_switchoff": 15})
    c.is_active = True
    monkeypatch.setattr(controller, "monotonic", lambda: now)
    dispatched = []

    async def confirm(device):
        dispatched.append(now)
        hass.states.async_set(device.entity_id, "off")

    monkeypatch.setattr(c, "_turn_off", confirm)
    timer = sensor.DisconnectionCountdownSensor(c)
    for now, expected in zip(range(0, 40, 5), (10, 5, 15, 10, 5, 15, 10, 5)):
        if now <= 25:
            hass.states.async_set("sensor.house_power", "4500", {"unit_of_measurement": "W"})
        await c.async_tick()
        assert timer.native_value == expected
    assert dispatched == [10, 25]
    now = 40
    await c.async_tick()
    assert timer.native_value == 0 and timer.extra_state_attributes["waiting_for_report"]
    assert dispatched == [10, 25]
    hass.states.async_set("sensor.house_power", "4500", {"unit_of_measurement": "W"})
    await c.async_tick()
    assert dispatched == [10, 25, 40]


@pytest.mark.parametrize(("minutes", "seconds"), [(0, 0), (1.5, 90)])
async def test_previous_beta_upgrade_and_reload(hass, minutes, seconds):
    hass.states.async_set("sensor.house_power", "200", {"unit_of_measurement": "W"})
    entry = MockConfigEntry(domain=DOMAIN, version=2, data=dict(CONFIG),
                            options={"delay_restore_minutes": minutes, "suspension_minutes": 45})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    for _ in range(2):
        assert entry.version == 3
        assert entry.runtime_data.restore_logic.delay_restore_seconds == seconds
        assert entry.runtime_data.config["suspension_minutes"] == 45
        assert await hass.config_entries.async_reload(entry.entry_id)


async def test_recorder_exclusions_and_report_listener(hass):
    hass.states.async_set("sensor.house_power", "100", {"unit_of_measurement": "W"})
    entry = MockConfigEntry(domain=DOMAIN, data=dict(CONFIG))
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    c = entry.runtime_data
    before = len(c._reports)
    hass.states.async_set("sensor.house_power", "100", {"unit_of_measurement": "W"})
    await hass.async_block_till_done()
    assert len(c._reports) == before + 1
    registry = er.async_get(hass)
    for key, field in (("managed_loads", "loads"), ("zone", "report_age_s"),
                       ("available_margin", "instantaneous_margin"), ("last_event", "events"),
                       ("restoration_status", "remaining_seconds")):
        entity_id = registry.async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_{key}")
        state = hass.states.get(entity_id)
        assert field in state.attributes
        assert field in state.state_info["unrecorded_attributes"]
    for key in ("disconnection_countdown", "restoration_countdown"):
        entity_id = registry.async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_{key}")
        assert hass.states.get(entity_id).state == "0"


async def test_unreadable_file_survives_shutdown(hass, tmp_path, monkeypatch):
    from custom_components.loadmanager.controller import LoadManagerController, VerifiedStore
    path = tmp_path / "store"
    path.write_text('{"data":')
    monkeypatch.setattr(VerifiedStore, "path", property(lambda self: str(path)))
    c = LoadManagerController(hass, "corruption", CONFIG)
    await c.async_prepare()
    assert c.storage_locked
    await c.async_start()
    await c.async_stop()
    assert path.read_text() == '{"data":'


async def test_bad_first_tick_cannot_leave_timer(hass, monkeypatch):
    from custom_components.loadmanager import controller
    c = controller.LoadManagerController(hass, "failure", CONFIG)

    async def fail():
        raise RuntimeError("first tick")

    monkeypatch.setattr(c, "async_tick", fail)
    with pytest.raises(RuntimeError, match="first tick"):
        await c.async_start()
    assert c._unsub_time is None


async def test_listener_lifetime_on_rename_disable_and_unload(hass):
    hass.states.async_set("sensor.house_power", "200", {"unit_of_measurement": "W"})
    entry = MockConfigEntry(domain=DOMAIN, data=dict(CONFIG))
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    c = entry.runtime_data
    registry = er.async_get(hass)
    zone_id = registry.async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_zone")
    assert hass.states.get(zone_id).attributes["integration_version"] == "0.2.0b12"
    initial = len(c._update_listeners)
    for domain, key in (("sensor", "zone"), ("event", "events")):
        entity = registry.async_get_entity_id(domain, DOMAIN, f"{entry.entry_id}_{key}")
        for suffix in ("first", "second"):
            new = f"{domain}.{suffix}"
            registry.async_update_entity(entity, new_entity_id=new)
            await hass.async_block_till_done()
            assert len(c._update_listeners) == initial
            entity = new
    registry.async_update_entity(entity, disabled_by=er.RegistryEntryDisabler.USER)
    await hass.async_block_till_done()
    assert len(c._update_listeners) == initial - 2
    await c.async_tick()
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert not c._update_listeners


async def test_export_omits_personal_data(hass):
    import json
    from custom_components.loadmanager.diagnostics import async_get_config_entry_diagnostics
    from custom_components.loadmanager.core import Event
    entry = MockConfigEntry(domain=DOMAIN, data={**CONFIG, "name": "Private Example",
        "notification_service": "notify.private", "devices": [
        {"entity_id": "switch.private", "name": "Private room", "power_sensor": "sensor.private"}]})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    c = entry.runtime_data
    c.event_log.add(Event(12345678, "DISTACCO", "Private room", 1, 200))
    c.suspended["switch.private"] = 12345678
    c.pending_commands["switch.private"] = {"entity_id": "switch.private", "target": "off"}
    data = await async_get_config_entry_diagnostics(hass, entry)
    serialized = json.dumps(data).lower()
    assert all(value not in serialized for value in ("private", "12345678", "sensor.house_power"))
    assert data["pending_commands"] == 1
    assert data["devices"][0]["pending"]
    c.pending_commands.clear()


async def test_average_uses_distinct_reports_between_ticks(hass, monkeypatch):
    from types import SimpleNamespace
    from custom_components.loadmanager import controller

    def report(value):
        hass.states.async_set("sensor.house_power", str(value), {"unit_of_measurement": "W"})

    report(1200)
    entry = MockConfigEntry(domain=DOMAIN, data=dict(CONFIG))
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    c = entry.runtime_data
    await c.async_tick()
    report(1200)
    report(4100)
    await hass.async_block_till_done()
    stamp = hass.states.get("sensor.house_power").last_reported.timestamp()
    assert c._reports[-1] == stamp
    assert len(c._reports) == 3
    for elapsed in (5, 10, 20):
        monkeypatch.setattr(controller, "time", SimpleNamespace(time=lambda: stamp + elapsed))
        await c.async_tick()
        duration = min(20, stamp + elapsed - c._reports[0])
        assert c.average_power == pytest.approx(1200 + 2900 * elapsed / duration)
        assert len(c._reports) == 3
    assert c.average_power == 4100
