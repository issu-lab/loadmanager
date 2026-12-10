"""Home Assistant runtime smoke test (requires pytest-homeassistant-custom-component).

Run with a temp target that has pytest + pytest-homeassistant-custom-component:

  PYTHONPATH=<ha-test-libs>:<draft>/custom_components python3 -m pytest tests/test_integration.py
"""

from __future__ import annotations

import pytest

pytest.importorskip("pytest_homeassistant_custom_component")

from homeassistant.core import HomeAssistant  # noqa: E402
from homeassistant.helpers import entity_registry as er  # noqa: E402
from pytest_homeassistant_custom_component.common import MockConfigEntry  # noqa: E402

DOMAIN = "load_manager_draft"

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
    hass.states.async_set("sensor.house_power", "100")
    entry = MockConfigEntry(domain=DOMAIN, data=dict(CONFIG))
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    registry = er.async_get(hass)
    ours = [e for e in registry.entities.values() if e.config_entry_id == entry.entry_id]
    domains = sorted(e.domain for e in ours)
    # 5 sensors + 2 switches + 1 event
    assert domains == ["event", "sensor", "sensor", "sensor", "sensor", "sensor", "switch", "switch"], domains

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
    hass.states.async_set("sensor.house_power", "unavailable")
    entry = MockConfigEntry(domain=DOMAIN, data=dict(CONFIG))
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    controller = entry.runtime_data
    assert controller.zone == "unavailable"
    assert controller.devices_switched_off == []
    assert controller.real_power is None


async def test_unload(hass: HomeAssistant) -> None:
    hass.states.async_set("sensor.house_power", "100")
    entry = MockConfigEntry(domain=DOMAIN, data=dict(CONFIG))
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def test_aggressive_switch_derives_from_normal(hass: HomeAssistant) -> None:
    hass.states.async_set("sensor.house_power", "100")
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
