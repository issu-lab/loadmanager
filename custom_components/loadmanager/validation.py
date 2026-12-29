"""Configuration bounds and recovery of persisted controller data."""

import re
from math import isfinite

HVAC_POWER_MODES = ("heat", "cool", "dry", "fan_only", "auto", "heat_cool")


def load_icon(value: object) -> str | None:
    """Ignore malformed display preferences without affecting load control."""
    if isinstance(value, str):
        icon = value.strip()
        if re.fullmatch(r"[a-zA-Z0-9_-]+:[a-zA-Z0-9_-]+", icon):
            return icon
    return None


def has_estimate(power):
    values = power.values() if isinstance(power, dict) else (power,)
    return any(number(value) and value > 0 for value in values)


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


def load_entity_id(row):
    """Resolve current and legacy load identifiers consistently."""
    return row.get("entity_id") or row.get("switch") or row.get("climate") or row.get("input_boolean")


def invalid_settings(config):
    """Report malformed inputs separately from usable legacy duration warnings."""
    errors = {}
    for key, (low, high) in LIMITS.items():
        if key not in config:
            continue
        value = config[key]
        if (not number(value) or not float(value).is_integer()
                or (key == "loop_interval_seconds" and value < 1)):
            errors[key] = f"{key} ({low}–{high})"
    for key, low, high in (("contracted_power", 50, None), ("yellow_factor", 1, 2),
                           ("red_factor", 1, 3), ("startup_limit", 0, None)):
        if key in config:
            value = config[key]
            if (not number(value) or value < low or (high and value > high)
                    or (key == "startup_limit" and not float(value).is_integer())):
                errors[key] = f"{key} ({low}–{high})" if high else f"{key} (≥ {low})"
    if not {"red_factor", "yellow_factor"}.intersection(errors) and (
            config.get("red_factor", 1.33) <= config.get("yellow_factor", 1.10)):
        errors.update(red_factor="red_factor (1–3)", yellow_factor="yellow_factor (1–2)")
    if not isinstance(config.get("power_sensor"), str) or not config["power_sensor"].startswith("sensor.") or not config["power_sensor"][7:]:
        errors["power_sensor"] = "power_sensor (sensor.*)"
    devices = config.get("devices", [])
    if not isinstance(devices, list):
        errors["devices"] = "devices (list)"
    else:
        seen = set()
        for i, d in enumerate(devices, 1):
            if not isinstance(d, dict):
                errors["devices"] = f"devices[{i}]"
                break
            power = d.get("estimated_power", 0)
            readings = power.values() if isinstance(power, dict) else [power]
            if "name" in d and (not isinstance(d["name"], str) or not d["name"].strip()):
                errors["devices"] = f"devices[{i}].name"
            if isinstance(power, dict) and any(mode not in HVAC_POWER_MODES for mode in power):
                errors["devices"] = f"devices[{i}].estimated_power (HVAC)"
            if not all(number(v) for v in readings):
                errors["devices"] = f"devices[{i}].estimated_power (≥ 0 W)"
            priority = d.get("priority", 1)
            if not number(priority) or not float(priority).is_integer() or not 1 <= priority <= 100:
                errors["devices"] = f"devices[{i}].priority (1–100)"
            if not isinstance(d.get("enabled", True), bool):
                errors["devices"] = f"devices[{i}].enabled (true/false)"
            if d.get("power_sensor") is not None and not isinstance(d["power_sensor"], str):
                errors["devices"] = f"devices[{i}].power_sensor (sensor.*)"
            entity = load_entity_id(d)
            if (not isinstance(entity, str) or not entity.startswith(("switch.", "climate.", "input_boolean."))
                    or entity in seen or not entity.split(".", 1)[1]
                    or (d.get("entity_type") and d["entity_type"] != entity.split(".", 1)[0])):
                errors["devices"] = f"devices[{i}].entity_id (switch/climate/input_boolean)"
                break
            seen.add(entity)
    return errors


def diagnostic_config(config, errors):
    safe = {k: v for k, v in config.items() if k not in errors}
    safe.setdefault("power_sensor", "sensor.loadmanager_invalid_configuration")
    return safe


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
    result = {"is_active": False, "aggressive": False, **data}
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
    # Older undifferentiated blocks may include damaged suspension data.
    blocked = {k: "cycle" if reason == "cycle" else "protected"
               for k, reason in mapping(data.get("restore_blocks")).items() if k in keys}
    saved = mapping(data.get("saved_climate_modes"))
    result["saved_climate_modes"] = {k: v for k, v in saved.items() if k in climate and v in modes}
    for k in climate.intersection(queue + list(pending)):
        if k not in result["saved_climate_modes"]:
            blocked.setdefault(k, "cycle")
    for field in ("observed_power", "frozen_power", "suspended"):
        result[field] = {}
        values = data.get(field, {})
        if field == "suspended" and not isinstance(values, dict):
            blocked.update(dict.fromkeys(keys, "protected"))
        for k, value in mapping(values).items():
            if field == "frozen_power" and k not in queue:
                continue
            if k in keys:
                if number(value) and (field != "suspended" or value <= 253402300799):
                    result[field][k] = value
                elif field == "suspended":
                    blocked[k] = "protected"
                elif field == "frozen_power":
                    blocked.setdefault(k, "cycle")
    result["observed_at"] = {k: stamp for k, stamp in mapping(data.get("observed_at")).items()
                             if k in result["observed_power"] and number(stamp)}
    result["observed_power"] = {k: v for k, v in result["observed_power"].items()
                                if k in result["observed_at"]}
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
