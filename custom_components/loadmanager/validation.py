"""Configuration bounds and recovery of persisted controller data."""

from math import isfinite

LIMITS = {
    "timer_yellow_seconds": (1, 600),
    "timer_red_seconds": (1, 60),
    "delay_between_switchoff": (1, 60),
    "delay_restore_seconds": (0, 3600),
    "exponential_pause_base": (0, 300),
    "loop_interval_seconds": (1, 30),
    "max_power_age": (15, 3600),
    "suspension_minutes": (1, 1440),
}


def number(value):
    return type(value) in (float, int) and 0 <= value <= 1e15 and isfinite(value)


def hysteresis(config):
    limit = float(config.get("contracted_power", 3000)) / 10
    default = min(50, limit)
    value = config.get("hysteresis", default)
    return value if number(value) and value <= limit else default


def settings_warnings(config):
    warnings = []
    for key, (low, high) in LIMITS.items():
        if key in config and not low <= config[key] <= high:
            warnings.append(f"{key} ({low}–{high})")
    if config.get("timer_red_seconds", 10) > config.get("timer_yellow_seconds", 100):
        warnings.append("timer_red_seconds > timer_yellow_seconds")
    loop = config.get("loop_interval_seconds", 5)
    if loop > config.get("timer_red_seconds", 10):
        warnings.append("loop_interval_seconds > timer_red_seconds")
    if loop > config.get("max_power_age", 60):
        warnings.append("loop_interval_seconds > max_power_age")
    return warnings


def mapping(value):
    return value if isinstance(value, dict) else {}


def sequence(value):
    return value if isinstance(value, list) else []


def recover(data, devices):
    """Reject ambiguous intent. Salvage unrelated history and isolate load errors."""
    keys = {d.entity_id for d in devices}
    climate = {d.entity_id for d in devices if d.entity_type == "climate"}
    modes = ("heat", "cool", "dry", "auto", "heat_cool", "fan_only")
    if not isinstance(data, dict) or any(type(data.get(k, False)) is not bool
                                         for k in ("is_active", "aggressive")):
        raise ValueError("Invalid management flags")
    if "pending_commands" in data and not {"is_active", "devices_switched_off"} <= data.keys():
        raise ValueError("Incomplete management state")
    result = dict(data)
    queue = data.get("devices_switched_off", [])
    if (not isinstance(queue, list) or not all(isinstance(k, str) and "." in k for k in queue)
            or len(queue) != len(set(queue))):
        raise ValueError("Invalid queue")
    result["devices_switched_off"] = [k for k in queue if k in keys]
    legacy = data.get("pending_command")
    commands = data.get("pending_commands", [] if legacy is None else [legacy])
    if not isinstance(commands, list) or (legacy is not None and legacy not in commands):
        raise ValueError("Invalid pending commands")
    pending = {}
    for cmd in commands:
        k = mapping(cmd).get("entity_id")
        if not isinstance(k, str) or k not in keys or k in pending:
            raise ValueError("Unidentified command")
        target = cmd.get("target")
        expected = modes if k in climate and target == "on" else (target,)
        if (target not in ("on", "off") or cmd.get("expected_state") not in expected
                or not number(cmd.get("power")) or not number(cmd.get("requested_at"))
                or any(type(cmd.get(flag, False)) is not bool for flag in ("uncertain", "warned"))
                or not isinstance(cmd.get("reason", ""), str)):
            raise ValueError("Invalid command")
        if (target == "on") != (k in queue):
            raise ValueError("Command inconsistent with queue")
        pending[k] = cmd
    result["pending_commands"] = list(pending.values())
    if not number(data.get("last_switchoff_time")):
        result["last_switchoff_time"] = None
    blocked = {k: "invalid_data" for k in mapping(data.get("restore_blocks")) if k in keys}
    saved = mapping(data.get("saved_climate_modes"))
    result["saved_climate_modes"] = {k: v for k, v in saved.items() if k in climate and v in modes}
    for k in climate.intersection(queue + list(pending)):
        if k not in result["saved_climate_modes"]:
            blocked[k] = "invalid_data"
    for field in ("observed_power", "frozen_power", "suspended"):
        result[field] = {}
        values = data.get(field, {})
        if field == "suspended" and not isinstance(values, dict):
            blocked.update(dict.fromkeys(keys, "invalid_data"))
        for k, value in mapping(values).items():
            if field == "frozen_power" and k not in queue:
                continue
            if k in keys:
                if number(value) and (field != "suspended" or value <= 253402300799):
                    result[field][k] = value
                elif field != "observed_power":
                    blocked[k] = "invalid_data"
    result["restore_blocks"] = blocked
    result["restores"] = {
        k: sorted(t for t in sequence(items) if number(t))[-2:]
        for k, items in mapping(data.get("restores")).items() if k in keys
    }
    history = mapping(mapping(data.get("restore")).get("rejection_history"))
    result["restore"] = {"rejection_history": {
        k: {"timestamp": item["timestamp"]}
        for k, item in history.items() if k in keys and number(mapping(item).get("timestamp"))
    }}
    result["events"] = [
        e for e in sequence(data.get("events"))
        if mapping(e).get("type") in ("DISTACCO", "RIACCENSIONE", "EXTERNAL")
        and number(e.get("timestamp")) and e["timestamp"] <= 253402300799
        and number(e.get("power")) and number(e.get("priority"))
        and isinstance(e.get("device"), str) and isinstance(e.get("reason", ""), str)
    ]
    return result
