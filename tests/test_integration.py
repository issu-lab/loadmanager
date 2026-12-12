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
    # 9 sensors + 2 switches + 1 event
    assert domains == ["event"] + ["sensor"] * 9 + ["switch"] * 2, domains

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
    assert controller.restore_logic.delay_restore_minutes == 1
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
    assert controller.real_power == 2900
    assert calls == []
    assert controller.devices_switched_off == ["switch.simulated"]


async def test_enum_states_countdown_and_event_reason(hass):
    from custom_components.loadmanager.core import Event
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
    c.state_manager.yellow_timer = 35
    assert timer.native_value == 65
    c.pending_command = {'entity_id': 'switch.heater'}
    assert timer.native_value == 0
    c.pending_command = None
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
    monkeypatch.setattr('custom_components.loadmanager.sensor.time', SimpleNamespace(time=lambda: 1000))
    c.restore_logic.report_switch_off(device, 998)
    assert status.native_value == 'backoff'
    assert timer.native_value == 3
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
    c.pending_command = {'entity_id': device.entity_id}
    assert status.native_value == 'pending_command'
    assert timer.native_value == 0
    c.pending_command = None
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
