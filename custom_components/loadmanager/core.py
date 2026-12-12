"""Pure load-management logic. No Home Assistant imports.

Faithful port of Load Manager AppDaemon v2.2 logic
(https://github.com/issu-lab/load-manager) plus the local Serramanna
fail-safe patch (sensor unavailable -> pause, no switching actions).

Everything here is synchronous, side-effect free and unit-testable without
a Home Assistant runtime. The Home Assistant glue lives in controller.py.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from math import isfinite
from typing import Any, Callable, Iterable

# --- Zones -----------------------------------------------------------------

ZONE_GREEN = "green"
ZONE_YELLOW = "yellow"
ZONE_RED = "red"
ZONE_UNAVAILABLE = "unavailable"
ZONE_STARTUP = "startup"
ZONE_OFF = "off"

# --- Defaults (identical to AppDaemon v2.2; hardcoded there, configurable here)

DEFAULT_CONTRACTED_POWER = 3000.0
DEFAULT_YELLOW_FACTOR = 1.10  # contracted * 1.10
DEFAULT_RED_FACTOR = 1.33  # contracted * 1.33
DEFAULT_HYSTERESIS = 50.0  # watts
# --- Aggressive mode (Variante T+S): shed earlier; restoration untouched ------
AGGRESSIVE_YELLOW_FACTOR = 1.05  # vs normal DEFAULT_YELLOW_FACTOR
AGGRESSIVE_RED_FACTOR = 1.15  # vs normal DEFAULT_RED_FACTOR
AGGRESSIVE_TIMING_DIVISOR = 3  # intervention timing / 3, clamped to a safety floor
DEFAULT_TIMER_RED_SECONDS = 10
DEFAULT_TIMER_YELLOW_SECONDS = 100
DEFAULT_DELAY_BETWEEN_SWITCHOFF = 5  # seconds
DEFAULT_DELAY_RESTORE_MINUTES = 1
DEFAULT_EXPONENTIAL_PAUSE_BASE = 5  # seconds
DEFAULT_LOOP_INTERVAL_SECONDS = 5
DEFAULT_HISTORY_SIZE = 4  # ~20 s at 5 s loop
DEFAULT_STARTUP_LIMIT = 4  # ~20 s stabilisation
MAX_EXPONENTIAL_PAUSE_SECONDS = 900

# --- Device model ----------------------------------------------------------

ENTITY_TYPE_SWITCH = "switch"
ENTITY_TYPE_CLIMATE = "climate"
ENTITY_TYPE_INPUT_BOOLEAN = "input_boolean"
SUPPORTED_ENTITY_TYPES = (
    ENTITY_TYPE_SWITCH,
    ENTITY_TYPE_CLIMATE,
    ENTITY_TYPE_INPUT_BOOLEAN,
)

CLIMATE_OFF = "off"
CLIMATE_UNAVAILABLE = "unavailable"
CLIMATE_UNKNOWN = "unknown"
DEFAULT_CLIMATE_MODE = "heat"

UNAVAILABLE_STATES = (None, "", "unknown", "unavailable", "none", "nan")


@dataclass(slots=True)
class Device:
    """A managed load."""

    name: str
    entity_id: str
    entity_type: str  # one of SUPPORTED_ENTITY_TYPES
    priority: int = 0
    power_sensor: str | None = None
    estimated_power: float | dict[str, float] = 0.0
    enabled: bool = True

    def estimated_power_for_mode(self, mode: str | None) -> float:
        """Estimated wattage; climate supports a per-mode mapping with heat fallback."""
        est = self.estimated_power
        if isinstance(est, dict):
            if mode is not None and mode in est:
                return _as_float(est[mode], 0.0)
            return _as_float(est.get(DEFAULT_CLIMATE_MODE, 0.0), 0.0)
        return _as_float(est, 0.0)


# --- Power reading ---------------------------------------------------------

def parse_power(raw: Any) -> float | None:
    """Parse a Home Assistant state into a finite float, else None."""
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        value = float(raw)
        return value if isfinite(value) else None
    if not isinstance(raw, str):
        return None
    if raw.strip().lower() in UNAVAILABLE_STATES:
        return None
    try:
        value = float(raw.strip())
    except (TypeError, ValueError):
        return None
    return value if isfinite(value) else None


def normalize_power(reading: float | None) -> float | None:
    """max(0, reading); None passthrough. Photovoltaic export -> 0 for decisions."""
    if reading is None:
        return None
    return max(0.0, reading)


class PowerMonitor:
    """Moving average over valid, non-negative samples."""

    def __init__(self, history_size: int = DEFAULT_HISTORY_SIZE) -> None:
        self.history_size = history_size
        self.power_history: list[float] = []

    def add_to_history(self, normalized_value: float) -> None:
        self.power_history.append(normalized_value)
        if len(self.power_history) > self.history_size:
            self.power_history.pop(0)

    def average(self) -> float | None:
        if not self.power_history:
            return None
        return sum(self.power_history) / len(self.power_history)

    def clear(self) -> None:
        self.power_history.clear()


# --- Zone selection --------------------------------------------------------

class StateManager:
    """Three-zone selection with hysteresis and persistence timers.

    Faithful port of AppDaemon v2.2 StateManager. Timers count seconds,
    incremented by `loop_interval` per cycle, clamped at the configured max,
    reset to zero. Zone hysteresis uses `current_zone`.
    """

    def __init__(
        self,
        contracted_power: float = DEFAULT_CONTRACTED_POWER,
        timer_yellow_seconds: int = DEFAULT_TIMER_YELLOW_SECONDS,
        timer_red_seconds: int = DEFAULT_TIMER_RED_SECONDS,
        loop_interval: int = DEFAULT_LOOP_INTERVAL_SECONDS,
        yellow_factor: float = DEFAULT_YELLOW_FACTOR,
        red_factor: float = DEFAULT_RED_FACTOR,
        hysteresis: float = DEFAULT_HYSTERESIS,
    ) -> None:
        self.contracted_power = contracted_power
        self.hysteresis = hysteresis
        self.loop_interval = loop_interval
        # configured (normal) values, kept as base for aggressive derivation
        self.base_yellow_factor = yellow_factor
        self.base_red_factor = red_factor
        self.base_timer_yellow_seconds = timer_yellow_seconds
        self.base_timer_red_seconds = timer_red_seconds
        self.yellow_timer = 0
        self.red_timer = 0
        self.current_zone = ZONE_GREEN
        self.aggressive = False
        self._apply_thresholds()

    def _apply_thresholds(self) -> None:
        if self.aggressive:
            self.yellow_threshold = self.contracted_power * min(self.base_yellow_factor, AGGRESSIVE_YELLOW_FACTOR)
            self.red_threshold = self.contracted_power * min(self.base_red_factor, AGGRESSIVE_RED_FACTOR)
            floor = max(1, self.loop_interval)
            self.timer_yellow_seconds = min(self.base_timer_yellow_seconds, max(floor, round(self.base_timer_yellow_seconds / AGGRESSIVE_TIMING_DIVISOR)))
            self.timer_red_seconds = min(self.base_timer_red_seconds, max(floor, round(self.base_timer_red_seconds / AGGRESSIVE_TIMING_DIVISOR)))
        else:
            self.yellow_threshold = self.contracted_power * self.base_yellow_factor
            self.red_threshold = self.contracted_power * self.base_red_factor
            self.timer_yellow_seconds = self.base_timer_yellow_seconds
            self.timer_red_seconds = self.base_timer_red_seconds

    def set_aggressive(self, aggressive: bool) -> None:
        """Toggle aggressive mode; restoration/safety params are untouched."""
        self.aggressive = aggressive
        self._apply_thresholds()

    @property
    def mode(self) -> str:
        return "aggressive" if self.aggressive else "normal"

    def determine_zone(self, normalized_power: float, average_power: float) -> str:
        """Determine zone. Red on instantaneous; yellow/green on moving average."""
        # Red on instantaneous normalized power
        if normalized_power > self.red_threshold:
            self.current_zone = ZONE_RED
            return ZONE_RED
        # Re-entry from red with hysteresis
        if self.current_zone == ZONE_RED and normalized_power > (self.red_threshold - self.hysteresis):
            return ZONE_RED
        # Yellow on average
        if average_power > self.yellow_threshold:
            self.current_zone = ZONE_YELLOW
            return ZONE_YELLOW
        # Re-entry from yellow with hysteresis
        if self.current_zone == ZONE_YELLOW and average_power > (self.yellow_threshold - self.hysteresis):
            return ZONE_YELLOW
        # Green
        self.current_zone = ZONE_GREEN
        return ZONE_GREEN

    def increment_yellow_timer(self) -> None:
        self.yellow_timer = min(self.yellow_timer + self.loop_interval, self.timer_yellow_seconds)

    def reset_yellow_timer(self) -> None:
        self.yellow_timer = 0

    def increment_red_timer(self) -> None:
        self.red_timer = min(self.red_timer + self.loop_interval, self.timer_red_seconds)

    def reset_red_timer(self) -> None:
        self.red_timer = 0

    def reset_for_unavailable(self) -> None:
        """Serramanna fail-safe: clear timers and return to green."""
        self.reset_red_timer()
        self.reset_yellow_timer()
        self.current_zone = ZONE_GREEN


# --- Switch off ------------------------------------------------------------

def select_next_to_switch_off(
    devices: Iterable[Device],
    already_switched_off_ids: Iterable[str],
    is_device_on: Callable[[Device], bool],
) -> Device | None:
    """Next powered-on device, ascending disconnection order (1 sheds first)."""
    off_ids = set(already_switched_off_ids)
    ordered = sorted((d for d in devices if d.enabled), key=lambda d: d.priority)
    for device in ordered:
        if device.entity_id in off_ids:
            continue
        if is_device_on(device):
            return device
    return None


def can_switch_off(now: float, last_switchoff_time: float | None, delay_between_switchoff: float) -> bool:
    """Minimum delay between two disconnections."""
    if last_switchoff_time is None:
        return True
    return (now - last_switchoff_time) >= delay_between_switchoff


# --- Restore ---------------------------------------------------------------

class RestoreLogic:
    """LIFO restoration safety: exponential pause -> power check -> final delay.

    Faithful port of AppDaemon v2.2 RestoreLogic. `now` is a monotonic
    seconds timestamp supplied by the caller (UTC epoch in the adapter).
    """

    def __init__(
        self,
        contracted_power: float = DEFAULT_CONTRACTED_POWER,
        delay_restore_minutes: int = DEFAULT_DELAY_RESTORE_MINUTES,
        exponential_pause_base: int = DEFAULT_EXPONENTIAL_PAUSE_BASE,
    ) -> None:
        self.contracted_power = contracted_power
        self.delay_restore_minutes = delay_restore_minutes
        self.exponential_pause_base = exponential_pause_base
        # entity_id -> {"count": int, "timestamp": float}
        self.rejection_history: dict[str, dict[str, Any]] = {}
        # entity_id -> timestamp when all conditions first became satisfied
        self.ready_since: dict[str, float] = {}

    def calculate_exponential_pause(self, switch_off_count: int) -> float:
        pause = self.exponential_pause_base * (2 ** (switch_off_count - 1))
        return float(min(pause, MAX_EXPONENTIAL_PAUSE_SECONDS))

    def is_safe_to_restore(self, device: Device, current_power: float, device_power: float, now: float) -> bool:
        entity_id = device.entity_id

        # 1. Exponential pause since last disconnection
        last_off = self.rejection_history.get(entity_id)
        if last_off is not None:
            exp_pause = self.calculate_exponential_pause(int(last_off["count"]))
            if (now - float(last_off["timestamp"])) < exp_pause:
                return False

        # 2. Power available?
        available_power = self.contracted_power - current_power
        if device_power > available_power:
            self.ready_since.pop(entity_id, None)
            return False

        # 3. Final fixed delay
        delay_seconds = self.delay_restore_minutes * 60
        if entity_id not in self.ready_since:
            self.ready_since[entity_id] = now
            return False
        if (now - self.ready_since[entity_id]) < delay_seconds:
            return False

        return True

    def report_switch_off(self, device: Device, now: float) -> None:
        entity_id = device.entity_id
        self.ready_since.pop(entity_id, None)
        entry = self.rejection_history.setdefault(entity_id, {"count": 0, "timestamp": now})
        entry["count"] = int(entry["count"]) + 1
        entry["timestamp"] = now

    def clear_device_history(self, entity_id: str) -> None:
        self.rejection_history.pop(entity_id, None)
        self.ready_since.pop(entity_id, None)

    def clear_ready_since(self) -> None:
        self.ready_since.clear()

    # --- persistence (Store) ------------------------------------------------

    def as_dict(self) -> dict[str, Any]:
        return {
            "rejection_history": self.rejection_history,
            "ready_since": self.ready_since,
        }

    def restore_from_dict(self, data: dict[str, Any]) -> None:
        self.rejection_history = dict(data.get("rejection_history", {}))
        self.ready_since = {k: float(v) for k, v in data.get("ready_since", {}).items()}


# --- Events ----------------------------------------------------------------

@dataclass(slots=True)
class Event:
    timestamp: float
    type: str  # "DISTACCO" | "RIACCENSIONE"
    device: str
    priority: int
    power: float
    reason: str = "unspecified"


class EventLog:
    """Most recent N events, in-memory + serialisable for Store."""

    def __init__(self, max_events: int = 5) -> None:
        self.max_events = max_events
        self.events: list[Event] = []

    def add(self, event: Event) -> None:
        self.events.insert(0, event)
        del self.events[self.max_events:]

    def formatted(self) -> str:
        if not self.events:
            return "Nessun evento registrato"
        lines = []
        for event in self.events:
            ts = _format_time(event.timestamp)
            lines.append(f"{ts} | {event.type} | {event.device} (Prio {event.priority})")
        return "\n".join(lines)

    def as_list(self) -> list[dict[str, Any]]:
        return [
            {
                "timestamp": e.timestamp,
                "type": e.type,
                "device": e.device,
                "priority": e.priority,
                "power": e.power,
                "reason": e.reason,
            }
            for e in self.events
        ]

    def restore_from_list(self, data: list[dict[str, Any]]) -> None:
        self.events = [
            Event(
                timestamp=float(item.get("timestamp", 0.0)),
                type=str(item.get("type", "")),
                device=str(item.get("device", "")),
                priority=int(item.get("priority", 0)),
                power=float(item.get("power", 0.0)),
                reason=str(item.get("reason", "unspecified")),
            )
            for item in data[: self.max_events]
        ]


# --- helpers ---------------------------------------------------------------

def _as_float(value: Any, default: float) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return default
    return result if isfinite(result) else default


def _format_time(epoch_seconds: float) -> str:
    # Local-time HH:MM:SS like the AppDaemon version; adapter passes epoch UTC.
    import time

    return time.strftime("%H:%M:%S", time.localtime(epoch_seconds))
