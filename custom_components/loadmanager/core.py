"""Pure load-management logic. No Home Assistant imports.

Faithful port of Load Manager AppDaemon v2.2 logic
(https://github.com/issu-lab/load-manager) with a power sensor
fail-safe patch (sensor unavailable -> pause, no switching actions).

Everything here is synchronous, side-effect free and unit-testable without
a Home Assistant runtime. The Home Assistant glue lives in controller.py.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from decimal import Decimal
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
DEFAULT_DELAY_RESTORE_SECONDS = 60
DEFAULT_EXPONENTIAL_PAUSE_BASE = 5  # seconds
DEFAULT_LOOP_INTERVAL_SECONDS = 5
AVERAGE_WINDOW_SECONDS = 20
RESTORE_RESERVE_W = 50
DEFAULT_STARTUP_LIMIT = 4  # ~20 s stabilisation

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
    icon: str | None = None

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
    """Time-weighted power with each reading held until its successor."""

    def __init__(self) -> None:
        self._samples: deque[tuple[float, float]] = deque()

    def _trim(self, now: float) -> None:
        # Keep the reading in force at the left edge, even if it is older.
        cutoff = now - AVERAGE_WINDOW_SECONDS
        while len(self._samples) > 1 and self._samples[1][0] <= cutoff:
            self._samples.popleft()

    def add_to_history(self, watts: float, stamp: float) -> None:
        if self._samples and stamp <= self._samples[-1][0]:
            return
        self._trim(stamp)
        self._samples.append((stamp, watts))

    def average(self, now: float) -> float | None:
        if not self._samples:
            return None
        self._trim(now)
        start = max(now - AVERAGE_WINDOW_SECONDS, self._samples[0][0])
        if now <= start:
            return self._samples[0][1]
        end = now
        energy = 0.0
        for stamp, watts in reversed(self._samples):
            if stamp >= end:
                continue
            left = max(start, stamp)
            energy += watts * (end - left)
            end = left
        return energy / (now - start)

    def clear(self) -> None:
        self._samples.clear()


# --- Zone selection --------------------------------------------------------

class StateManager:
    """Three-zone selection with hysteresis and persistence timers.

    Timers reflect elapsed seconds since the first qualifying sample.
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
        self.yellow_active = False
        self.yellow_timer = 0
        self.red_timer = 0
        self.current_zone = ZONE_GREEN
        self.aggressive = False
        self._apply_thresholds()

    def _apply_thresholds(self) -> None:
        yellow, red = self.base_yellow_factor, self.base_red_factor
        if self.aggressive:
            yellow = min(yellow, AGGRESSIVE_YELLOW_FACTOR)
            red = min(red, AGGRESSIVE_RED_FACTOR)
            floor = max(1, self.loop_interval)
            self.timer_yellow_seconds = min(self.base_timer_yellow_seconds, max(floor, round(self.base_timer_yellow_seconds / AGGRESSIVE_TIMING_DIVISOR)))
            self.timer_red_seconds = min(self.base_timer_red_seconds, max(floor, round(self.base_timer_red_seconds / AGGRESSIVE_TIMING_DIVISOR)))
        else:
            self.timer_yellow_seconds = self.base_timer_yellow_seconds
            self.timer_red_seconds = self.base_timer_red_seconds

        # Multiply the configured decimal values before converting to float.
        # A reading at exactly 3000 × 1.15 W must not exceed the red threshold.
        power = Decimal(str(self.contracted_power))
        self.yellow_threshold = float(power * Decimal(str(yellow)))
        self.red_threshold = float(power * Decimal(str(red)))

    def set_aggressive(self, aggressive: bool) -> None:
        """Toggle aggressive mode; restoration/safety params are untouched."""
        self.aggressive = aggressive
        self._apply_thresholds()

    @property
    def mode(self) -> str:
        return "aggressive" if self.aggressive else "normal"

    def determine_zone(self, normalized_power: float, average_power: float) -> str:
        """Determine zone. Red on instantaneous; yellow/green on moving average."""
        red = normalized_power > self.red_threshold - (
            self.hysteresis if self.current_zone == ZONE_RED else 0)
        self.yellow_active = average_power > self.yellow_threshold - (
            self.hysteresis if self.yellow_active else 0)
        self.current_zone = ZONE_RED if red else ZONE_YELLOW if self.yellow_active else ZONE_GREEN
        return self.current_zone

    def update_timers(self, red_elapsed: int, yellow_elapsed: int) -> None:
        """Track the instantaneous and average thresholds independently."""
        self.red_timer = min(red_elapsed, self.timer_red_seconds)
        self.yellow_timer = min(yellow_elapsed, self.timer_yellow_seconds)

    def reset_yellow_timer(self) -> None:
        self.yellow_timer = 0

    def reset_red_timer(self) -> None:
        self.red_timer = 0

    def reset_for_unavailable(self) -> None:
        """Clear timers and return to green."""
        self.yellow_active = False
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
    """LIFO restoration safety: fixed pause -> power check -> final delay.

    Persisted disconnections use epoch time. Continuous readiness uses a monotonic clock.
    """

    def __init__(
        self,
        contracted_power: float = DEFAULT_CONTRACTED_POWER,
        delay_restore_seconds: int = DEFAULT_DELAY_RESTORE_SECONDS,
        exponential_pause_base: int = DEFAULT_EXPONENTIAL_PAUSE_BASE,
    ) -> None:
        self.contracted_power = contracted_power
        self.delay_restore_seconds = delay_restore_seconds
        self.exponential_pause_base = exponential_pause_base
        # entity_id -> {"timestamp": float}
        self.rejection_history: dict[str, dict[str, Any]] = {}
        # entity_id -> timestamp when all conditions first became satisfied
        self.ready_since: dict[str, float] = {}

    def available_power(self, current_power: float) -> float:
        """Budget for the next load, including the fixed reserve."""
        return self.contracted_power - RESTORE_RESERVE_W - current_power

    def is_safe_to_restore(self, device: Device, current_power: float, device_power: float, now: float, elapsed_clock: float | None = None) -> bool:
        entity_id = device.entity_id

        # 1. Fixed pause since last disconnection
        last_off = self.rejection_history.get(entity_id)
        if last_off is not None:
            if now - float(last_off["timestamp"]) < self.exponential_pause_base:
                return False

        # 2. Power available?
        available_power = self.available_power(current_power)
        if device_power > available_power:
            self.ready_since.pop(entity_id, None)
            return False

        # 3. Final fixed delay
        now = now if elapsed_clock is None else elapsed_clock
        ready = self.ready_since.setdefault(entity_id, now)
        return now - ready >= self.delay_restore_seconds

    def report_switch_off(self, device: Device, now: float) -> None:
        entity_id = device.entity_id
        self.ready_since.pop(entity_id, None)
        self.rejection_history[entity_id] = {"timestamp": now}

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

    def __init__(self, max_events: int = 20) -> None:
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
