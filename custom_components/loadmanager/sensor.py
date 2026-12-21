"""Native sensor platform (replaces MQTT-discovery sensors)."""

from __future__ import annotations

import math
import time
from datetime import datetime

from homeassistant.util import dt as dt_util
from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import UnitOfPower
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .core import ZONE_YELLOW, ZONE_RED
from .entity import LoadManagerEntity


async def async_setup_entry(hass: HomeAssistant, entry, async_add_entities: AddEntitiesCallback) -> None:
    controller = entry.runtime_data
    async_add_entities(
        [
            ZoneSensor(controller),
            RealPowerSensor(controller),
            AveragePowerSensor(controller),
            ManagedLoadsSensor(controller),
            AvailableMarginSensor(controller),
            ShedDevicesSensor(controller),
            LastEventSensor(controller),
            DisconnectionCountdownSensor(controller),
            RestorationCountdownSensor(controller),
            RestorationStatusSensor(controller),
            InterventionDetailSensor(controller),
        ]
    )


class ZoneSensor(LoadManagerEntity, SensorEntity):
    """Current zone: green / yellow / red / unavailable / startup / off."""

    _unrecorded_attributes = frozenset({
        "report_age_s", "report_interval_s", "late_reports_pct", "red_timer", "yellow_timer",
        "pending_command", "pending_commands",
    })

    _attr_icon = "mdi:traffic-light"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["off", "startup", "green", "yellow", "red", "power_unavailable"]

    def __init__(self, controller) -> None:
        super().__init__(controller, "zone", "Stato Carico")

    @property
    def native_value(self) -> str | None:
        return "power_unavailable" if self._controller.zone == "unavailable" else self._controller.zone

    @property
    def extra_state_attributes(self) -> dict:
        sm = self._controller.state_manager
        return {
            "pending_command": dict(self._controller.pending_command or {}) or None,
            "pending_commands": [dict(cmd) for cmd in self._controller.pending_commands.values()],
            "storage_error": self._controller.storage_error,
            "power_error": self._controller.power_error,
            "repair_available": bool(self._controller.repair_targets),
            "invalid_settings": bool(self._controller.config_errors),
            "irregular_reports": self._controller.irregular_reports,
            "late_reports_pct": self._controller.late_percent,
            "storage_locked": self._controller.storage_locked,
            "settings_warnings": self._controller.settings_warnings,
            "no_shedding_candidate": self._controller.no_candidate,
            "report_age_s": self._controller.report_age,
            "report_interval_s": self._controller.report_interval,
            "max_power_age": self._controller.config.get("max_power_age", 60),
            "power_status": self._controller.power_status,
            "slow_reports": self._controller.slow_reports,
            "power_reliable": not (self._controller.config_errors or self._controller.power_error
                                   or self._controller.slow_reports
                                   or self._controller.irregular_reports),
            "yellow_timer": sm.yellow_timer,
            "red_timer": sm.red_timer,
            "yellow_threshold": sm.yellow_threshold,
            "red_threshold": sm.red_threshold,
            "hysteresis": sm.hysteresis,
            "system_status": "ON" if self._controller.is_active else "OFF",
            "yellow_zone": self._controller.zone == ZONE_YELLOW,
            "mode": self._controller.mode,
            "aggressive": self._controller.aggressive,
        }


class _PowerSensor(LoadManagerEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfPower.WATT


class RealPowerSensor(_PowerSensor):
    """Original reading, including photovoltaic export (negative)."""

    def __init__(self, controller) -> None:
        super().__init__(controller, "real_power", "Potenza Reale")

    @property
    def native_value(self) -> float | None:
        return self._controller.real_power


class AveragePowerSensor(_PowerSensor):
    """Normalized moving-average power used for zone decisions."""

    def __init__(self, controller) -> None:
        super().__init__(controller, "average_power", "Potenza Media Mobile")

    @property
    def native_value(self) -> float | None:
        return self._controller.average_power


class ManagedLoadsSensor(LoadManagerEntity, SensorEntity):
    """Enabled count plus all configured loads in shedding order."""

    _unrecorded_attributes = frozenset({'loads'})

    _attr_icon = "mdi:format-list-numbered"

    def __init__(self, controller) -> None:
        super().__init__(controller, "managed_loads", "Managed loads")

    @property
    def native_value(self) -> int:
        return sum(d.enabled for d in self._controller.devices)

    @property
    def extra_state_attributes(self) -> dict:
        loads = self._controller.managed_loads
        return {
            "loads": loads, "total": len(loads),
            "on": sum(d["enabled"] and d["state"] == "on" for d in loads),
            "shed": sum(d["shed_by_loadmanager"] for d in loads),
            "unavailable": sum(d["state"] == "unavailable" for d in loads),
        }


class AvailableMarginSensor(_PowerSensor):
    """Distance to yellow, independent of the contracted restoration budget."""

    _unrecorded_attributes = frozenset({'instantaneous_margin'})

    def __init__(self, controller) -> None:
        super().__init__(controller, "available_margin", "Available margin")

    @property
    def native_value(self) -> float | None:
        c = self._controller
        if c.average_power is None:
            return None
        return c.state_manager.yellow_threshold - c.average_power

    @property
    def extra_state_attributes(self) -> dict:
        c = self._controller
        sm = c.state_manager
        return {
            "yellow_threshold": sm.yellow_threshold, "red_threshold": sm.red_threshold,
            "contracted_power": c.contracted_power,
            "instantaneous_margin": (
                sm.yellow_threshold - c.normalized_power if c.normalized_power is not None else None
            ),
        }


class ShedDevicesSensor(LoadManagerEntity, SensorEntity):
    """Devices currently shed by Load Manager."""

    _attr_icon = "mdi:power-plug-off"

    def __init__(self, controller) -> None:
        super().__init__(controller, "shed_devices", "Carichi Distaccati")

    @property
    def native_value(self) -> int:
        return len(self._controller.devices_switched_off)

    @property
    def extra_state_attributes(self) -> dict:
        return {
            "entities": list(self._controller.devices_switched_off),
            "devices": [d.name for d in self._controller.shed_devices],
        }


class LastEventSensor(LoadManagerEntity, SensorEntity):
    """Formatted recent events (latest twenty disconnection/restoration)."""

    _unrecorded_attributes = frozenset({'events'})

    _attr_icon = "mdi:history"

    def __init__(self, controller) -> None:
        super().__init__(controller, "last_event", "Registro Eventi")

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["none", "shed", "restored", "external"]

    @property
    def native_value(self) -> str:
        events = self._controller.event_log.events
        if not events:
            return "none"
        if events[0].type == "EXTERNAL":
            return "external"
        return "shed" if events[0].type == "DISTACCO" else "restored"

    @property
    def extra_state_attributes(self) -> dict:
        events = self._controller.event_log.events
        latest = events[0] if events else None
        return {"events": self._controller.event_log.as_list(),
                "device": latest.device if latest else None,
                "disconnection_order": latest.priority if latest else None,
                "timestamp": latest.timestamp if latest else None,
                "reason": latest.reason if latest else "unspecified"}


class DisconnectionCountdownSensor(LoadManagerEntity, SensorEntity):
    """Remaining threshold persistence time, not a promise of a device command."""

    _attr_native_unit_of_measurement = "s"
    _attr_icon = "mdi:timer-sand"

    def __init__(self, controller) -> None:
        super().__init__(controller, "disconnection_countdown", "Disconnection countdown")

    @property
    def native_value(self) -> float | None:
        c = self._controller
        if not c.is_active or c.blocked or not c.shedding_candidate:
            return 0
        if c.zone not in (ZONE_RED, ZONE_YELLOW):
            return 0
        threshold, _ = c.next_threshold
        return max(math.ceil(c.interload_remaining), 0 if c.awaiting_shed else threshold)

    @property
    def extra_state_attributes(self) -> dict:
        device = self._controller.shedding_candidate
        return {"entity_id": device.entity_id if device else None,
                "device": device.name if device else None}


def _restoration_progress(c) -> tuple[str, int, str | None]:
    """Read the controller's current restore gates without advancing any timer."""
    if not c.is_active:
        return "off", 0, None
    if c.pending_command:
        return "pending_command", 0, c.pending_command.get("entity_id")
    if not c.devices_switched_off:
        return "idle", 0, None
    entity_id = c.restore_candidate
    if not entity_id:
        for key in reversed(c.devices_switched_off):
            if c.restore_block(key) != "suspended":
                return "load_unavailable", 0, key
        key = min(c.devices_switched_off, key=c.suspended.get)
        return "suspended", max(0, math.ceil(c.suspended[key] - time.time())), key
    device = c._device_by_entity_id(entity_id)
    if c.zone in ("unavailable", "startup") or c.average_power is None or c.normalized_power is None:
        return "power_unavailable", 0, entity_id
    state = c.hass.states.get(entity_id)
    if device is None or not device.enabled or state is None or state.state != "off":
        return "load_unavailable", 0, entity_id
    power = c._device_power(device)
    if power <= 0:
        return "load_unavailable", 0, entity_id
    logic = c.restore_logic
    if c.zone != "green":
        return "waiting_power", 0, entity_id
    now = time.time()
    last_off = logic.rejection_history.get(entity_id)
    if last_off:
        remaining = logic.exponential_pause_base - (now - float(last_off["timestamp"]))
        if remaining > 0:
            return "backoff", math.ceil(remaining), entity_id
    if max(c.average_power, c.normalized_power) + power > logic.contracted_power:
        return "waiting_power", 0, entity_id
    ready = logic.ready_since.get(entity_id)
    if ready is None:
        return "checking", 0, entity_id
    return "countdown", max(0, math.ceil(logic.delay_restore_seconds - (time.monotonic() - ready))), entity_id


class RestorationCountdownSensor(LoadManagerEntity, SensorEntity):
    """Remaining time in the current timed restore phase, zero otherwise."""

    _attr_native_unit_of_measurement = "s"
    _attr_icon = "mdi:timer-play-outline"

    def __init__(self, controller) -> None:
        super().__init__(controller, "restoration_countdown", "Restoration countdown")

    @property
    def native_value(self) -> int:
        return _restoration_progress(self._controller)[1]

    @property
    def extra_state_attributes(self) -> dict:
        phase, _, entity_id = _restoration_progress(self._controller)
        return {"phase": phase, "entity_id": entity_id}


class RestorationStatusSensor(LoadManagerEntity, SensorEntity):
    """Explain why a shed load is waiting instead of promising a restore time."""

    _unrecorded_attributes = frozenset({'remaining_seconds'})

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["off", "idle", "pending_command", "power_unavailable",
                     "suspended", "load_unavailable", "waiting_power", "backoff", "checking", "countdown"]
    _attr_icon = "mdi:power-plug-outline"

    def __init__(self, controller) -> None:
        super().__init__(controller, "restoration_status", "Restoration status")

    @property
    def native_value(self) -> str:
        return _restoration_progress(self._controller)[0]

    @property
    def extra_state_attributes(self) -> dict:
        c = self._controller
        phase, seconds, entity_id = _restoration_progress(c)
        device = self._controller._device_by_entity_id(entity_id) if entity_id else None
        expected = available = missing = None
        if device and phase in ("checking", "waiting_power", "countdown", "backoff"):
            expected = c._device_power(device)  # load confirmed off, read only
            available = c.contracted_power - max(c.average_power, c.normalized_power)
            if phase == "waiting_power" and c.zone == "green" and expected > available:
                missing = math.ceil(expected - available)
        return {"entity_id": entity_id, "device": device.name if device else None,
                "remaining_seconds": seconds, "expected_w": expected,
                "available_w": available, "missing_w": missing}


class InterventionDetailSensor(LoadManagerEntity, SensorEntity):
    """Human-readable latest intervention directly in the entity state."""

    _attr_icon = "mdi:text-box-clock-outline"

    def __init__(self, controller) -> None:
        super().__init__(controller, "intervention_detail", "Intervention detail")

    @property
    def native_value(self) -> str:
        italian = self._controller.hass.config.language == "it"
        events = self._controller.event_log.events
        if not events:
            return "Nessun intervento" if italian else "No intervention"
        event = events[0]
        label = ("Distacco" if event.type == "DISTACCO" else "Ripristino") if italian else (
            "Disconnected" if event.type == "DISTACCO" else "Restored")
        if event.type == "EXTERNAL":
            label = "Riaccensione esterna" if italian else "External activation"
        reasons = {
            "external": ("fuori gestione", "external control"),
            "cycle_protection": ("ripristino sospeso", "restoration suspended"),
            "red_threshold": ("soglia rossa", "red threshold"),
            "yellow_threshold": ("soglia di attenzione", "attention threshold"),
            "power_available": ("potenza disponibile", "power available"),
            "unspecified": ("motivo non registrato", "reason not recorded"),
        }
        reason = reasons.get(event.reason, reasons["unspecified"])[0 if italian else 1]
        stamp = dt_util.as_local(datetime.fromtimestamp(event.timestamp, tz=dt_util.UTC)).strftime("%d/%m %H:%M:%S")
        order = "ordine" if italian else "order"
        return f"{label}: {event.device[:100]} · {order} {event.priority:g} · {reason} · {stamp}"[:255]
