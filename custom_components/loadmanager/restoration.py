"""Read-only restoration gates shared by countdown and status sensors."""

import math
import time
from typing import NamedTuple


class RestorationProgress(NamedTuple):
    phase: str
    seconds: int
    entity_id: str | None


def restoration_progress(c) -> RestorationProgress:
    """Read the controller's current restore gates without advancing any timer."""
    if not c.is_active:
        return RestorationProgress("off", 0, None)
    if c.pending_command:
        return RestorationProgress("pending_command", 0, c.pending_command.get("entity_id"))
    if not c.devices_switched_off:
        return RestorationProgress("idle", 0, None)
    entity_id = c.restore_candidate
    if not entity_id:
        for key in reversed(c.devices_switched_off):
            if c.restore_block(key) != "suspended":
                return RestorationProgress("load_unavailable", 0, key)
        key = min(c.devices_switched_off, key=c.suspended.get)
        return RestorationProgress("suspended", max(0, math.ceil(c.suspended[key] - time.time())), key)
    device = c.device_by_entity_id(entity_id)
    if c.zone in ("unavailable", "startup") or c.average_power is None or c.normalized_power is None:
        return RestorationProgress("power_unavailable", 0, entity_id)
    state = c.hass.states.get(entity_id)
    if device is None or not device.enabled or state is None or state.state != "off":
        return RestorationProgress("load_unavailable", 0, entity_id)
    power = c.device_power(device)
    if power <= 0:
        return RestorationProgress("load_unavailable", 0, entity_id)
    logic = c.restore_logic
    if c.zone != "green":
        return RestorationProgress("waiting_power", 0, entity_id)
    now = time.time()
    last_off = logic.rejection_history.get(entity_id)
    if last_off:
        remaining = logic.exponential_pause_base - (now - float(last_off["timestamp"]))
        if remaining > 0:
            return RestorationProgress("backoff", math.ceil(remaining), entity_id)
    if max(c.average_power, c.normalized_power) + power > logic.contracted_power:
        return RestorationProgress("waiting_power", 0, entity_id)
    ready = logic.ready_since.get(entity_id)
    if ready is None:
        return RestorationProgress("checking", 0, entity_id)
    return RestorationProgress("countdown", max(0, math.ceil(logic.delay_restore_seconds - (time.monotonic() - ready))), entity_id)
