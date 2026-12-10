"""Home Assistant adapter around the pure core.

Replaces every AppDaemon call from Load Manager v2.2:
  hass.get_state            -> hass.states.get
  hass.call_service         -> hass.services.async_call
  hass.listen_state         -> async_track_state_change_event
  hass.run_every            -> async_track_time_interval
  mqtt/publish + discovery  -> native entities (see sensor.py / switch.py / event.py)
  notify.notify             -> notify service async_call
  climate_states.json       -> homeassistant.helpers.storage.Store
  datetime.datetime.now     -> time.time (UTC epoch) / homeassistant.util.dt.utcnow
"""

from __future__ import annotations

import logging
import time
from datetime import timedelta
from typing import Any

from homeassistant.const import ATTR_ENTITY_ID, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store

from .const import STORAGE_KEY, STORAGE_VERSION
from .core import (
    CLIMATE_OFF,
    DEFAULT_CLIMATE_MODE,
    Device,
    Event as LoadManagerEvent,
    EventLog,
    PowerMonitor,
    RestoreLogic,
    StateManager,
    ZONE_OFF,
    ZONE_RED,
    ZONE_STARTUP,
    ZONE_UNAVAILABLE,
    ZONE_YELLOW,
    can_switch_off,
    normalize_power,
    parse_power,
    select_next_to_switch_off,
)

_LOGGER = logging.getLogger(__name__)


class LoadManagerController:
    """One configured load-management instance (one config entry)."""

    def __init__(self, hass: HomeAssistant, entry_id: str, config: dict[str, Any]) -> None:
        self.hass = hass
        self.entry_id = entry_id
        self.config = config

        self.is_active: bool = True
        self.aggressive: bool = False

        # Config (defaults identical to AppDaemon v2.2; hardcoded ones now configurable)
        self.power_sensor: str = config["power_sensor"]
        self.contracted_power: float = float(config.get("contracted_power", 3000))
        self.loop_interval: int = int(config.get("loop_interval_seconds", 5))
        self.delay_between_switchoff: float = float(config.get("delay_between_switchoff", 5))
        self.timer_red_seconds: int = int(config.get("timer_red_seconds", 10))
        self.timer_yellow_seconds: int = int(config.get("timer_yellow_seconds", 100))
        self.notification_service: str | None = config.get("notification_service") or None

        self.devices: list[Device] = [_device_from_config(d) for d in config.get("devices", [])]

        # Pure core
        self.power_monitor = PowerMonitor()
        self.state_manager = StateManager(
            contracted_power=self.contracted_power,
            timer_yellow_seconds=self.timer_yellow_seconds,
            timer_red_seconds=self.timer_red_seconds,
            loop_interval=self.loop_interval,
            yellow_factor=float(config.get("yellow_factor", 1.10)),
            red_factor=float(config.get("red_factor", 1.33)),
            hysteresis=float(config.get("hysteresis", 50.0)),
        )
        self.restore_logic = RestoreLogic(
            contracted_power=self.contracted_power,
            delay_restore_minutes=int(config.get("delay_restore_minutes", 1)),
            exponential_pause_base=int(config.get("exponential_pause_base", 5)),
        )
        self.event_log = EventLog()

        # Runtime state (persisted; see Store below)
        self.devices_switched_off: list[str] = []  # entity ids
        self.saved_climate_modes: dict[str, str] = {}
        self.last_switchoff_time: float | None = None
        self.startup_counter: int = 0
        self.startup_limit: int = int(config.get("startup_limit", 4))

        # Latest readings for entities
        self.real_power: float | None = None
        self.normalized_power: float | None = None
        self.average_power: float | None = None
        self.zone: str = ZONE_STARTUP

        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, f"{STORAGE_KEY}.{entry_id}")
        self._unsub_time = None
        self._update_listeners: list = []

    # --- lifecycle ---------------------------------------------------------

    async def async_start(self) -> None:
        await self._async_load_storage()
        self._unsub_time = async_track_time_interval(
            self.hass, self._async_tick, timedelta(seconds=self.loop_interval)
        )
        await self.async_tick()

    async def async_stop(self) -> None:
        if self._unsub_time is not None:
            self._unsub_time()
            self._unsub_time = None
        await self._async_save_storage()

    def add_update_listener(self, listener) -> None:
        self._update_listeners.append(listener)

    def _notify_entities(self) -> None:
        for listener in self._update_listeners:
            listener()

    # --- persistence -------------------------------------------------------

    async def _async_load_storage(self) -> None:
        data = await self._store.async_load() or {}
        self.is_active = bool(data.get("is_active", True))
        self.aggressive = bool(data.get("aggressive", False))
        self.state_manager.set_aggressive(self.aggressive)
        self.devices_switched_off = list(data.get("devices_switched_off", []))
        self.saved_climate_modes = dict(data.get("saved_climate_modes", {}))
        self.last_switchoff_time = data.get("last_switchoff_time")
        self.event_log.restore_from_list(data.get("events", []))
        self.restore_logic.restore_from_dict(data.get("restore", {}))

    async def _async_save_storage(self) -> None:
        await self._store.async_save(
            {
                "is_active": self.is_active,
                "aggressive": self.aggressive,
                "devices_switched_off": self.devices_switched_off,
                "saved_climate_modes": self.saved_climate_modes,
                "last_switchoff_time": self.last_switchoff_time,
                "events": self.event_log.as_list(),
                "restore": self.restore_logic.as_dict(),
            }
        )

    # --- main cycle --------------------------------------------------------

    async def _async_tick(self, _now=None) -> None:
        await self.async_tick()

    async def async_tick(self) -> None:
        real_p = self._read_power(self.power_sensor)

        if real_p is None:
            # Serramanna fail-safe: pause without switching anything
            self.real_power = None
            self.normalized_power = None
            self.average_power = None
            self.power_monitor.clear()
            self.state_manager.reset_for_unavailable()
            self.restore_logic.clear_ready_since()
            self.startup_counter = 0
            self.zone = ZONE_UNAVAILABLE if self.is_active else ZONE_OFF
            self._notify_entities()
            return

        norm_p = normalize_power(real_p) or 0.0
        self.real_power = real_p
        self.normalized_power = norm_p
        self.power_monitor.add_to_history(norm_p)
        avg_p = self.power_monitor.average()
        if avg_p is None:  # cannot happen after add_to_history, kept for safety
            avg_p = norm_p
        self.average_power = avg_p

        if not self.is_active:
            self.zone = ZONE_OFF
            self._notify_entities()
            return

        # startup stabilisation (~startup_limit * loop_interval seconds)
        if self.startup_counter < self.startup_limit:
            self.startup_counter += 1
            self.zone = ZONE_STARTUP
            self._notify_entities()
            return

        zone = self.state_manager.determine_zone(norm_p, avg_p)
        self.zone = zone

        if zone == ZONE_RED:
            self.state_manager.increment_red_timer()
            if self.state_manager.red_timer >= self.state_manager.timer_red_seconds:
                await self._switch_off_step()
                self.state_manager.reset_red_timer()
        elif zone == ZONE_YELLOW:
            self.state_manager.reset_red_timer()
            self.state_manager.increment_yellow_timer()
            if self.state_manager.yellow_timer >= self.state_manager.timer_yellow_seconds:
                await self._switch_off_step()
                self.state_manager.reset_yellow_timer()
        else:
            self.state_manager.reset_red_timer()
            self.state_manager.reset_yellow_timer()
            await self._restore_step(avg_p)

        self._notify_entities()
        await self._async_save_storage()

    # --- switch off --------------------------------------------------------

    async def _switch_off_step(self) -> None:
        now = time.time()
        if not can_switch_off(now, self.last_switchoff_time, self.delay_between_switchoff):
            _LOGGER.debug("Delay between switchoffs not elapsed, skipping")
            return

        device = select_next_to_switch_off(self.devices, self.devices_switched_off, self._is_device_on)
        if device is None:
            _LOGGER.warning("No powered-on device found to shed")
            return

        ok = await self._turn_off(device)
        if ok and device.entity_id not in self.devices_switched_off:
            self.devices_switched_off.append(device.entity_id)
            self.last_switchoff_time = now
            self.restore_logic.report_switch_off(device, now)
            power = self._device_power(device)
            self.event_log.add(LoadManagerEvent(timestamp=now, type="DISTACCO", device=device.name, priority=device.priority, power=power))
            await self._notify(
                "Gestione Carichi - Distacco",
                f"⚠️ DEVICE STACCATO\nNome: {device.name}\nPriorita': {device.priority}",
            )

    # --- restore -----------------------------------------------------------

    async def _restore_step(self, current_power: float) -> None:
        if not self.devices_switched_off:
            return

        entity_id = self.devices_switched_off[-1]
        device = self._device_by_entity_id(entity_id)
        if device is None:
            self.devices_switched_off.pop()
            return

        # already powered on manually -> drop from list, no action
        if self._is_device_on(device):
            self.devices_switched_off.pop()
            self.restore_logic.clear_device_history(entity_id)
            return

        now = time.time()
        device_power = self._device_power(device)
        if not self.restore_logic.is_safe_to_restore(device, current_power, device_power, now):
            return

        ok = await self._turn_on(device)
        if ok:
            self.devices_switched_off.pop()
            self.restore_logic.clear_device_history(entity_id)
            power = self._device_power(device)
            self.event_log.add(LoadManagerEvent(timestamp=now, type="RIACCENSIONE", device=device.name, priority=device.priority, power=power))
            await self._notify(
                "Gestione Carichi - Riaccensione",
                f"✅ DEVICE RIACCESO\nNome: {device.name}\nPriorita': {device.priority}",
            )

    # --- device control ----------------------------------------------------

    def _is_device_on(self, device: Device) -> bool:
        state = self.hass.states.get(device.entity_id)
        if state is None:
            return False
        if device.entity_type == "climate":
            return state.state not in (CLIMATE_OFF, STATE_UNAVAILABLE, STATE_UNKNOWN)
        return state.state == "on"

    def _device_power(self, device: Device) -> float:
        if device.power_sensor:
            value = parse_power(self._raw_state(device.power_sensor))
            if value is not None:
                return value
        mode = None
        if device.entity_type == "climate":
            state = self.hass.states.get(device.entity_id)
            mode = self.saved_climate_modes.get(
                device.entity_id,
                state.state if state is not None else DEFAULT_CLIMATE_MODE,
            )
        return device.estimated_power_for_mode(mode)

    async def _turn_off(self, device: Device) -> bool:
        try:
            if device.entity_type == "climate":
                state = self.hass.states.get(device.entity_id)
                if state is not None and state.state not in (CLIMATE_OFF, STATE_UNAVAILABLE, STATE_UNKNOWN):
                    self.saved_climate_modes[device.entity_id] = state.state
                await self.hass.services.async_call(
                    "climate",
                    "set_hvac_mode",
                    {ATTR_ENTITY_ID: device.entity_id, "hvac_mode": CLIMATE_OFF},
                    blocking=True,
                )
            else:
                await self.hass.services.async_call(
                    device.entity_type, "turn_off", {ATTR_ENTITY_ID: device.entity_id}, blocking=True
                )
            return True
        except Exception:  # noqa: BLE001 - never break the control loop on a device error
            _LOGGER.exception("Error turning off %s", device.entity_id)
            return False

    async def _turn_on(self, device: Device) -> bool:
        try:
            if device.entity_type == "climate":
                mode = self.saved_climate_modes.get(device.entity_id, DEFAULT_CLIMATE_MODE)
                await self.hass.services.async_call(
                    "climate",
                    "set_hvac_mode",
                    {ATTR_ENTITY_ID: device.entity_id, "hvac_mode": mode},
                    blocking=True,
                )
            else:
                await self.hass.services.async_call(
                    device.entity_type, "turn_on", {ATTR_ENTITY_ID: device.entity_id}, blocking=True
                )
            return True
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Error turning on %s", device.entity_id)
            return False

    # --- notifications -----------------------------------------------------

    async def _notify(self, title: str, message: str) -> None:
        if not self.notification_service:
            return
        domain, _, service = self.notification_service.partition(".")
        if not service:
            domain, service = "notify", domain
        try:
            await self.hass.services.async_call(domain, service, {"title": title, "message": message}, blocking=False)
        except Exception:  # noqa: BLE001 - notifications must not break control
            _LOGGER.warning("Notification service %s unreachable", self.notification_service)

    # --- helpers -----------------------------------------------------------

    def _read_power(self, entity_id: str) -> float | None:
        return parse_power(self._raw_state(entity_id))

    def _raw_state(self, entity_id: str) -> Any:
        state = self.hass.states.get(entity_id)
        if state is None:
            return None
        return state.state

    def _device_by_entity_id(self, entity_id: str) -> Device | None:
        for device in self.devices:
            if device.entity_id == entity_id:
                return device
        return None

    # --- user actions ------------------------------------------------------

    async def async_set_active(self, active: bool) -> None:
        self.is_active = active
        self._notify_entities()
        await self._async_save_storage()

    async def async_set_aggressive(self, aggressive: bool) -> None:
        """Toggle aggressive mode. Derived from normal config; restoration untouched."""
        self.aggressive = aggressive
        self.state_manager.set_aggressive(aggressive)
        self._notify_entities()
        await self._async_save_storage()

    @property
    def mode(self) -> str:
        return self.state_manager.mode

    # --- entity-facing read model ------------------------------------------

    @property
    def shed_devices(self) -> list[Device]:
        return [d for d in (self._device_by_entity_id(e) for e in self.devices_switched_off) if d is not None]


def _device_from_config(data: dict[str, Any]) -> Device:
    entity_id = data.get("entity_id") or data.get("switch") or data.get("climate") or data.get("input_boolean")
    entity_type = data.get("entity_type") or (entity_id.split(".", 1)[0] if entity_id else "switch")
    estimated = data.get("estimated_power", 0)
    return Device(
        name=str(data.get("name", entity_id or "unknown")),
        entity_id=str(entity_id),
        entity_type=str(entity_type),
        priority=int(data.get("priority", 0)),
        power_sensor=data.get("power_sensor"),
        estimated_power=estimated if isinstance(estimated, dict) else float(estimated or 0),
        enabled=bool(data.get("enabled", True)),
    )
