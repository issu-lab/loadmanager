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
import json
from collections import deque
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

from .restoration import restoration_progress
from .measurements import RunningPeak, cadence
from .validation import load_icon, load_entity_id, has_estimate, diagnostic_config, invalid_settings, recover, settings_warnings, hysteresis
from .const import DEFAULT_SUSPENSION_MINUTES, STORAGE_KEY, STORAGE_VERSION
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
        self.config_errors = invalid_settings(config)
        # Keep the options UI accessible. Never run automation with placeholder values.
        if self.config_errors:
            config = diagnostic_config(config, self.config_errors)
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
            hysteresis=hysteresis(config),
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
        self.observed_at = {}
        self.observed_power: dict[str, float] = {}
        self.pending_commands: dict[str, dict] = {}
        self.restores: dict[str, list[float]] = {}
        self.suspended: dict[str, float] = {}
        self._save_lock = asyncio.Lock()
        self._saved = None
        self._saved_at = 0.0
        self._last_dispatch = None
        self._last_sample = None
        self._red_start = None
        self._yellow_start = None
        self._continuing_overload = False
        self._overload_unmanaged = False
        self._alerts = set()
        self._ineligible = {}
        self.frozen_power = {}
        self.restore_blocks = {}
        self.storage_locked = False
        self._resetting = False
        self.no_candidate = False
        self._trigger = None
        self.storage_error = False
        self.power_error = False
        self.settings_warnings = list(self.config_errors.values()) + settings_warnings(config)
        self._yellow_interrupted = False
        self.late_percent = None
        self.irregular_reports = False
        self._reports = deque(maxlen=20)
        self._history_stamp = self._sample_stamp = None
        self._started = monotonic()
        self._had_power = False
        self._missing_since = None
        self.report_age = self.report_interval = None
        self.power_status = "startup"
        self.slow_reports = False
        self._samples = {}
        self._tick_lock = asyncio.Lock()
        self._stopping = False
        self._diagnostic = False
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
        self._progress_snapshot = None

    # --- lifecycle ---------------------------------------------------------

    async def async_prepare(self) -> None:
        persistent_notification.async_dismiss(self.hass, f"loadmanager_{self.entry_id}_invalid_load")
        if not self.config_errors:
            await self._async_load_storage()
        # Alerts survive a config-entry reload in Home Assistant.
        for key in ("storage", "uncertain", "power", "slow", "irregular", "settings", "exhausted", "damaged",
                    *("queue_" + d.entity_id for d in self.devices)):
            persistent_notification.async_dismiss(self.hass, f"loadmanager_{self.entry_id}_{key}")
        missing = [d.name for d in self.devices if d.enabled and not d.power_sensor
                   and not has_estimate(d.estimated_power)]
        persistent_notification.async_dismiss(self.hass, f"loadmanager_{self.entry_id}_estimate")
        self._alert("estimate", bool(missing),
                    "Aggiungi una stima o un sensore per il ripristino automatico · " + ", ".join(missing),
                    "Add an estimate or a sensor for automatic restoration · " + ", ".join(missing))
        self._alert("damaged", self.storage_locked,
                    "Dati salvati illeggibili. Gestione sospesa. Verifica lo stato salvato.",
                    "Unreadable stored state. Management paused. Check stored data.")
        message = ", ".join(self.settings_warnings)
        if self.config_errors:
            self._alert("settings", True,
                        "Gestione sospesa. Correggi le impostazioni dell’integrazione · " + message,
                        "Management paused. Correct integration settings · " + message)
        else:
            self._alert("settings", bool(message), "Verifica impostazioni · " + message,
                        "Check settings · " + message)

    async def async_start(self) -> None:
        if self.config_errors:
            self.zone = ZONE_OFF
            self._notify_entities()
            return
        self._diagnostic = True
        try:
            await self.async_tick()
        finally:
            self._diagnostic = False
        self._unsub_time = async_track_time_interval(
            self.hass, self._async_tick, timedelta(seconds=self.loop_interval)
        )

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

    def add_update_listener(self, listener):
        """Return the unsubscribe callback owned by the entity lifecycle."""
        self._update_listeners.append(listener)

        def remove():
            if listener in self._update_listeners:
                self._update_listeners.remove(listener)

        return remove

    def _notify_entities(self) -> None:
        if not self._update_listeners:
            return
        self._progress_snapshot = restoration_progress(self)
        try:
            for listener in tuple(self._update_listeners):
                listener()
        finally:
            self._progress_snapshot = None

    @property
    def restoration_progress(self):
        return self._progress_snapshot or restoration_progress(self)

    # --- persistence -------------------------------------------------------

    def _check_file(self):
        try:
            with open(self._store.path, "rb") as stream:
                envelope = json.load(stream)
        except FileNotFoundError:
            return
        if (not isinstance(envelope, dict) or not isinstance(envelope.get("data"), dict)
                or envelope.get("key") != self._store.key
                or envelope.get("version") != STORAGE_VERSION):
            raise ValueError("Invalid Store envelope")

    async def _async_load_storage(self) -> None:
        try:
            # Store otherwise renames unreadable JSON and returns an empty state.
            if hasattr(self._store, "path"):
                await self.hass.async_add_executor_job(self._check_file)
            raw = await self._store.async_load()
            data = recover({} if raw is None else raw, self.devices)
        except Exception:
            _LOGGER.exception("Cannot recover management state")
            self.storage_locked = self.storage_error = True
            return
        self.frozen_power = data["frozen_power"]
        self.restore_blocks = data["restore_blocks"]
        self._refresh_invalid_alert()
        self.is_active = not self.config_errors and bool(data.get("is_active", False))
        self.aggressive = bool(data.get("aggressive", False))
        self.state_manager.set_aggressive(self.aggressive)
        self.devices_switched_off = list(data.get("devices_switched_off", []))
        self.saved_climate_modes = dict(data.get("saved_climate_modes", {}))
        self.last_switchoff_time = data.get("last_switchoff_time")
        self.event_log.restore_from_list(data.get("events", []))
        self.restore_logic.restore_from_dict(data.get("restore", {}))
        self.restore_logic.clear_ready_since()
        self.observed_at = data["observed_at"]
        self.observed_power = dict(data.get("observed_power", {}))
        self.pending_commands = {cmd["entity_id"]: cmd for cmd in data["pending_commands"]}
        if self.last_switchoff_time is not None:
            self._last_dispatch = monotonic() - max(0, time.time() - self.last_switchoff_time)
        self.restores = data.get("restores", {})
        self.suspended = data.get("suspended", {})
        self._saved = deepcopy(raw or {})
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

    @property
    def repair_targets(self):
        if self.config_errors:
            return ()
        if self.storage_locked:
            return ("all",)
        return tuple(k for k in self.restore_blocks if k not in self.pending_commands)

    async def async_repair(self, key):
        """Apply a confirmed repair without dispatching or inferring any command."""
        async with self._tick_lock:
            if self._stopping or key not in self.repair_targets or self._resetting:
                return "configuration_changed"
            self._resetting = True
            try:
                await self.async_set_active(False)
                if not await self._async_save_storage(force=True, repair=key):
                    return "repair_failed"
                self.storage_locked = False
                self._alert("damaged", False)
                if key != "all":
                    self.restore_blocks.pop(key, None)
                    if key in self.devices_switched_off:
                        self._forget_shed(key)
                    self._refresh_invalid_alert()
                self._reset_timing()
                self._check_queue(monotonic())
                self.zone = ZONE_OFF
                self._notify_entities()
                return None
            finally:
                self._resetting = False

    async def _async_save_storage(self, *, force=False, repair=None) -> bool:
        if self.config_errors or (self.storage_locked and repair != "all"):
            return False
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
                "observed_at": self.observed_at,
                "frozen_power": self.frozen_power,
                "restore_blocks": self.restore_blocks,
                "pending_command": self.pending_command,
                "pending_commands": list(self.pending_commands.values()),
                "restores": self.restores,
                "suspended": self.suspended,
            })
            if repair and repair != "all":
                data["restore_blocks"].pop(repair, None)
                data["frozen_power"].pop(repair, None)
                data["restore"]["rejection_history"].pop(repair, None)
                if repair in data["devices_switched_off"]:
                    data["devices_switched_off"].remove(repair)
            if self._saved is not None and not self.storage_error and not repair:
                if data == self._saved:
                    return True
                if not force and monotonic() - self._saved_at < 300 and all(
                    k in ("observed_power", "observed_at") or self._saved.get(k) == v for k, v in data.items()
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
                     if not self.restore_block(k)), None)

    def restore_block(self, key):
        device = self.device_by_entity_id(key)
        if key in self.restore_blocks:
            return "invalid_data"
        if self.suspended.get(key, 0) > time.time():
            return "suspended"
        if not device or not device.enabled:
            return "disabled"
        if self._raw_state(key) in (None, STATE_UNKNOWN, STATE_UNAVAILABLE):
            return "unavailable"
        if self._raw_state(key) != CLIMATE_OFF and not self._is_device_on(device):
            return "unavailable"
        if not self.device_power(device):
            return "missing_power"
        return None

    def _check_queue(self, now):
        for key in set(self._ineligible).union(self.devices_switched_off):
            reason = self.restore_block(key) if key in self.devices_switched_off else None
            if self.is_active and reason and reason != "suspended":
                since = self._ineligible.setdefault(key, now)
                self._alert("queue_" + key, now - since >= 300,
                            f"{key} · Ripristino bloccato. Verifica stato, dati e potenza.",
                            f"{key} · Restoration blocked. Check state, data and power.")
            else:
                self._ineligible.pop(key, None)
                self._alert("queue_" + key, False)

    def _refresh_invalid_alert(self):
        self._alert("invalid_load", False)
        self._alert("invalid_load", bool(self.restore_blocks),
                    "Dati di ripristino non validi · " + ", ".join(self.restore_blocks),
                    "Invalid restoration data · " + ", ".join(self.restore_blocks))

    def _forget_shed(self, key):
        self.devices_switched_off.remove(key)
        if self.restore_blocks.get(key) == "cycle":
            del self.restore_blocks[key]
            self._refresh_invalid_alert()
        self.frozen_power.pop(key, None)
        self.restore_logic.clear_device_history(key)

    def _reset_timing(self):
        self._yellow_interrupted = False
        self._continuing_overload = False
        self._red_start = None
        self._yellow_start = None
        self.state_manager.reset_for_unavailable()
        self.restore_logic.clear_ready_since()
        self.power_monitor.clear()
        self._history_stamp = None
        self.startup_counter = 0

    # --- main cycle --------------------------------------------------------

    async def _async_tick(self, _now=None) -> None:
        await self.async_tick()

    async def async_tick(self) -> None:
        if self.config_errors or self._stopping or self._tick_lock.locked():
            return
        async with self._tick_lock:
            self.no_candidate = False
            self._overload_unmanaged = False
            await self._run_tick()
            self._alert("exhausted", self._overload_unmanaged,
                        "Sovraccarico senza carichi distaccabili. Riduci il consumo.",
                        "Overload with no loads to shed. Reduce consumption.")
            if not self.storage_error:
                await self._async_save_storage()
            self._notify_entities()

    def record_report(self, state, reported=None):
        """Count each meter report once, including events between control ticks."""
        if state is None:
            return
        stamp = (reported or state.last_reported).timestamp()
        if self._reports and stamp < self._reports[-1]:
            return
        if not self._reports or stamp > self._reports[-1]:
            self._reports.append(stamp)
        if stamp == self._history_stamp:
            return
        limit = self.config.get("max_power_age", 60)
        if self._history_stamp is not None and stamp - self._history_stamp > limit:
            self.power_monitor.clear()
        self._history_stamp = stamp
        watts = self._watts(state)
        if watts is None or time.time() - stamp > limit:
            self.power_monitor.clear()
        else:
            self.power_monitor.add_to_history(normalize_power(watts) or 0.0, stamp)

    def _diagnose_power(self, source, value, now):
        self._sample_stamp = source.last_reported.timestamp() if source else None
        self.record_report(source)
        limit = self.config.get("max_power_age", 60)
        self.report_age = max(0, time.time() - source.last_reported.timestamp()) if source else None
        reports = self._reports
        self.report_interval, self.late_percent, self.irregular_reports = cadence(reports, self.loop_interval)
        stale = self.report_age is not None and self.report_age > limit
        self.power_error = value is None or stale
        if not self.power_error:
            self._had_power = True
            self._missing_since = None
            self.power_status = "ok"
        elif not self.is_active:
            self._missing_since = None
            self.power_status = "off"
        else:
            if self._missing_since is None:
                self._missing_since = now
            self.power_status = ("startup" if not self._had_power and now - self._started < 120
                                 else "stale" if stale and value is not None else "missing")
        warn = self.power_status in ("stale", "missing") and (
            not self._had_power or self.power_status == "stale" or now - self._missing_since >= 30)
        self._alert("power", warn, "Potenza assente o non aggiornata. Interventi sospesi.",
                    "Power missing or stale. Actions paused.")
        self.slow_reports = bool(self.report_interval and self.report_interval >
                                 min(limit, self.state_manager.timer_red_seconds))
        self._alert("irregular", self.is_active and not self.power_error and self.irregular_reports,
                    "Aggiornamenti irregolari del sensore di potenza.",
                    "Irregular power sensor reports.")

    async def _run_tick(self) -> None:
        was_pending = any(p["target"] == "off" for p in self.pending_commands.values())
        await self._reconcile_command()
        for key in list(self.devices_switched_off):
            d = self.device_by_entity_id(key)
            if d and key not in self.pending_commands and self._is_device_on(d):
                self._forget_shed(key)
                self.event_log.add(LoadManagerEvent(time.time(), "EXTERNAL", d.name,
                                                    d.priority, self.device_power(d), "external"))
        for key, until in list(self.suspended.items()):
            if time.time() >= until:
                del self.suspended[key]
        if self.storage_error and not self.storage_locked:
            await self._async_save_storage()
        self._alert("uncertain", any(p.get("uncertain") for p in self.pending_commands.values()),
                    "Comando incerto. Verifica il carico prima di riprendere.",
                    "Uncertain command. Check the load before resuming.")
        self._sample_loads()
        real_p = self._read_power(self.power_sensor)

        now = monotonic()
        self._check_queue(now)
        if self._last_sample is not None and now - self._last_sample > 2 * self.loop_interval:
            self._reset_timing()
        self._last_sample = now
        source = self.hass.states.get(self.power_sensor)
        self._diagnose_power(source, real_p, now)
        if self.power_error:
            self._reset_timing()
            self.real_power = None
            self.normalized_power = None
            self.average_power = None
            self.zone = ZONE_UNAVAILABLE if self.is_active else ZONE_OFF
            return

        norm_p = normalize_power(real_p) or 0.0
        self.real_power = real_p
        self.normalized_power = norm_p
        avg_p = self.power_monitor.average(time.time())
        if avg_p is None:  # cannot happen after add_to_history, kept for safety
            avg_p = norm_p
        self.average_power = avg_p

        if not self.is_active or self.blocked:
            self._continuing_overload = False
            self._red_start = None
            self._yellow_start = None
            self.state_manager.reset_for_unavailable()
            self.restore_logic.clear_ready_since()
            self.startup_counter = 0
            self.zone = ZONE_OFF if not self.is_active else ZONE_STARTUP
            return
        if self._diagnostic or self.startup_counter < self.startup_limit:
            self.startup_counter += 1
            self.zone = ZONE_STARTUP
            return

        sm = self.state_manager
        zone = sm.determine_zone(norm_p, avg_p)
        self.zone = zone
        if zone != ZONE_RED:
            self._red_start = None
        elif self._red_start is None:
            self._red_start = now
        # A late confirmation must not revive an interrupted overload inside hysteresis.
        if was_pending and norm_p <= sm.yellow_threshold:
            self._yellow_interrupted = True
            self._continuing_overload = False
        elif zone not in (ZONE_YELLOW, ZONE_RED) or (
                norm_p > sm.yellow_threshold and avg_p > sm.yellow_threshold):
            self._yellow_interrupted = False
        if not sm.yellow_active or self._yellow_interrupted:
            self._yellow_start = None
        elif self._yellow_start is None:
            self._yellow_start = now
        sm.update_timers(
            0 if self._red_start is None else int(now - self._red_start),
            0 if self._yellow_start is None else int(now - self._yellow_start),
        )
        if zone in (ZONE_RED, ZONE_YELLOW):
            self.restore_logic.clear_ready_since()
            remaining, self._trigger = self.next_threshold
            if self.shedding_paused:
                return
            self.no_candidate = self.shedding_candidate is None
            self._overload_unmanaged = self.no_candidate and remaining <= 0
            if (remaining <= 0 or self.awaiting_shed) and await self._switch_off_step():
                self._continuing_overload = True
                self._red_start = now if zone == ZONE_RED else None
                self._yellow_start = now if sm.yellow_active and not self._yellow_interrupted else None
                sm.reset_red_timer()
                sm.reset_yellow_timer()
                self.no_candidate = self.shedding_candidate is None
        else:
            self._continuing_overload = False
            await self._restore_step(avg_p)

    @property
    def next_threshold(self):
        sm = self.state_manager
        yellow = (sm.timer_yellow_seconds - sm.yellow_timer, "yellow_threshold")
        red = (sm.timer_red_seconds - sm.red_timer, "red_threshold")
        if self.zone != ZONE_RED:
            return yellow
        return min(red, yellow) if sm.yellow_active and not self._yellow_interrupted else red

    @property
    def shedding_paused(self):
        # Keep elapsed average time, but never shed on a trailing average alone.
        return self.pending_low or (self.zone == ZONE_YELLOW and (
            self._yellow_interrupted or (self.normalized_power or 0) <= self.state_manager.yellow_threshold
        ))

    @property
    def pending_low(self):
        return (any(cmd["target"] == "off" for cmd in self.pending_commands.values())
                and (self.normalized_power or 0) <= self.state_manager.yellow_threshold)

    @property
    def awaiting_shed(self):
        return self._continuing_overload and any(cmd["target"] == "off" for cmd in self.pending_commands.values())

    # --- switch off --------------------------------------------------------

    @property
    def interload_remaining(self) -> float:
        if self._last_dispatch is None:
            return 0
        return max(0, self.delay_between_switchoff - (monotonic() - self._last_dispatch))

    @property
    def waiting_for_report(self):
        return self.last_switchoff_time is not None and (
            self._sample_stamp is None or self._sample_stamp <= self.last_switchoff_time
        )

    async def _switch_off_step(self) -> bool:
        if self.blocked or self.shedding_paused or self.waiting_for_report:
            return False
        if not can_switch_off(monotonic(), self._last_dispatch, self.delay_between_switchoff):
            _LOGGER.debug("Delay between switchoffs not elapsed, skipping")
            return False

        device = select_next_to_switch_off(self.devices, self.devices_switched_off + list(self.pending_commands), self._is_device_on)
        if device is None:
            _LOGGER.debug("No powered-on device found to shed")
            return False

        return await self._issue_command(device, "off", self.device_power(device))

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
        device = self.device_by_entity_id(entity_id)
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
            self._forget_shed(entity_id)
            return

        if state.state != CLIMATE_OFF:
            self.restore_logic.clear_ready_since()
            return

        now = time.time()
        device_power = self.device_power(device)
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
                       self._trigger or ("red_threshold" if self.zone == ZONE_RED else "yellow_threshold")),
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
            # A report received while persisting intent predates dispatch.
            self.last_switchoff_time = max(time.time(), self._sample_stamp or 0)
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
        device = self.device_by_entity_id(pending["entity_id"])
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
            self.frozen_power[key] = pending["power"]
            if self.suspended.get(key, 0) <= now and len(self._recent(key, now)) >= 2:
                minutes = max(1, self.config.get("suspension_minutes", DEFAULT_SUSPENSION_MINUTES))
                self.suspended[key] = now + minutes * 60
                self.restores.pop(key, None)
                pending["reason"] = "cycle_protection"
        else:
            if device.entity_id in self.devices_switched_off:
                self.devices_switched_off.remove(device.entity_id)
            self.frozen_power.pop(key, None)
            self.restore_logic.clear_device_history(device.entity_id)
            event_type = "RIACCENSIONE"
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

    def _sample_loads(self):
        """Keep confirmed peaks for 30 minutes of observed running time in RAM."""
        now = monotonic()
        for device in self.devices:
            if not device.power_sensor:
                continue
            key = device.entity_id
            samples = self._samples.setdefault(key, RunningPeak())
            if key in self.observed_at and not self._last_positive(key):
                self.observed_at.pop(key, None)
                self.observed_power.pop(key, None)
            on = self._is_device_on(device)
            source = self.hass.states.get(device.power_sensor)
            value = self._read_power(device.power_sensor) if on else None
            stamp = source.last_reported.timestamp() if hasattr(source, "last_reported") else time.time()
            samples.update(now, on, stamp, value, self.loop_interval)
            if value is not None and value > 0:
                self.observed_power[key] = value
                self.observed_at[key] = stamp

    def _last_positive(self, key):
        stamp = self.observed_at.get(key)
        if stamp is None or not 0 <= time.time() - stamp <= 86400:
            return 0
        return self.observed_power.get(key, 0)

    def device_power(self, device: Device) -> float:
        key = device.entity_id
        estimate = self._estimated_power(device)
        if self.frozen_power.get(key, 0) > 0:
            return max(estimate, self.frozen_power[key])
        observed = self._last_positive(key)
        if device.power_sensor and self._is_device_on(device):
            value = self._read_power(device.power_sensor)
            if value is not None and value > 0:
                observed = value
        peak = self._samples[key].peak if key in self._samples else 0
        return max(estimate, observed, peak)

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
            device = self.device_by_entity_id(pending["entity_id"])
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
                    self._forget_shed(device.entity_id)
                del self.pending_commands[device.entity_id]
                self._alert(device.entity_id, False)
                await self._async_save_storage()
            self.restore_logic.clear_ready_since()
            self.state_manager.reset_for_unavailable()
            self.startup_counter = 0
            self._notify_entities()
            return "storage_failed" if self.storage_error else None

    # --- helpers -----------------------------------------------------------

    @staticmethod
    def _load_stale(state):
        return hasattr(state, "last_reported") and time.time() - state.last_reported.timestamp() > 300

    def _read_power(self, entity_id: str) -> float | None:
        state = self.hass.states.get(entity_id)
        if state is None:
            return None
        if entity_id != self.power_sensor and self._load_stale(state):
            return None
        return self._watts(state)

    @staticmethod
    def _watts(state):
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

    def device_by_entity_id(self, entity_id: str) -> Device | None:
        for device in self.devices:
            if device.entity_id == entity_id:
                return device
        return None

    # --- user actions ------------------------------------------------------

    async def async_set_active(self, active: bool) -> None:
        if self.storage_locked or (active and (self._resetting or self.config_errors)):
            return
        if self.is_active != active:
            self._reset_timing()
        self.is_active = active
        if not active:
            self.no_candidate = False
            for alert in ("power", "slow", "irregular", "exhausted"):
                self._alert(alert, False)
            self._missing_since = None
        await self._async_save_storage()
        self._notify_entities()

    async def async_set_aggressive(self, aggressive: bool) -> None:
        """Toggle aggressive mode. Derived from normal config; restoration untouched."""
        if self.storage_locked or self._resetting or self.config_errors:
            return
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
            observed = self._last_positive(key)
            if state == "on" and measured is not None and measured > 0:
                observed = measured
            result.append({
                "entity_id": key, "name": device.name, "priority": device.priority,
                "icon": device.icon,
                "suspended_seconds": max(0, math.ceil(self.suspended.get(key, 0) - time.time())),
                "enabled": device.enabled, "entity_type": device.entity_type,
                "restore_block": self.restore_block(key) if key in queued else None,
                "state": state, "shed_by_loadmanager": key in queued,
                "power_sensor": device.power_sensor, "measured_w": measured,
                "needs_estimate": device.enabled and not device.power_sensor
                                  and not has_estimate(device.estimated_power),
                "measurement_stale": bool(device.power_sensor and
                                          self._load_stale(self.hass.states.get(device.power_sensor))),
                "estimated_w": estimate or None, "power_w": self.device_power(device) or None,
                "last_positive_w": observed or None,
                "recent_peak_w": self._samples[key].peak if key in self._samples else None,
            })
        return result

    @property
    def shedding_candidate(self) -> Device | None:
        """Same selection as the next shedding step, without issuing a command."""
        if not self.is_active or self.blocked or self.shedding_paused or self.zone not in (ZONE_YELLOW, ZONE_RED):
            return None
        return select_next_to_switch_off(self.devices, self.devices_switched_off + list(self.pending_commands), self._is_device_on)

    @property
    def shed_devices(self) -> list[Device]:
        return [d for d in (self.device_by_entity_id(e) for e in self.devices_switched_off) if d is not None]


def _device_from_config(data: dict[str, Any]) -> Device:
    entity_id = load_entity_id(data)
    entity_type = data.get("entity_type") or (entity_id.split(".", 1)[0] if entity_id else "switch")
    estimated = data.get("estimated_power", 0)
    return Device(
        name=str(data.get("name", entity_id or "unknown")),
        entity_id=str(entity_id),
        entity_type=str(entity_type),
        priority=int(data.get("priority", 0)),
        power_sensor=data.get("power_sensor"),
        icon=load_icon(data.get("icon")),
        estimated_power=estimated if isinstance(estimated, dict) else float(estimated or 0),
        enabled=bool(data.get("enabled", True)),
    )
