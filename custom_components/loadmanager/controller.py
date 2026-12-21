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

import asyncio
from copy import deepcopy
import logging
import math
import time
from time import monotonic
from datetime import timedelta
from typing import Any

from homeassistant.components import persistent_notification
from homeassistant.const import ATTR_ENTITY_ID, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store

from .const import DEFAULT_CYCLE_PROTECTION, DEFAULT_SUSPENSION_MINUTES, STORAGE_KEY, STORAGE_VERSION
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


class VerifiedStore(Store):
    """HA can log a failed write and return normally from async_save."""

    written = False

    async def _async_write_data(self, data):
        await super()._async_write_data(data)
        self.written = True


class LoadManagerController:
    """One configured load-management instance (one config entry)."""

    def __init__(self, hass: HomeAssistant, entry_id: str, config: dict[str, Any]) -> None:
        self.hass = hass
        self.entry_id = entry_id
        self.config = config

        self.is_active: bool = False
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
            hysteresis=float(config.get("hysteresis", min(50, self.contracted_power / 10))),
        )
        self.restore_logic = RestoreLogic(
            contracted_power=self.contracted_power,
            delay_restore_seconds=int(config.get("delay_restore_seconds", 60)),
            exponential_pause_base=int(config.get("exponential_pause_base", 5)),
        )
        self.event_log = EventLog()

        # Runtime state (persisted; see Store below)
        self.devices_switched_off: list[str] = []  # entity ids
        self.saved_climate_modes: dict[str, str] = {}
        self.last_switchoff_time: float | None = None
        self.observed_power: dict[str, float] = {}
        self.pending_commands: dict[str, dict] = {}
        self.restores: dict[str, list[float]] = {}
        self.suspended: dict[str, float] = {}
        self._save_lock = asyncio.Lock()
        self._saved = None
        self._saved_at = 0.0
        self._last_dispatch = None
        self._last_sample = None
        self._zone_start = None
        self._continuing_overload = False
        self._alerts = set()
        self.storage_error = False
        self.power_error = False
        self.invalid_hysteresis = self.state_manager.hysteresis > self.contracted_power / 10
        self._tick_lock = asyncio.Lock()
        self._stopping = False
        self._shutdown = False
        self.startup_counter: int = 0
        self.startup_limit: int = int(config.get("startup_limit", 4))

        # Latest readings for entities
        self.real_power: float | None = None
        self.normalized_power: float | None = None
        self.average_power: float | None = None
        self.zone: str = ZONE_STARTUP

        self._store = VerifiedStore(hass, STORAGE_VERSION, f"{STORAGE_KEY}.{entry_id}", atomic_writes=True)
        self._unsub_time = None
        self._update_listeners: list = []

    # --- lifecycle ---------------------------------------------------------

    async def async_start(self) -> None:
        await self._async_load_storage()
        # Alerts survive a config-entry reload in Home Assistant.
        for key in ("storage", "uncertain", "power", "hysteresis"):
            persistent_notification.async_dismiss(self.hass, f"loadmanager_{self.entry_id}_{key}")
        self._unsub_time = async_track_time_interval(
            self.hass, self._async_tick, timedelta(seconds=self.loop_interval)
        )
        await self.async_tick()

    async def async_shutdown(self, _event) -> None:
        """HA defers Store writes to its final-write event during shutdown."""
        self._shutdown = True
        await self.async_stop()

    async def async_stop(self) -> None:
        self._stopping = True
        if self._unsub_time is not None:
            self._unsub_time()
            self._unsub_time = None
        async with self._tick_lock:
            await self._async_save_storage(force=True)

    def add_update_listener(self, listener) -> None:
        self._update_listeners.append(listener)

    def _notify_entities(self) -> None:
        for listener in self._update_listeners:
            listener()

    # --- persistence -------------------------------------------------------

    async def _async_load_storage(self) -> None:
        data = await self._store.async_load() or {}
        self.is_active = bool(data.get("is_active", False))
        self.aggressive = bool(data.get("aggressive", False))
        self.state_manager.set_aggressive(self.aggressive)
        self.devices_switched_off = list(data.get("devices_switched_off", []))
        self.saved_climate_modes = dict(data.get("saved_climate_modes", {}))
        self.last_switchoff_time = data.get("last_switchoff_time")
        self.event_log.restore_from_list(data.get("events", []))
        self.restore_logic.restore_from_dict(data.get("restore", {}))
        self.restore_logic.clear_ready_since()
        self.observed_power = dict(data.get("observed_power", {}))
        legacy = data.get("pending_command")
        commands = data.get("pending_commands", [legacy] if legacy else [])
        self.pending_commands = {cmd["entity_id"]: cmd for cmd in commands}
        if self.last_switchoff_time is not None:
            self._last_dispatch = monotonic() - max(0, time.time() - self.last_switchoff_time)
        if self.config.get("cycle_protection", DEFAULT_CYCLE_PROTECTION):
            self.restores = data.get("restores", {})
            self.suspended = data.get("suspended", {})
        self._saved = deepcopy(data)
        self._saved_at = monotonic()

    @property
    def pending_command(self):
        return next(iter(self.pending_commands.values()), None)

    def _alert(self, key, active, it="", en=""):
        if active == (key in self._alerts):
            return
        uid = f"loadmanager_{self.entry_id}_{key}"
        if active:
            self._alerts.add(key)
            message = it if self.hass.config.language == "it" else en
            persistent_notification.async_create(self.hass, message, "loadManager", uid)
        else:
            self._alerts.discard(key)
            persistent_notification.async_dismiss(self.hass, uid)

    async def _async_save_storage(self, *, force=False) -> bool:
        async with self._save_lock:
            data = deepcopy({
                "is_active": self.is_active,
                "aggressive": self.aggressive,
                "devices_switched_off": self.devices_switched_off,
                "saved_climate_modes": self.saved_climate_modes,
                "last_switchoff_time": self.last_switchoff_time,
                "events": self.event_log.as_list(),
                "restore": {"rejection_history": self.restore_logic.rejection_history},
                "observed_power": self.observed_power,
                "pending_command": self.pending_command,
                "pending_commands": list(self.pending_commands.values()),
                "restores": self.restores,
                "suspended": self.suspended,
            })
            if self._saved is not None and not self.storage_error:
                if data == self._saved:
                    return True
                if not force and monotonic() - self._saved_at < 300 and all(
                    k == "observed_power" or self._saved.get(k) == v for k, v in data.items()
                ):
                    return True
            self._store.written = False
            try:
                await self._store.async_save(data)
                if self._shutdown:
                    return False
            except Exception:
                _LOGGER.exception("Cannot save loadManager state")
            self.storage_error = not self._store.written
            self._alert("storage", self.storage_error,
                        "Salvataggio fallito. Interventi sospesi.",
                        "Storage failed. Actions paused.")
            if self.storage_error:
                for command in self.pending_commands.values():
                    command["uncertain"] = True
                return False
            self._saved = data
            self._saved_at = monotonic()
            return True

    @property
    def blocked(self):
        return self.storage_error or any(p.get("uncertain") for p in self.pending_commands.values())

    @property
    def restore_candidate(self):
        return next((k for k in reversed(self.devices_switched_off)
                     if self.suspended.get(k, 0) <= time.time()), None)

    def _reset_timing(self):
        self._continuing_overload = False
        self._zone_start = None
        self.state_manager.reset_for_unavailable()
        self.restore_logic.clear_ready_since()
        self.power_monitor.clear()
        self.startup_counter = 0

    # --- main cycle --------------------------------------------------------

    async def _async_tick(self, _now=None) -> None:
        await self.async_tick()

    async def async_tick(self) -> None:
        if self._stopping or self._tick_lock.locked():
            return
        async with self._tick_lock:
            await self._run_tick()
            if not self.storage_error:
                await self._async_save_storage()
            self._notify_entities()

    async def _run_tick(self) -> None:
        await self._reconcile_command()
        for key in list(self.devices_switched_off):
            d = self._device_by_entity_id(key)
            if d and key not in self.pending_commands and self._is_device_on(d):
                self.devices_switched_off.remove(key)
                self.restore_logic.clear_device_history(key)
                self.event_log.add(LoadManagerEvent(time.time(), "EXTERNAL", d.name,
                                                    d.priority, self._device_power(d), "external"))
        for key, until in list(self.suspended.items()):
            if time.time() >= until:
                del self.suspended[key]
        if self.storage_error:
            await self._async_save_storage()
        self._alert("uncertain", any(p.get("uncertain") for p in self.pending_commands.values()),
                    "Comando incerto. Verifica il carico prima di riprendere.",
                    "Uncertain command. Check the load before resuming.")
        self._alert("hysteresis", self.invalid_hysteresis,
                    "Isteresi superiore al 10%. Verifica le impostazioni.",
                    "Hysteresis exceeds 10%. Check settings.")
        for device in self.devices:
            if self._is_device_on(device) and device.power_sensor:
                value = self._read_power(device.power_sensor)
                if value is not None and value > 0:
                    self.observed_power[device.entity_id] = value
        real_p = self._read_power(self.power_sensor)

        now = monotonic()
        if self._last_sample is not None and now - self._last_sample > 2 * self.loop_interval:
            self._reset_timing()
        self._last_sample = now
        source = self.hass.states.get(self.power_sensor)
        self.power_error = (
            real_p is None or source is None
            or time.time() - source.last_reported.timestamp() > self.config.get("max_power_age", 60)
        )
        self._alert("power", self.power_error,
                    "Potenza assente o non aggiornata. Interventi sospesi.",
                    "Power missing or stale. Actions paused.")
        if self.power_error:
            self._continuing_overload = False
            self._zone_start = None
            # Pause without switching anything
            self.real_power = None
            self.normalized_power = None
            self.average_power = None
            self.power_monitor.clear()
            self.state_manager.reset_for_unavailable()
            self.restore_logic.clear_ready_since()
            self.startup_counter = 0
            self.zone = ZONE_UNAVAILABLE if self.is_active else ZONE_OFF
            return

        norm_p = normalize_power(real_p) or 0.0
        self.real_power = real_p
        self.normalized_power = norm_p
        self.power_monitor.add_to_history(norm_p)
        avg_p = self.power_monitor.average()
        if avg_p is None:  # cannot happen after add_to_history, kept for safety
            avg_p = norm_p
        self.average_power = avg_p

        if not self.is_active or self.blocked:
            self._continuing_overload = False
            self._zone_start = None
            self.state_manager.reset_for_unavailable()
            self.restore_logic.clear_ready_since()
            self.startup_counter = 0
            self.zone = ZONE_OFF if not self.is_active else ZONE_STARTUP
            return
        if self.startup_counter < self.startup_limit:
            self.startup_counter += 1
            self.zone = ZONE_STARTUP
            return

        sm = self.state_manager
        zone = sm.determine_zone(norm_p, avg_p)
        if zone != self.zone or self._zone_start is None:
            self._zone_start = now
        self.zone = zone
        due = sm.update_timer(zone, int(now - self._zone_start))
        if zone in (ZONE_RED, ZONE_YELLOW):
            self.restore_logic.clear_ready_since()
            # Keep a matured threshold while the independent inter-load
            # interval runs out. Only a dispatch starts another threshold.
            if (due or self.awaiting_shed) and await self._switch_off_step():
                self._continuing_overload = True
                self._zone_start = now
                sm.reset_red_timer()
                sm.reset_yellow_timer()
        else:
            self._continuing_overload = False
            await self._restore_step(avg_p)

    @property
    def awaiting_shed(self):
        return self._continuing_overload and any(cmd["target"] == "off" for cmd in self.pending_commands.values())

    # --- switch off --------------------------------------------------------

    @property
    def interload_remaining(self) -> float:
        if self._last_dispatch is None:
            return 0
        return max(0, self.delay_between_switchoff - (monotonic() - self._last_dispatch))

    async def _switch_off_step(self) -> bool:
        if self.blocked:
            return False
        if not can_switch_off(monotonic(), self._last_dispatch, self.delay_between_switchoff):
            _LOGGER.debug("Delay between switchoffs not elapsed, skipping")
            return False

        device = select_next_to_switch_off(self.devices, self.devices_switched_off + list(self.pending_commands), self._is_device_on)
        if device is None:
            _LOGGER.debug("No powered-on device found to shed")
            return False

        return await self._issue_command(device, "off", self._device_power(device))

    # --- restore -----------------------------------------------------------

    async def _restore_step(self, current_power: float) -> None:
        if not self.devices_switched_off:
            return

        entity_id = self.restore_candidate
        if entity_id is None:
            self.restore_logic.clear_ready_since()
            return
        for other in list(self.restore_logic.ready_since):
            if other != entity_id:
                self.restore_logic.ready_since.pop(other)
        device = self._device_by_entity_id(entity_id)
        if device is None:
            self.devices_switched_off.remove(entity_id)
            return

        if self.pending_command or not device.enabled:
            self.restore_logic.clear_ready_since()
            return
        state = self.hass.states.get(entity_id)
        if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            self.restore_logic.clear_ready_since()
            return

        # Already powered on manually: no command or fabricated restore event.
        if self._is_device_on(device):
            self.devices_switched_off.remove(entity_id)
            self.restore_logic.clear_device_history(entity_id)
            return

        if state.state != CLIMATE_OFF:
            self.restore_logic.clear_ready_since()
            return

        now = time.time()
        device_power = self._device_power(device)
        if device_power <= 0:
            self.restore_logic.clear_ready_since()
            return
        # Check both present consumption and its smoothed value.
        current_power = max(current_power, self.normalized_power or 0.0)
        if not self.restore_logic.is_safe_to_restore(device, current_power, device_power, now, monotonic()):
            return
        await self._issue_command(device, "on", device_power)

    async def _issue_command(self, device: Device, target: str, power: float) -> bool:
        """Persist intent before dispatch; unresolved commands block restoration.

        Dispatch without waiting for the service handler to finish.
        Service completion is not state confirmation. Never automatically retry
        an ambiguous command, including after a Home Assistant restart.
        """
        if (self.blocked or self.power_error or device.entity_id in self.pending_commands
                or (target == "on" and self.pending_command) or not self.is_active or self._stopping):
            return False
        expected = target
        if device.entity_type == "climate":
            state = self.hass.states.get(device.entity_id)
            if target == "off" and state is not None:
                self.saved_climate_modes[device.entity_id] = state.state
            expected = CLIMATE_OFF if target == "off" else self.saved_climate_modes.get(device.entity_id, DEFAULT_CLIMATE_MODE)
        self.pending_commands[device.entity_id] = {
            "entity_id": device.entity_id, "target": target,
            "expected_state": expected, "power": power, "requested_at": time.time(),
            "reason": ("power_available" if target == "on" else
                       "red_threshold" if self.zone == ZONE_RED else "yellow_threshold"),
        }
        previous = self.last_switchoff_time
        if target == "off":
            self.last_switchoff_time = time.time()
        saved = await self._async_save_storage()
        if not saved or not self.is_active or self._stopping:
            self.last_switchoff_time = previous
            del self.pending_commands[device.entity_id]
            if saved:
                await self._async_save_storage()
            return False
        if target == "off":
            self._last_dispatch = monotonic()
            await self._turn_off(device)
        else:
            await self._turn_on(device)
        await self._reconcile_command()
        return True

    async def _reconcile_command(self) -> None:
        for command in list(self.pending_commands.values()):
            await self._reconcile_one(command)

    async def _reconcile_one(self, pending):
        key = pending["entity_id"]
        device = self._device_by_entity_id(pending["entity_id"])
        state = self.hass.states.get(pending["entity_id"])
        if device is None or state is None or state.state != pending["expected_state"]:
            if time.time() - pending.get("requested_at", 0) >= 30:
                it = f"{key} · Comando senza conferma. Ripristini sospesi."
                en = f"{key} · Unconfirmed command. Restorations paused."
                self._alert(key, True, it, en)
                if not pending.get("warned"):
                    pending["warned"] = True
                    await self._async_save_storage()
                    await self._notify("loadManager", it if self.hass.config.language == "it" else en)
            return
        now = time.time()
        if pending["target"] == "off":
            if device.entity_id not in self.devices_switched_off:
                self.devices_switched_off.append(device.entity_id)
            if self.last_switchoff_time is None:
                self.last_switchoff_time = now
            self.restore_logic.report_switch_off(device, now)
            event_type = "DISTACCO"
            if self.config.get("cycle_protection", DEFAULT_CYCLE_PROTECTION) and len(self._recent(key, now)) >= 2:
                minutes = self.config.get("suspension_minutes", DEFAULT_SUSPENSION_MINUTES)
                self.suspended[key] = now + minutes * 60
                self.restores.pop(key, None)
                pending["reason"] = "cycle_protection"
        else:
            if device.entity_id in self.devices_switched_off:
                self.devices_switched_off.remove(device.entity_id)
            self.restore_logic.clear_device_history(device.entity_id)
            event_type = "RIACCENSIONE"
            if self.config.get("cycle_protection", DEFAULT_CYCLE_PROTECTION):
                self.restores[key] = (self._recent(key, now) + [now])[-2:]
        self.event_log.add(LoadManagerEvent(timestamp=now, type=event_type,
            device=device.name, priority=device.priority, power=pending["power"],
            reason=pending.get("reason", "unspecified")))
        del self.pending_commands[device.entity_id]
        self._alert(device.entity_id, False)
        await self._async_save_storage()
        it = self.hass.config.language == "it"
        label = ("Distacco" if it else "Shed") if pending["target"] == "off" else ("Ripristino" if it else "Restored")
        if pending.get("reason") == "cycle_protection":
            label += (" · Ripristino sospeso" if it else " · Restoration suspended") + f" {minutes:g} min"
        await self._notify("loadManager", f"{label} · {device.name}")

    def _recent(self, key, now):
        return [t for t in self.restores.get(key, []) if 0 <= now - t < 1800]

    # --- device control ----------------------------------------------------

    def _is_device_on(self, device: Device) -> bool:
        state = self.hass.states.get(device.entity_id)
        if state is None:
            return False
        if device.entity_type == "climate":
            return state.state not in (CLIMATE_OFF, STATE_UNAVAILABLE, STATE_UNKNOWN)
        return state.state == "on"

    def _estimated_power(self, device: Device) -> float:
        mode = None
        if device.entity_type == "climate":
            state = self.hass.states.get(device.entity_id)
            mode = self.saved_climate_modes.get(
                device.entity_id,
                state.state if state is not None else DEFAULT_CLIMATE_MODE,
            )
        return max(0.0, device.estimated_power_for_mode(mode))

    def _device_power(self, device: Device) -> float:
        estimate = self._estimated_power(device)
        observed = parse_power(self.observed_power.get(device.entity_id)) or 0.0
        if device.power_sensor and self._is_device_on(device):
            value = self._read_power(device.power_sensor)
            if value is not None and value > 0:
                observed = value
                self.observed_power[device.entity_id] = value
        return max(estimate, observed)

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
                    blocking=False,
                )
            else:
                await self.hass.services.async_call(
                    device.entity_type, "turn_off", {ATTR_ENTITY_ID: device.entity_id}, blocking=False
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
                    blocking=False,
                )
            else:
                await self.hass.services.async_call(
                    device.entity_type, "turn_on", {ATTR_ENTITY_ID: device.entity_id}, blocking=False
                )
            return True
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Error turning on %s", device.entity_id)
            return False

    # --- notifications -----------------------------------------------------

    async def _notify(self, title: str, message: str) -> None:
        if not self.notification_service:
            return
        try:
            if self.hass.states.get(self.notification_service) is not None:
                await self.hass.services.async_call("notify", "send_message",
                    {ATTR_ENTITY_ID: self.notification_service, "message": f"{title}\n{message}"}, blocking=False)
            else:
                # Compatibility with legacy service identifiers in stored entries.
                domain, _, service = self.notification_service.partition(".")
                if domain != "notify" or not service:
                    raise ValueError("Invalid notification target")
                await self.hass.services.async_call(domain, service,
                    {"title": title, "message": message}, blocking=False)
        except Exception:  # noqa: BLE001 - delivery must not undo confirmed accounting
            _LOGGER.warning("Notification target unreachable", exc_info=True)

    async def async_resolve_pending(self, expected=None) -> str | None:
        """Explicit acknowledgement of the current entity state, without commands."""
        async with self._tick_lock:
            if self.is_active:
                return "disable_first"
            pending = self.pending_command
            if not pending or (expected is not None and pending is not expected):
                return "no_pending"
            device = self._device_by_entity_id(pending["entity_id"])
            state = self.hass.states.get(pending["entity_id"])
            if device is None or state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
                return "state_unavailable"
            if device.entity_type == "climate" and state.state not in (
                "off", "heat", "cool", "dry", "fan_only", "auto", "heat_cool"
            ):
                return "state_unavailable"
            valid_on = self._is_device_on(device)
            if not valid_on and state.state != CLIMATE_OFF:
                return "state_unavailable"
            if state.state == pending["expected_state"]:
                await self._reconcile_command()
            else:
                # Explicitly acknowledge non-delivery or a manual override.
                # Keep an off load in the queue; never label this as a successful command.
                if valid_on and device.entity_id in self.devices_switched_off:
                    self.devices_switched_off.remove(device.entity_id)
                    self.restore_logic.clear_device_history(device.entity_id)
                del self.pending_commands[device.entity_id]
                self._alert(device.entity_id, False)
                await self._async_save_storage()
            self.restore_logic.clear_ready_since()
            self.state_manager.reset_for_unavailable()
            self.startup_counter = 0
            self._notify_entities()
            return "storage_failed" if self.storage_error else None

    # --- helpers -----------------------------------------------------------

    def _read_power(self, entity_id: str) -> float | None:
        state = self.hass.states.get(entity_id)
        if state is None:
            return None
        value = parse_power(state.state)
        multiplier = {"W": 1, "kW": 1000, "MW": 1000000}.get(
            state.attributes.get("unit_of_measurement")
        )
        if value is None or multiplier is None:
            return None
        return parse_power(value * multiplier)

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
        if self.is_active != active:
            self._reset_timing()
        self.is_active = active
        await self._async_save_storage()
        self._notify_entities()

    async def async_set_aggressive(self, aggressive: bool) -> None:
        """Toggle aggressive mode. Derived from normal config; restoration untouched."""
        self.aggressive = aggressive
        self.state_manager.set_aggressive(aggressive)
        await self._async_save_storage()
        self._notify_entities()

    @property
    def mode(self) -> str:
        return self.state_manager.mode

    # --- entity-facing read model ------------------------------------------

    @property
    def managed_loads(self) -> list[dict[str, Any]]:
        """Report physical feedback independently of queue membership. No writes."""
        result = []
        queued = set(self.devices_switched_off)
        for device in sorted(self.devices, key=lambda item: item.priority):
            key = device.entity_id
            raw = self._raw_state(key)
            state = "unavailable"
            if raw is not None and raw not in (STATE_UNKNOWN, STATE_UNAVAILABLE):
                state = "on" if self._is_device_on(device) else "off"
            measured = self._read_power(device.power_sensor) if device.power_sensor else None
            estimate = self._estimated_power(device)
            observed = parse_power(self.observed_power.get(key)) or 0
            if state == "on" and measured is not None and measured > 0:
                observed = measured
            result.append({
                "entity_id": key, "name": device.name, "priority": device.priority,
                "suspended_seconds": max(0, math.ceil(self.suspended.get(key, 0) - time.time())),
                "enabled": device.enabled, "entity_type": device.entity_type,
                "state": state, "shed_by_loadmanager": key in queued,
                "power_sensor": device.power_sensor, "measured_w": measured,
                "estimated_w": estimate or None, "power_w": max(estimate, observed) or None,
            })
        return result

    @property
    def shedding_candidate(self) -> Device | None:
        """Same selection as the next shedding step, without issuing a command."""
        if not self.is_active or self.blocked or self.zone not in (ZONE_YELLOW, ZONE_RED):
            return None
        return select_next_to_switch_off(self.devices, self.devices_switched_off + list(self.pending_commands), self._is_device_on)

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
