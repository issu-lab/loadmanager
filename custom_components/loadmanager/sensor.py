"""Native sensor platform (replaces MQTT-discovery sensors)."""

from __future__ import annotations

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
            ShedDevicesSensor(controller),
            LastEventSensor(controller),
            DisconnectionCountdownSensor(controller),
        ]
    )


class ZoneSensor(LoadManagerEntity, SensorEntity):
    """Current zone: green / yellow / red / unavailable / startup / off."""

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
            "pending_command": self._controller.pending_command,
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
    """Formatted recent events (latest five disconnection/restoration)."""

    _attr_icon = "mdi:history"

    def __init__(self, controller) -> None:
        super().__init__(controller, "last_event", "Registro Eventi")

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["none", "shed", "restored"]

    @property
    def native_value(self) -> str:
        events = self._controller.event_log.events
        if not events:
            return "none"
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
        if not c.is_active or c.pending_command:
            return None
        sm = c.state_manager
        if c.zone == ZONE_RED:
            return max(0, sm.timer_red_seconds - sm.red_timer)
        if c.zone == ZONE_YELLOW:
            return max(0, sm.timer_yellow_seconds - sm.yellow_timer)
        return None
