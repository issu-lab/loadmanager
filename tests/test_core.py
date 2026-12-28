"""Pure-core tests. No Home Assistant runtime required (unittest stdlib)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "custom_components" / "loadmanager"))

import core  # noqa: E402


def make_device(entity_id="switch.heater", priority=5, entity_type="switch", **kw):
    return core.Device(name=entity_id, entity_id=entity_id, entity_type=entity_type, priority=priority, **kw)


class TestParsePower(unittest.TestCase):
    def test_valid_numbers(self):
        self.assertEqual(core.parse_power("123.4"), 123.4)
        self.assertEqual(core.parse_power("-500"), -500.0)  # photovoltaic export stays visible
        self.assertEqual(core.parse_power(42), 42.0)

    def test_invalid(self):
        for raw in [None, "", "unknown", "unavailable", "none", "nan", "NaN", "abc", "inf", "-inf", float("nan"), float("inf")]:
            self.assertIsNone(core.parse_power(raw), raw)

    def test_normalize(self):
        self.assertEqual(core.normalize_power(-10), 0.0)
        self.assertEqual(core.normalize_power(10), 10.0)
        self.assertIsNone(core.normalize_power(None))


class TestPowerMonitor(unittest.TestCase):
    def test_time_weighted_window(self):
        pm = core.PowerMonitor()
        self.assertIsNone(pm.average(0))
        pm.add_to_history(1000, 0)
        self.assertEqual(pm.average(0), 1000)
        pm.add_to_history(4000, 15)
        self.assertEqual(pm.average(15), 1000)
        self.assertEqual(pm.average(20), 1750)
        self.assertEqual(pm.average(25), 2500)
        self.assertEqual(pm.average(35), 4000)
        pm.clear()
        self.assertIsNone(pm.average(36))

    def test_bursts_and_partial_window(self):
        pm = core.PowerMonitor()
        pm.add_to_history(0, 10)
        pm.add_to_history(2000, 12)
        pm.add_to_history(5000, 12)
        for i in range(1, 100):
            pm.add_to_history(2000, 12 + i / 1000)
        self.assertAlmostEqual(pm.average(14), 1000)
        self.assertAlmostEqual(pm.average(30), 1800)


class TestStateManager(unittest.TestCase):
    def test_thresholds_default(self):
        sm = core.StateManager(contracted_power=3000)
        self.assertAlmostEqual(sm.yellow_threshold, 3300.0)  # original float artifact 3300.0000000000005
        self.assertAlmostEqual(sm.red_threshold, 3990.0)
        self.assertEqual(sm.hysteresis, 50.0)

    def test_green_yellow_red(self):
        sm = core.StateManager(contracted_power=3000, timer_yellow_seconds=100, timer_red_seconds=10, loop_interval=5)
        self.assertEqual(sm.determine_zone(100, 100), core.ZONE_GREEN)
        self.assertEqual(sm.determine_zone(100, 3400), core.ZONE_YELLOW)  # yellow on average
        self.assertEqual(sm.determine_zone(4100, 100), core.ZONE_RED)  # red on instantaneous

    def test_red_hysteresis(self):
        sm = core.StateManager(contracted_power=3000)
        self.assertEqual(sm.determine_zone(4100, 4100), core.ZONE_RED)
        # inside hysteresis band (red_threshold - hysteresis, red_threshold] stays red
        self.assertEqual(sm.determine_zone(3980, 100), core.ZONE_RED)
        # below band -> not red anymore
        self.assertEqual(sm.determine_zone(3900, 100), core.ZONE_GREEN)

    def test_yellow_hysteresis(self):
        sm = core.StateManager(contracted_power=3000)
        self.assertEqual(sm.determine_zone(100, 3400), core.ZONE_YELLOW)
        self.assertEqual(sm.determine_zone(100, 3280), core.ZONE_YELLOW)  # hysteresis band
        self.assertEqual(sm.determine_zone(100, 3200), core.ZONE_GREEN)

    def test_timers_clamped_and_reset(self):
        sm = core.StateManager(contracted_power=3000, timer_yellow_seconds=10, timer_red_seconds=10, loop_interval=5)
        sm.update_timers(0, 15)
        self.assertEqual(sm.yellow_timer, 10)
        sm.reset_yellow_timer()
        self.assertEqual(sm.yellow_timer, 0)
        sm.update_timers(15, 0)
        self.assertEqual(sm.red_timer, 10)
        sm.reset_red_timer()
        self.assertEqual(sm.red_timer, 0)

    def test_unavailable_reset(self):
        sm = core.StateManager(contracted_power=3000)
        sm.update_timers(5, 0)
        sm.current_zone = core.ZONE_RED
        sm.reset_for_unavailable()
        self.assertEqual((sm.yellow_timer, sm.red_timer, sm.current_zone), (0, 0, core.ZONE_GREEN))


class TestSwitchOff(unittest.TestCase):
    def test_disconnection_order_ascending_and_skip_off(self):
        devices = [
            make_device("switch.a", priority=1),
            make_device("switch.b", priority=10),
            make_device("switch.c", priority=5),
        ]
        on = {"switch.b", "switch.c"}
        chosen = core.select_next_to_switch_off(devices, [], lambda d: d.entity_id in on)
        self.assertEqual(chosen.entity_id, "switch.c")  # order 1 is off; order 5 precedes order 10

    def test_order_one_is_shed_first(self):
        devices = [make_device("switch.a", priority=1), make_device("switch.b", priority=10)]
        chosen = core.select_next_to_switch_off(devices, [], lambda d: True)
        self.assertEqual(chosen.entity_id, "switch.a")

    def test_already_switched_off_excluded(self):
        devices = [make_device("switch.a", priority=1), make_device("switch.b", priority=10)]
        chosen = core.select_next_to_switch_off(devices, ["switch.b"], lambda d: True)
        self.assertEqual(chosen.entity_id, "switch.a")

    def test_none_when_all_off(self):
        self.assertIsNone(core.select_next_to_switch_off([make_device()], [], lambda d: False))

    def test_delay_between_switchoff(self):
        self.assertTrue(core.can_switch_off(100.0, None, 5))
        self.assertFalse(core.can_switch_off(100.0, 98.0, 5))
        self.assertTrue(core.can_switch_off(103.0, 98.0, 5))


class TestRestoreLogic(unittest.TestCase):
    def test_reserve_boundary_and_continuous_delay(self):
        for contract in (3000, 6000):
            logic = core.RestoreLogic(contracted_power=contract, delay_restore_seconds=60)
            dev = make_device(estimated_power=1200)
            limit = contract - 50 - 1200
            self.assertFalse(logic.is_safe_to_restore(dev, limit, 1200, 0))
            self.assertFalse(logic.is_safe_to_restore(dev, limit + 0.01, 1200, 60))
            self.assertFalse(logic.ready_since)
            self.assertFalse(logic.is_safe_to_restore(dev, limit, 1200, 61))
            self.assertTrue(logic.is_safe_to_restore(dev, limit, 1200, 121))

    def test_fixed_pause_even_after_repeated_shedding(self):
        rl = core.RestoreLogic(exponential_pause_base=5)
        dev = make_device(estimated_power=1000)
        for _ in range(10):
            rl.report_switch_off(dev, 100)
        rl.is_safe_to_restore(dev, 100, 1000, 104)
        self.assertFalse(rl.ready_since)
        rl.is_safe_to_restore(dev, 100, 1000, 105)
        self.assertEqual(rl.ready_since[dev.entity_id], 105)

    def test_full_sequence_pause_power_delay(self):
        rl = core.RestoreLogic(contracted_power=3000, delay_restore_seconds=60, exponential_pause_base=5)
        dev = make_device(estimated_power=1000)
        t0 = 1000.0
        rl.report_switch_off(dev, t0)

        # 1) within fixed pause -> no
        self.assertFalse(rl.is_safe_to_restore(dev, current_power=100, device_power=1000, now=t0 + 1))
        # 2) pause passed, but not enough power -> no (and ready_since reset)
        self.assertFalse(rl.is_safe_to_restore(dev, current_power=2500, device_power=1000, now=t0 + 10))
        # 3) power ok now -> starts ready timer, returns False first time
        self.assertFalse(rl.is_safe_to_restore(dev, current_power=100, device_power=1000, now=t0 + 11))
        # 4) final delay not elapsed -> no
        self.assertFalse(rl.is_safe_to_restore(dev, current_power=100, device_power=1000, now=t0 + 30))
        # 5) final delay elapsed -> yes
        self.assertTrue(rl.is_safe_to_restore(dev, current_power=100, device_power=1000, now=t0 + 72))

    def test_power_recheck_resets_ready_since(self):
        rl = core.RestoreLogic(contracted_power=3000, delay_restore_seconds=60)
        dev = make_device(estimated_power=1000)
        rl.report_switch_off(dev, 0.0)
        self.assertFalse(rl.is_safe_to_restore(dev, 0, 1000, 10.0))  # starts ready timer
        self.assertFalse(rl.is_safe_to_restore(dev, 2500, 1000, 20.0))  # power lost -> reset
        self.assertNotIn(dev.entity_id, rl.ready_since)
        self.assertFalse(rl.is_safe_to_restore(dev, 0, 1000, 30.0))  # restart timer
        self.assertTrue(rl.is_safe_to_restore(dev, 0, 1000, 91.0))

    def test_persistence_roundtrip(self):
        rl = core.RestoreLogic(contracted_power=3000)
        dev = make_device()
        rl.report_switch_off(dev, 123.0)
        rl.ready_since[dev.entity_id] = 456.0
        data = rl.as_dict()
        other = core.RestoreLogic()
        other.restore_from_dict(data)
        self.assertEqual(other.rejection_history, rl.rejection_history)
        self.assertEqual(other.ready_since, rl.ready_since)


class TestDevice(unittest.TestCase):
    def test_estimated_power_scalar(self):
        self.assertEqual(make_device(estimated_power=1300).estimated_power_for_mode("heat"), 1300.0)

    def test_estimated_power_climate_map(self):
        d = make_device(entity_type="climate", estimated_power={"heat": 950, "cool": 1200, "dry": 400})
        self.assertEqual(d.estimated_power_for_mode("cool"), 1200.0)
        self.assertEqual(d.estimated_power_for_mode("fan_only"), 950.0)  # heat fallback
        self.assertEqual(d.estimated_power_for_mode(None), 950.0)
        self.assertEqual(d.estimated_power_for_mode("heat"), 950.0)


class TestEventLog(unittest.TestCase):
    def test_max_five_and_format(self):
        log = core.EventLog(max_events=5)
        for i in range(7):
            log.add(core.Event(timestamp=1000.0 + i, type="DISTACCO", device=f"d{i}", priority=1, power=100.0))
        self.assertEqual(len(log.events), 5)
        self.assertEqual(log.events[0].device, "d6")  # most recent first
        self.assertIn("DISTACCO", log.formatted())
        self.assertEqual(core.EventLog().formatted(), "Nessun evento registrato")

    def test_roundtrip(self):
        log = core.EventLog()
        log.add(core.Event(timestamp=1.0, type="RIACCENSIONE", device="x", priority=3, power=5.0))
        other = core.EventLog()
        other.restore_from_list(log.as_list())
        self.assertEqual(other.as_list(), log.as_list())


if __name__ == "__main__":
    unittest.main()


class TestAggressiveMode(unittest.TestCase):
    def make(self, contracted=3000, ty=100, tr=10, loop=5):
        return core.StateManager(
            contracted_power=contracted, timer_yellow_seconds=ty, timer_red_seconds=tr,
            loop_interval=loop, yellow_factor=1.10, red_factor=1.33, hysteresis=50.0,
        )

    def test_strict_boundaries_preserve_fractional_watts(self):
        for power, aggressive, yellow, red in (
            (3000, True, 3150, 3450), (3000, False, 3300, 3990),
            (3050, True, 3202.5, 3507.5), (3050, False, 3355, 4056.5),
        ):
            sm = self.make(contracted=power)
            sm.set_aggressive(aggressive)
            self.assertEqual((sm.yellow_threshold, sm.red_threshold), (yellow, red))
            self.assertEqual(sm.determine_zone(yellow, yellow), core.ZONE_GREEN)
            self.assertEqual(sm.determine_zone(yellow + .01, yellow + .01), core.ZONE_YELLOW)
            self.assertEqual(sm.determine_zone(red, red), core.ZONE_YELLOW)
            self.assertEqual(sm.determine_zone(red + .01, red), core.ZONE_RED)
            self.assertEqual(sm.determine_zone(red - 49.99, red), core.ZONE_RED)
            self.assertEqual(sm.determine_zone(red - 50, red), core.ZONE_YELLOW)

    def test_normal_defaults(self):
        sm = self.make()
        self.assertEqual(sm.mode, "normal")
        self.assertAlmostEqual(sm.yellow_threshold, 3300.0)
        self.assertAlmostEqual(sm.red_threshold, 3990.0)
        self.assertEqual(sm.timer_yellow_seconds, 100)
        self.assertEqual(sm.timer_red_seconds, 10)

    def test_aggressive_thresholds_T_plus_S(self):
        sm = self.make()
        sm.set_aggressive(True)
        self.assertEqual(sm.mode, "aggressive")
        self.assertAlmostEqual(sm.yellow_threshold, 3000 * 1.05)   # 3150
        self.assertAlmostEqual(sm.red_threshold, 3000 * 1.15)      # 3450
        self.assertLess(sm.yellow_threshold, 3000 * 1.10)
        self.assertLess(sm.red_threshold, 3000 * 1.33)

    def test_aggressive_timing_divisor_and_floor(self):
        sm = self.make(ty=100, tr=10, loop=5)
        sm.set_aggressive(True)
        self.assertEqual(sm.timer_yellow_seconds, 33)              # 100/3
        self.assertEqual(sm.timer_red_seconds, 5)                  # max(1 ciclo, 10/3)
        self.assertGreaterEqual(sm.timer_yellow_seconds, sm.loop_interval)
        self.assertGreaterEqual(sm.timer_red_seconds, sm.loop_interval)

    def test_aggressive_never_below_floor_or_above_normal(self):
        sm = self.make(ty=6, tr=5, loop=5)
        sm.set_aggressive(True)
        self.assertEqual(sm.timer_yellow_seconds, 5)               # max(5, 6/3=2)
        self.assertEqual(sm.timer_red_seconds, 5)                  # max(5, 5/3=1.7); <= normal
        self.assertLessEqual(sm.timer_red_seconds, 5)

    def test_restoration_untouched_by_aggressive(self):
        # restoration lives in RestoreLogic, unaffected by StateManager.set_aggressive
        sm = self.make(); sm.set_aggressive(True)
        rl = core.RestoreLogic(contracted_power=3000, delay_restore_seconds=60, exponential_pause_base=5)
        self.assertEqual(rl.delay_restore_seconds, 60)
        self.assertEqual(rl.exponential_pause_base, 5)
        self.assertEqual(rl.contracted_power, 3000)

    def test_hysteresis_invariant(self):
        sm = self.make(); before = sm.hysteresis
        sm.set_aggressive(True)
        self.assertEqual(sm.hysteresis, before)

    def test_toggle_back_to_normal_restores_base(self):
        sm = self.make(ty=100, tr=10)
        sm.set_aggressive(True); sm.set_aggressive(False)
        self.assertEqual(sm.mode, "normal")
        self.assertAlmostEqual(sm.yellow_threshold, 3300.0)
        self.assertAlmostEqual(sm.red_threshold, 3990.0)
        self.assertEqual(sm.timer_yellow_seconds, 100)
        self.assertEqual(sm.timer_red_seconds, 10)

    def test_contracted_3kw_numbers(self):
        # Compare standard and aggressive thresholds across three contract sizes.
        for contracted, ny, nr, ay, ar in [
            (3000, 3300, 3990, 3150, 3450),
            (2000, 2200, 2660, 2100, 2300),
            (2500, 2750, 3325, 2625, 2875),
        ]:
            sm = self.make(contracted=contracted)
            self.assertAlmostEqual(sm.yellow_threshold, ny); self.assertAlmostEqual(sm.red_threshold, nr)
            sm.set_aggressive(True)
            self.assertAlmostEqual(sm.yellow_threshold, ay); self.assertAlmostEqual(sm.red_threshold, ar)


class TestAggressiveCustomSettings(unittest.TestCase):
    def test_stricter_normal_thresholds_are_never_raised(self):
        sm = core.StateManager(yellow_factor=1.01, red_factor=1.02)
        before = (sm.yellow_threshold, sm.red_threshold)
        sm.set_aggressive(True)
        self.assertEqual((sm.yellow_threshold, sm.red_threshold), before)

    def test_short_normal_timers_are_never_lengthened(self):
        sm = core.StateManager(timer_yellow_seconds=2, timer_red_seconds=1, loop_interval=5)
        sm.set_aggressive(True)
        self.assertEqual(sm.timer_yellow_seconds, 2)
        self.assertEqual(sm.timer_red_seconds, 1)
