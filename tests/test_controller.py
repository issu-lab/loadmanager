"""Controller regressions with in-memory HA doubles, not HA runtime validation."""
from __future__ import annotations

import asyncio
import importlib
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch, Mock
from datetime import datetime


def load_controller():
    """Import only the adapter; keep fake HA modules out of other test suites."""
    package = "_load_manager_controller_test"
    modules = {name: ModuleType(name) for name in (
        "homeassistant", "homeassistant.components", "homeassistant.const", "homeassistant.core",
        "homeassistant.helpers", "homeassistant.helpers.event",
        "homeassistant.helpers.storage", package,
    )}
    modules[package].__path__ = [str(Path(__file__).resolve().parents[1] /
        "custom_components" / "loadmanager")]
    const = modules["homeassistant.const"]
    const.ATTR_ENTITY_ID = "entity_id"
    const.STATE_UNAVAILABLE = "unavailable"
    const.STATE_UNKNOWN = "unknown"
    modules["homeassistant.core"].HomeAssistant = object
    modules["homeassistant.helpers.event"].async_track_time_interval = lambda *a: lambda: None

    modules["homeassistant.components"].persistent_notification = Mock()

    class MemoryStore:
        def __init__(self, *args, **kwargs):
            self.data = None

        async def async_save(self, data):
            await self._async_write_data(data)

        async def _async_write_data(self, data):
            # Round-trip isolates mutations, like actual persisted JSON.
            import json
            self.data = json.loads(json.dumps(data))

        async def async_load(self):
            return self.data

    modules["homeassistant.helpers.storage"].Store = MemoryStore
    with patch.dict(sys.modules, modules):
        return importlib.import_module(package + ".controller")


adapter = load_controller()


class ControllerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.states = {
            "sensor.total": SimpleNamespace(last_reported=datetime.now(), state="100", attributes={"unit_of_measurement": "W"}),
            "sensor.heater": SimpleNamespace(state="0", attributes={"unit_of_measurement": "W"}),
            "switch.heater": SimpleNamespace(state="on", attributes={}),
        }
        self.calls = []
        self.effect = None

        async def call(domain, service, data, **kwargs):
            self.calls.append((domain, service, data))
            if self.effect:
                await self.effect(domain, service, data)

        self.hass = SimpleNamespace(config=SimpleNamespace(language="en"), states=SimpleNamespace(get=self.states.get),
            services=SimpleNamespace(async_call=call))
        self.config = {"power_sensor": "sensor.total", "startup_limit": 0,
            "devices": [{"entity_id": "switch.heater", "name": "Heater",
                "power_sensor": "sensor.heater", "estimated_power": 1000}]}
        self.controller = self.make()
        self.controller.is_active = True

    def make(self):
        return adapter.LoadManagerController(self.hass, "test", self.config)

    def power(self, value, unit="W"):
        self.states["sensor.total"] = SimpleNamespace(last_reported=datetime.now(), state=str(value),
            attributes={"unit_of_measurement": unit})

    def prepare_restore(self):
        c = self.controller
        self.states["switch.heater"].state = "off"
        c.devices_switched_off = ["switch.heater"]
        c.restore_logic.ready_since["switch.heater"] = adapter.monotonic() - 61
        return c

    async def confirm(self, domain, service, data):
        state = data.get("hvac_mode", "off" if service == "turn_off" else "on")
        self.states[data["entity_id"]].state = state

    async def test_unit_conversion_and_signed_export(self):
        for value, unit, expected in [(4200, "W", 4200), (4.2, "kW", 4200),
            (.0042, "MW", 4200), (-1.5, "kW", -1500)]:
            with self.subTest(unit=unit, value=value):
                self.power(value, unit)
                self.assertEqual(self.controller._read_power("sensor.total"), expected)

    async def test_missing_unknown_and_invalid_units_pause(self):
        for value, unit in [(4.2, None), (4200, "Wh"), ("nan", "W"), ("inf", "kW")]:
            with self.subTest(value=value, unit=unit):
                self.power(value, unit)
                await self.controller.async_tick()
                self.assertEqual(self.controller.zone, "unavailable")
                self.assertFalse(self.calls)

    async def test_overflow_is_invalid(self):
        self.power("1e308", "MW")
        self.assertIsNone(self.controller._read_power("sensor.total"))

    async def test_off_sensor_zero_does_not_replace_estimate(self):
        c = self.prepare_restore()
        self.assertEqual(c.device_power(c.devices[0]), 1000)
        await c._restore_step(2900)
        self.assertFalse(self.calls)
        self.assertNotIn("switch.heater", c.restore_logic.ready_since)

    async def test_observed_power_survives_off_and_restart(self):
        c = self.controller
        self.states["sensor.heater"].state = "1.5"
        self.states["sensor.heater"].attributes["unit_of_measurement"] = "kW"
        await c.async_tick()
        self.assertEqual(c.device_power(c.devices[0]), 1500)
        self.states["switch.heater"].state = "off"
        self.states["sensor.heater"].state = "0"
        await c._async_save_storage()
        other = self.make()
        other._store = c._store
        await other._async_load_storage()
        self.assertEqual(other.device_power(other.devices[0]), 1500)

    async def test_unknown_restore_power_blocks_command(self):
        c = self.prepare_restore()
        c.devices[0].estimated_power = 0
        await c._restore_step(100)
        self.assertFalse(self.calls)
        self.assertEqual(c.devices_switched_off, ["switch.heater"])

    async def test_unavailable_or_missing_load_is_not_restored(self):
        for state in ["unavailable", "unknown", "invalid", None]:
            c = self.prepare_restore()
            if state is None:
                self.states.pop("switch.heater")
            else:
                self.states["switch.heater"].state = state
            await c._restore_step(100)
            self.assertFalse(self.calls)
            self.assertEqual(c.devices_switched_off, ["switch.heater"])

    async def test_disabled_load_stays_off(self):
        c = self.prepare_restore()
        c.devices[0].enabled = False
        await c._restore_step(100)
        self.assertFalse(self.calls)

    async def test_instantaneous_consumption_also_limits_restore(self):
        c = self.prepare_restore()
        c.normalized_power = 2900
        await c._restore_step(100)
        self.assertFalse(self.calls)

    async def test_no_shed_success_until_state_confirmation(self):
        c = self.controller
        await c._switch_off_step()
        self.assertEqual(len(self.calls), 1)
        self.assertFalse(c.devices_switched_off)
        self.assertFalse(c.event_log.events)
        self.assertIsNotNone(c.pending_command)
        await c._switch_off_step()
        self.assertEqual(len(self.calls), 1)
        self.states["switch.heater"].state = "off"
        await c._reconcile_command()
        await c._reconcile_command()
        self.assertEqual(c.devices_switched_off, ["switch.heater"])
        self.assertEqual(len(c.event_log.events), 1)
        self.assertIsNone(c.pending_command)

    async def test_confirmed_shed_records_pre_shed_watts(self):
        self.effect = self.confirm
        self.states["sensor.heater"].state = "1500"
        await self.controller._switch_off_step()
        self.assertEqual(self.controller.event_log.events[0].power, 1500)
        self.assertEqual(self.controller.event_log.events[0].type, "DISTACCO")

    async def test_restore_keeps_shed_list_until_confirmed(self):
        c = self.prepare_restore()
        await c._restore_step(100)
        self.assertEqual(c.devices_switched_off, ["switch.heater"])
        self.assertFalse(c.event_log.events)
        await c._restore_step(100)
        self.assertEqual(len(self.calls), 1)
        self.states["switch.heater"].state = "on"
        await c._reconcile_command()
        self.assertFalse(c.devices_switched_off)
        self.assertEqual(c.event_log.events[0].type, "RIACCENSIONE")

    async def test_pending_intent_persisted_before_dispatch(self):
        async def check_intent(*args):
            self.assertEqual(self.controller._store.data["pending_command"]["target"], "off")
        self.effect = check_intent
        await self.controller._switch_off_step()

    async def test_ambiguous_service_error_does_not_retry(self):
        async def fail(*args):
            raise RuntimeError("delivery uncertain")
        self.effect = fail
        with self.assertLogs(adapter.__name__, level="ERROR"):
            await self.controller._switch_off_step()
        await self.controller._switch_off_step()
        self.assertEqual(len(self.calls), 1)
        self.assertIsNotNone(self.controller.pending_command)
        self.assertFalse(self.controller.event_log.events)

    async def test_pending_command_recovers_without_resending_after_restart(self):
        c = self.controller
        await c._switch_off_step()
        other = self.make()
        other._store = c._store
        await other._async_load_storage()
        await other._switch_off_step()
        self.assertEqual(len(self.calls), 1)
        self.states["switch.heater"].state = "off"
        await other._reconcile_command()
        self.assertEqual(other.devices_switched_off, ["switch.heater"])

    async def test_yellow_and_red_break_restore_readiness(self):
        for power in [3500, 4200]:
            c = self.prepare_restore()
            c.power_monitor.clear()
            self.power(power)
            await c.async_tick()
            self.assertFalse(c.restore_logic.ready_since)
            self.assertFalse(self.calls)

    async def test_disable_and_restart_reset_readiness(self):
        c = self.prepare_restore()
        c.state_manager.yellow_timer = 95
        await c.async_set_active(False)
        self.assertFalse(c.restore_logic.ready_since)
        self.assertEqual(c.state_manager.yellow_timer, 0)
        await c.async_set_active(True)
        c.restore_logic.ready_since["switch.heater"] = 1
        await c._async_save_storage()
        other = self.make()
        other._store = c._store
        await other._async_load_storage()
        self.assertFalse(other.restore_logic.ready_since)

    async def test_manual_restore_does_not_fabricate_event(self):
        c = self.prepare_restore()
        self.states["switch.heater"].state = "on"
        await c._restore_step(100)
        self.assertFalse(c.devices_switched_off)
        self.assertFalse(c.event_log.events)
        self.assertFalse(self.calls)

    async def test_concurrent_ticks_dispatch_once(self):
        self.power(4200)
        self.controller.state_manager.timer_red_seconds = 5
        entered, release = asyncio.Event(), asyncio.Event()
        async def slow(*args):
            entered.set()
            await release.wait()
        self.effect = slow
        await self.controller.async_tick()
        self.controller._red_start -= 5
        first = asyncio.create_task(self.controller.async_tick())
        await entered.wait()
        await self.controller.async_tick()
        release.set()
        await first
        self.assertEqual(len(self.calls), 1)

    async def test_climate_restores_only_confirmed_previous_mode(self):
        self.config["devices"] = [{"entity_id": "climate.room", "name": "Room",
            "estimated_power": {"heat": 1000, "cool": 1200}}]
        self.states["climate.room"] = SimpleNamespace(state="cool", attributes={})
        self.controller = c = self.make()
        c.is_active = True
        self.effect = self.confirm
        await c._switch_off_step()
        self.assertEqual(c.saved_climate_modes["climate.room"], "cool")
        c.restore_logic.ready_since["climate.room"] = adapter.monotonic() - 61
        c.restore_logic.rejection_history.clear()
        await c._restore_step(100)
        self.assertEqual(self.states["climate.room"].state, "cool")
        self.assertFalse(c.devices_switched_off)

    async def test_master_off_blocks_dispatch(self):
        self.controller.is_active = False
        await self.controller._switch_off_step()
        self.assertFalse(self.calls)

    async def test_stop_blocks_future_ticks(self):
        self.power(4200)
        await self.controller.async_stop()
        await self.controller.async_tick()
        self.assertFalse(self.calls)


    async def test_master_disabled_during_intent_save_prevents_dispatch(self):
        c = self.controller
        original = c._store.async_save

        async def disable_then_save(data):
            c.is_active = False
            await original(data)

        c._store.async_save = disable_then_save
        await c._switch_off_step()
        self.assertFalse(self.calls)
        self.assertIsNone(c.pending_command)


    async def test_fresh_install_starts_inactive(self):
        c = self.make()
        await c._async_load_storage()
        self.assertFalse(c.is_active)

    async def test_notify_entity_uses_send_message_and_target(self):
        c = self.controller
        c.notification_service = "notify.test"
        self.states["notify.test"] = SimpleNamespace(state="unknown", attributes={})
        await c._notify("Title", "Message")
        self.assertEqual(self.calls, [("notify", "send_message",
            {"entity_id": "notify.test", "message": "Title\nMessage"})])

    async def test_legacy_notification_service(self):
        self.controller.notification_service = "notify.mobile_app_example"
        await self.controller._notify("Title", "Message")
        self.assertEqual(self.calls[0][:2], ("notify", "mobile_app_example"))

    async def test_recovery_requires_master_off(self):
        await self.controller._switch_off_step()
        self.assertEqual(await self.controller.async_resolve_pending(), "disable_first")
        self.assertIsNotNone(self.controller.pending_command)

    async def test_acknowledge_failed_shed_never_retries_or_fakes_event(self):
        c = self.controller
        await c._switch_off_step()
        await c.async_set_active(False)
        self.assertIsNone(await c.async_resolve_pending())
        self.assertEqual(len(self.calls), 1)
        self.assertIsNone(c.pending_command)
        self.assertFalse(c.devices_switched_off)
        self.assertFalse(c.event_log.events)
        self.assertFalse(c.is_active)

    async def test_acknowledge_failed_restore_retains_shed_load(self):
        c = self.prepare_restore()
        await c._restore_step(100)
        await c.async_set_active(False)
        self.assertIsNone(await c.async_resolve_pending())
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(c.devices_switched_off, ["switch.heater"])
        self.assertFalse(c.event_log.events)
        self.assertFalse(c.restore_logic.ready_since)

    async def test_recovery_unknown_state_cannot_discard_intent(self):
        c = self.controller
        await c._switch_off_step()
        await c.async_set_active(False)
        self.states["switch.heater"].state = "unavailable"
        self.assertEqual(await c.async_resolve_pending(), "state_unavailable")
        self.assertIsNotNone(c.pending_command)


    async def test_dashboard_snapshot_is_independent_of_control_state(self):
        self.config["devices"][0]["priority"] = 3
        self.config["devices"].extend([
            dict(entity_id="climate.room", priority=1, estimated_power={"heat": 700}, icon="mdi:fan"),
            dict(entity_id="switch.missing", priority=2, enabled=False),
            dict(entity_id="input_boolean.test", priority=4),
        ])
        self.states["climate.room"] = SimpleNamespace(state="heat")
        self.states["input_boolean.test"] = SimpleNamespace(state="unknown")
        self.states["sensor.heater"].state = "1500"
        c = self.make()
        c.devices_switched_off = ["switch.heater"]
        c.is_active = True
        c.zone = "yellow"
        c.normalized_power = 3600
        rows = c.managed_loads
        self.assertEqual([r["icon"] for r in rows], ["mdi:fan", None, None, None])
        self.assertEqual([r["priority"] for r in rows], [1, 2, 3, 4])
        self.assertEqual([r["state"] for r in rows], ["on", "unavailable", "on", "unavailable"])
        self.assertFalse(rows[1]["enabled"])
        self.assertTrue(rows[2]["shed_by_loadmanager"])
        self.assertEqual(rows[2]["power_w"], 1500)
        self.assertEqual(rows[2]["estimated_w"], 1000)
        self.assertEqual(c.observed_power, {})
        self.assertEqual(c.shedding_candidate.entity_id, "climate.room")
        self.states["switch.heater"].state = "unavailable"
        self.assertEqual(c.managed_loads[2]["state"], "unavailable")
        self.assertTrue(c.managed_loads[2]["shed_by_loadmanager"])
        self.states["switch.heater"].state = "on"
        await c._restore_step(0)
        self.assertFalse(c.managed_loads[2]["shed_by_loadmanager"])
        self.assertEqual(self.calls, [])
        c.devices.clear()
        self.assertEqual(c.managed_loads, [])

    async def test_twenty_events_survive_restart(self):
        c = self.controller
        for i in range(25):
            c.event_log.add(adapter.LoadManagerEvent(i, "DISTACCO", "Heater", 1, 1000))
        await c._async_save_storage()
        c.event_log.events.clear()
        await c._async_load_storage()
        self.assertEqual([e.timestamp for e in c.event_log.events], list(range(24, 4, -1)))

    async def test_unconfirmed_shed_progress_and_late_feedback(self):
        self.config["devices"].append({"entity_id": "switch.second", "name": "Second", "priority": 2})
        self.states["switch.second"] = SimpleNamespace(state="on")
        self.power(4400)
        c = self.make()
        c.is_active = True
        with patch.object(adapter, "monotonic", return_value=0) as clock, patch.object(
            adapter, "time", SimpleNamespace(time=lambda: clock.return_value + 10000)
        ):
            for t in (0, 4, 9.99):
                self.states["sensor.total"].last_reported = datetime.fromtimestamp(10000+t)
                clock.return_value = t
                await c.async_tick()
                self.assertFalse(self.calls)
            for t in (10, 14, 15, 20):
                self.states["sensor.total"].last_reported = datetime.fromtimestamp(10000+t)
                clock.return_value = t
                await c.async_tick()
            self.assertEqual([x[2]["entity_id"] for x in self.calls], ["switch.heater", "switch.second"])
            self.assertEqual(len(c.pending_commands), 2)
            other = self.make()
            other._store = c._store
            await other._async_load_storage()
            self.states["switch.second"].state = "off"
            clock.return_value = 41
            await other.async_tick()
            self.assertEqual(other.devices_switched_off, ["switch.second"])
            self.assertTrue(other.pending_command["warned"])
            self.assertEqual(len(self.calls), 2)
            self.states["switch.heater"].state = "off"
            await other.async_tick()
            self.assertFalse(other.pending_commands)
            self.assertFalse(other._alerts)
            self.assertEqual(other.restore_candidate, "switch.heater")

    async def test_ram_observations_flush_dirty_only_and_shutdown(self):
        self.states["sensor.heater"].last_reported = datetime.now()
        c = self.controller
        with patch.object(adapter, "monotonic", return_value=0) as clock:
            await c.async_tick()
            original = c._store.data
            self.states["sensor.heater"].state = "1300"
            clock.return_value = 299
            await c.async_tick()
            self.assertEqual(c.observed_power["switch.heater"], 1300)
            self.assertIs(original, c._store.data)
            clock.return_value = 300
            await c.async_tick()
            self.assertEqual(c._store.data["observed_power"]["switch.heater"], 1300)
            saved = c._store.data
            clock.return_value = 610
            await c.async_tick()
            self.assertIs(saved, c._store.data)
            self.states["sensor.heater"].state = "1500"
            await c.async_tick()
            await c.async_stop()
            self.assertEqual(c._store.data["observed_power"]["switch.heater"], 1500)

    async def test_stale_power_still_reconciles_manual_switches(self):
        c = self.controller
        c.devices_switched_off = ["switch.heater", "switch.missing"]
        self.power(4500)
        self.states["sensor.total"].last_reported = datetime.fromtimestamp(1)
        await c.async_tick()
        self.assertTrue(c.power_error)
        self.assertEqual(c.devices_switched_off, ["switch.missing"])
        self.assertEqual(c.event_log.events[0].type, "EXTERNAL")
        self.assertIsNone(c.average_power)
        self.power(4500)
        await c.async_tick()
        self.assertFalse(c.power_error)
        self.assertEqual(c.state_manager.red_timer, 0)
        self.assertEqual(c.shedding_candidate.entity_id, "switch.heater")
        self.assertFalse(self.calls)

    async def test_two_confirmed_restores_suspend_only_that_load(self):
        c = self.controller
        c.config.update(cycle_protection=False, suspension_minutes=40)
        self.effect = self.confirm
        d = c.devices[0]
        for _ in range(2):
            await c._issue_command(d, "off", 1000)
            self.assertFalse(c.suspended)
            await c._issue_command(d, "on", 1000)
        await c._issue_command(d, "off", 1000)
        self.assertEqual(c.event_log.events[0].reason, "cycle_protection")
        other = self.make()
        other._store = c._store
        await other._async_load_storage()
        self.assertEqual(other.managed_loads[0]["suspended_seconds"], 2400)
        self.assertIsNone(other.restore_candidate)
        other.devices.append(adapter.Device(entity_id="switch.first", name="First", entity_type="switch",
                                            priority=2, estimated_power=500))
        self.states["switch.first"] = SimpleNamespace(state="off")
        other.devices_switched_off.insert(0, "switch.first")
        self.assertEqual(other.restore_candidate, "switch.first")
        other.suspended[d.entity_id] -= 2401
        self.assertEqual(other.restore_candidate, d.entity_id)
        self.assertEqual(other._recent(d.entity_id, 2000), [])

    async def test_legacy_intent_is_not_replayed(self):
        c = self.controller
        c._store.data = {"is_active": True, "pending_command": {
            "entity_id": "switch.heater", "target": "off", "expected_state": "off",
            "requested_at": adapter.time.time(), "power": 1000}}
        await c._async_load_storage()
        await c._switch_off_step()
        self.assertFalse(self.calls)
        self.states["switch.heater"].state = "off"
        await c.async_tick()
        self.assertEqual(c.devices_switched_off, ["switch.heater"])
        self.assertEqual(c._store.data["pending_commands"], [])

    async def test_uncertain_command_blocks_after_storage_recovers(self):
        c = self.controller
        await c._switch_off_step()
        with patch.object(c._store, "async_save", return_value=None):
            await c.async_set_aggressive(True)
            self.assertTrue(c.storage_error)
        await c.async_tick()
        self.assertFalse(c.storage_error)
        self.assertTrue(c.blocked)
        await c.async_set_active(False)
        self.assertIsNone(await c.async_resolve_pending())
        self.assertFalse(c.blocked)
        self.assertEqual(len(self.calls), 1)

    async def test_cycle_window_and_default(self):
        c = self.controller
        c.restores["switch.heater"] = [100, 101]
        self.assertEqual(c._recent("switch.heater", 1900), [101])
        self.assertEqual(c._recent("switch.heater", 1901), [])
        now = adapter.time.time()
        c.restores["switch.heater"] = [now - 100, now - 50]
        self.effect = self.confirm
        await c._switch_off_step()
        self.assertAlmostEqual(c.suspended["switch.heater"] - now, 3600, delta=1)

    async def test_legacy_opt_out_and_zero_cannot_disable_protection(self):
        c = self.controller
        c.config.update(cycle_protection=False, suspension_minutes=0)
        now = adapter.time.time()
        c.restores["switch.heater"] = [now - 100, now - 50]
        self.effect = self.confirm
        await c._switch_off_step()
        self.assertAlmostEqual(c.suspended["switch.heater"] - now, 60, delta=1)

    async def test_zero_delay_respects_pause_and_power_then_restores(self):
        self.config.update(delay_restore_seconds=0)
        self.controller = self.make()
        c = self.controller
        c.is_active = True
        self.effect = self.confirm
        await c._switch_off_step()
        with patch.object(adapter, "time", SimpleNamespace(time=lambda: c.last_switchoff_time + 2)):
            await c._restore_step(100)
        self.assertEqual(len(self.calls), 1)
        with patch.object(adapter, "time", SimpleNamespace(time=lambda: c.last_switchoff_time + 6)):
            await c._restore_step(2500)
            self.assertEqual(len(self.calls), 1)
            await c._restore_step(100)
        self.assertEqual([x[1] for x in self.calls], ["turn_off", "turn_on"])

    async def test_green_cancels_matured_threshold_during_interload_delay(self):
        c = self.controller
        c.delay_between_switchoff = 15
        c._last_dispatch = 0
        with patch.object(adapter, "monotonic", return_value=0) as clock, patch.object(
            adapter, "time", SimpleNamespace(time=lambda: 10000 + clock.return_value)
        ):
            for t, watts in ((-8, 0), (0, 4100), (5, 4100), (10, 4100), (12, 0), (15, 4100), (20, 4100)):
                clock.return_value = t
                self.power(watts)
                self.states["sensor.total"].last_reported = datetime.fromtimestamp(10000 + t)
                await c.async_tick()
                if t == 12:
                    self.assertEqual(c.average_power, 2460)
                    self.assertEqual(c.zone, "green")
                self.assertFalse(self.calls)
            clock.return_value = 25
            await c.async_tick()
            self.assertEqual(len(self.calls), 1)

    async def test_gap_cancels_elapsed_time(self):
        self.power(4500)
        with patch.object(adapter, "monotonic", return_value=0) as clock:
            await self.controller.async_tick()
            clock.return_value = 12
            await self.controller.async_tick()
            self.assertFalse(self.calls)
            self.assertEqual(self.controller.state_manager.red_timer, 0)


    async def test_yellow_survives_red_excursions(self):
        for aggressive, high, low, deadline in ((False, 4100, 3700, 100), (True, 3500, 3300, 35)):
            c = self.make()
            c.is_active = True
            self.calls.clear()
            await c.async_set_aggressive(aggressive)
            with patch.object(adapter, "monotonic", side_effect=lambda: now):
                for now in range(0, deadline + 1, 5):
                    self.power(low if now % 10 else high)
                    await c.async_tick()
                    self.assertEqual(len(self.calls), int(now == deadline))
            self.assertEqual(c.pending_command["reason"], "yellow_threshold")

    async def test_no_candidate_alert_only_after_deadline(self):
        c = self.controller
        self.states["switch.heater"].state = "off"
        self.power(4400)
        with patch.object(adapter, "monotonic", side_effect=lambda: now):
            for now in (0, 5, 10):
                await c.async_tick()
                self.assertTrue(c.no_candidate)
                self.assertEqual("exhausted" in c._alerts, now == 10)
            self.states["switch.heater"].state = "on"
            await c.async_tick()
            self.assertNotIn("exhausted", c._alerts)
            self.assertEqual(len(self.calls), 1)

    async def test_pending_requires_current_overload(self):
        c = self.controller
        c.devices.append(adapter.Device("Second", "switch.second", "switch", priority=2))
        self.states["switch.second"] = SimpleNamespace(state="on")
        with patch.object(adapter, "monotonic", side_effect=lambda: now):
            for now, power in enumerate((4600, 4600, 4600, 3200, 3600)):
                now *= 5
                self.power(power)
                await c.async_tick()
                if now == 15:
                    self.assertEqual(c.zone, "yellow")
                    self.assertEqual(len(self.calls), 1)
            self.assertEqual(len(self.calls), 1)
            for now in range(25, 121, 5):
                await c.async_tick()
                self.assertEqual(len(self.calls), 2 if now == 120 else 1)

    async def test_skip_and_resume_lifo_but_never_bypass_budget(self):
        c = self.prepare_restore()
        c.devices.append(adapter.Device("Other", "switch.other", "switch", estimated_power=2950))
        c.devices_switched_off.append("switch.other")
        self.states["switch.other"] = SimpleNamespace(state="unavailable")
        self.assertEqual(c.restore_candidate, "switch.heater")
        c._check_queue(0)
        c._check_queue(300)
        self.assertIn("queue_switch.other", c._alerts)
        self.states["switch.other"].state = "off"
        c._check_queue(301)
        self.assertNotIn("queue_switch.other", c._alerts)
        await c._restore_step(100)
        self.assertEqual(c.restore_candidate, "switch.other")
        self.assertFalse(c.restore_logic.ready_since)
        self.assertFalse(self.calls)

    async def test_power_alert_grace_and_repeated_values(self):
        with patch.object(adapter, "monotonic", side_effect=lambda: now):
            now = 0
            c = self.make()
            c.is_active = True
            self.power("unknown")
            for now in (0, 119, 120):
                await c.async_tick()
                self.assertTrue(c.power_error)
                self.assertEqual("power" in c._alerts, now >= 120)
            self.power(100)
            await c.async_tick()
            self.assertNotIn("power", c._alerts)
            for i in range(25):
                c.record_report(SimpleNamespace(state="100", attributes={"unit_of_measurement": "W"},
                    last_reported=datetime.fromtimestamp(2e9 + 15*i)))
            await c.async_tick()
            self.assertEqual(len(c._reports), 20)
            self.assertEqual(c.report_interval, 15)
            self.assertTrue(c.slow_reports)
            self.assertEqual(c.late_percent, 0)
            self.assertFalse({"slow", "irregular"} & c._alerts)
            self.power("unavailable")
            for now in (125, 154, 155):
                await c.async_tick()
                self.assertEqual("power" in c._alerts, now == 155)
            await c.async_set_active(False)
            self.assertFalse({"slow", "power"} & c._alerts)

    async def test_peak_runs_only_while_on(self):
        sample = adapter.RunningPeak()
        for now, value in enumerate((300, 4500, 300, 1700, 1700, 100)):
            sample.update(now, True, now, value, 5)
            if now == 2:
                self.assertEqual(sample.peak, 300)
        sample.update(6, False, 6, None, 5)
        sample.update(9000, True, 9000, 100, 5)
        self.assertEqual(sample.peak, 1700)
        for now in range(9005, 10801, 5):
            sample.update(now, True, now, 100, 5)
        self.assertEqual(sample.peak, 100)

    async def test_peak_frozen_through_restart_and_manual_on(self):
        c = self.controller
        self.effect = self.confirm
        for value in (2100, 2050, 100):
            self.states["sensor.heater"].state = str(value)
            await c.async_tick()
        key = "switch.heater"
        end = adapter.time.time() + 1800
        c.suspended[key] = end
        await c._switch_off_step()
        other = self.make()
        other._store = c._store
        await other._async_load_storage()
        self.assertEqual(other.managed_loads[0]["power_w"], 2050)
        self.states[key].state = "on"
        await other.async_tick()
        self.assertFalse(other.frozen_power)
        self.assertEqual(other.suspended[key], end)
        await other._issue_command(other.devices[0], "off", 1000)
        self.assertEqual(other.suspended[key], end)

    async def test_damaged_intent_is_never_overwritten(self):
        for damaged in ([], {"pending_commands": [None]}, {"is_active": "false"},
                        {"devices_switched_off": "wrong"}):
            c = self.make()
            c._store.data = damaged
            await c._async_load_storage()
            await c.async_set_active(True)
            await c.async_tick()
            await c.async_stop()
            self.assertTrue(c.storage_locked)
            self.assertFalse(c.is_active)
            self.assertIs(c._store.data, damaged)

    async def test_partial_recovery_and_orphan_cleanup(self):
        c = self.make()
        c._store.data = {"is_active": True, "devices_switched_off": ["switch.heater"],
            "observed_power": {"switch.removed": 50, "switch.heater": "invalid"},
            "suspended": {"switch.heater": "bad"}, "restore": [],
            "events": [None, {"timestamp": 10, "device": "Example", "type": "DISTACCO",
                              "priority": 1, "power": 50}]}
        await c._async_load_storage()
        self.assertFalse(c.storage_locked)
        self.assertFalse(c.observed_power)
        self.assertEqual(len(c.event_log.events), 1)
        self.assertEqual(c.restore_block("switch.heater"), "invalid_data")
        self.assertIsNone(c.restore_candidate)


    async def test_late_confirmation_inside_hysteresis(self):
        c = self.controller
        c.devices.append(adapter.Device("Other", "switch.other", "switch", priority=2))
        self.states["switch.other"] = SimpleNamespace(state="on")
        with patch.object(adapter, "monotonic", side_effect=lambda: now):
            for now in range(0, 241, 5):
                self.power(4500 if now <= 10 else 3300 if now == 15 else 3290)
                if now == 120:
                    self.states["switch.heater"].state = "off"
                await c.async_tick()
                if now >= 15:
                    self.assertEqual(c.state_manager.yellow_timer, 0)
                    self.assertIsNone(c.shedding_candidate)
            self.assertEqual(len(self.calls), 1)
            for now in (245, 250, 255):
                self.power(4500)
                await c.async_tick()
                self.assertEqual(len(self.calls), 2 if now == 255 else 1)

    async def test_manual_feedback_clears_only_cycle_damage(self):
        key = "switch.heater"
        for field in ("frozen_power", "suspended"):
            c = self.make()
            c._store.data = {"is_active": True, "devices_switched_off": [key],
                             field: {key: "corrupt"}}
            await c._async_load_storage()
            self.assertEqual(c.restore_block(key), "invalid_data")
            await c.async_tick()
            self.assertEqual(key in c.restore_blocks, field == "suspended")
            self.assertEqual("invalid_load" in c._alerts, field == "suspended")
            self.assertEqual(key in c._store.data["restore_blocks"], field == "suspended")
        self.assertFalse(self.calls)

    async def test_damaged_climate_cycle_can_restore_after_new_shed(self):
        key = "climate.room"
        self.config["devices"] = [{"entity_id": key, "name": "Room", "estimated_power": 900}]
        self.states[key] = SimpleNamespace(state="off")
        c = self.make()
        c._store.data = {"is_active": True, "devices_switched_off": [key],
                         "saved_climate_modes": {key: "corrupt"}}
        await c._async_load_storage()
        self.assertIsNone(c.restore_candidate)
        self.states[key].state = "cool"
        await c.async_tick()
        self.assertFalse(c.restore_blocks)
        self.effect = self.confirm
        await c._switch_off_step()
        other = self.make()
        other._store = c._store
        await other._async_load_storage()
        self.assertEqual(other.restore_candidate, key)
        self.assertEqual(other.saved_climate_modes[key], "cool")

    async def test_reloaded_controller_requires_post_dispatch_report(self):
        c = self.controller
        self.power(4400)
        stamp = self.states["sensor.total"].last_reported.timestamp()
        c.last_switchoff_time = stamp
        await c._async_save_storage()
        other = self.make()
        other._store = c._store
        await other._async_load_storage()
        await other.async_tick()
        other._red_start -= 15
        other._last_dispatch -= 15
        await other.async_tick()
        self.assertTrue(other.waiting_for_report)
        self.assertFalse(self.calls)
        self.power(4400)
        await other.async_tick()
        self.assertEqual(len(self.calls), 1)

    def test_burst_cadence_respects_configured_loop_interval(self):
        reports = [1700000000.0]
        for gap in (0.005, 2, 0.005, 6, 0.005, 7, 0.005, 10, 0.005, 0.005):
            reports.append(reports[-1] + gap)
        self.assertEqual(adapter.cadence(reports, 5)[1:], (0, False))
        self.assertEqual(adapter.cadence(reports, 2)[1:], (30, True))

    async def test_single_gap_does_not_trigger_irregular_warning(self):
        c = self.controller
        for i in range(20):
            self.states["sensor.total"].last_reported = datetime.fromtimestamp(
                1000 + i * 5 + (115 if i >= 9 else 0))
            await c.async_tick()
        self.assertEqual(c.report_interval, 5)
        self.assertEqual(c.late_percent, 5.3)
        self.assertFalse(c.irregular_reports or c.slow_reports)

    async def test_cadence_median_and_irregular_threshold(self):
        c = self.controller
        start = adapter.time.time() - 80
        for i in range(11):
            self.states["sensor.total"].last_reported = datetime.fromtimestamp(start)
            await c.async_tick()
            if i < 10:
                self.assertIsNone(c.report_interval)
                self.assertFalse(c.irregular_reports)
            start += 20 if i in (0, 4) else 5
        self.assertEqual(c.report_interval, 5)
        self.assertEqual(c.late_percent, 20)
        self.assertTrue(c.irregular_reports)
        self.assertFalse(c.slow_reports)
        self.assertFalse(c.power_error)

    async def test_individual_report_and_observation_age(self):
        c = self.controller
        device = c.devices[0]
        self.states["sensor.heater"].state = "1900"
        self.states["sensor.heater"].last_reported = datetime.fromtimestamp(10000)
        with patch.object(adapter.time, "time", return_value=10300) as clock:
            await c.async_tick()
            self.assertEqual(c.managed_loads[0]["measured_w"], 1900)
            clock.return_value += 1
            self.assertTrue(c.managed_loads[0]["measurement_stale"])
            self.assertIsNone(c.managed_loads[0]["measured_w"])
            await c.async_stop()
            other = self.make()
            other._store = c._store
            await other._async_load_storage()
            clock.return_value = 10000 + 86400
            self.assertEqual(other.device_power(device), 1900)
            clock.return_value += 1
            self.assertEqual(other.device_power(device), 1000)
            self.assertIsNone(other.managed_loads[0]["last_positive_w"])
            other.frozen_power[device.entity_id] = 1900
            self.assertEqual(other.device_power(device), 1900)

    async def test_legacy_observation_without_date_is_untrusted(self):
        c = self.controller
        c._store.data = {"observed_power": {"switch.heater": 2500}}
        await c._async_load_storage()
        self.assertEqual(c.device_power(c.devices[0]), 1000)

    async def test_failed_reset_keeps_storage_locked(self):
        c = self.make()
        c._store.data = {"is_active": "broken"}
        await c._async_load_storage()
        with patch.object(c._store, "async_save", return_value=None):
            self.assertEqual(await c.async_repair("all"), "repair_failed")
        self.assertTrue(c.storage_locked)
        self.assertEqual(c._store.data, {"is_active": "broken"})
        self.assertIsNone(await c.async_repair("all"))
        self.assertFalse(c.storage_locked)
        self.assertFalse(c._store.data["is_active"])
        self.assertFalse(self.calls)


    async def test_yellow_expiry_requires_instantaneous_demand(self):
        for low in (3000, 3300):
            self.calls.clear()
            c = self.make()
            c.is_active = True
            with patch.object(adapter, "monotonic", side_effect=lambda: now):
                for now in range(0, 101, 5):
                    self.power(3900 if now < 100 else low)
                    await c.async_tick()
                self.assertEqual(c.zone, "yellow")
                self.assertEqual(c.state_manager.yellow_timer, 100)
                self.assertIsNone(c.shedding_candidate)
                self.assertFalse(self.calls)
                now = 105
                self.power(3600)
                await c.async_tick()
                self.assertEqual(len(self.calls), 1)

    async def test_legacy_load_without_watts_can_still_shed(self):
        self.config["devices"] = [{"name": "Legacy", "entity_id": "switch.heater"}]
        c = self.make()
        await c.async_prepare()
        self.assertIn("estimate", c._alerts)
        self.assertTrue(c.managed_loads[0]["needs_estimate"])
        self.assertFalse(c.config_errors)
        self.effect = self.confirm
        await c.async_set_active(True)
        await c._switch_off_step()
        self.assertEqual(c.restore_block("switch.heater"), "missing_power")


if __name__ == "__main__":
    unittest.main()
