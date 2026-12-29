"""Config + options flow (draft).

Minimal initial setup: only `name`, `power_sensor`, `contracted_power`.
Everything else has safe defaults and is adjusted later in the integration's
settings (options menu) or `reconfigure`. Single instance per Home Assistant.

Replaces manual `load_manager_config.yaml` + `apps.yaml`. Style follows
`energy-report`.
"""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.const import CONF_NAME
from homeassistant.data_entry_flow import section
from homeassistant.helpers import selector

from .validation import HVAC_POWER_MODES, LIMITS, diagnostic_config, has_estimate, invalid_settings, load_entity_id, load_icon
from .const import (
    CONF_CONTRACTED_POWER,
    CONF_DELAY_BETWEEN_SWITCHOFF,
    CONF_DELAY_RESTORE_SECONDS,
    CONF_DEVICES,
    CONF_EXPONENTIAL_PAUSE_BASE,
    CONF_HYSTERESIS,
    CONF_LOOP_INTERVAL_SECONDS,
    CONF_NOTIFICATION_SERVICE,
    CONF_POWER_SENSOR,
    CONF_RED_FACTOR,
    CONF_TIMER_RED_SECONDS,
    CONF_TIMER_YELLOW_SECONDS,
    CONF_YELLOW_FACTOR,
    DEFAULTS,
    DEFAULT_SUSPENSION_MINUTES,
    DOMAIN,
)

MAX_LOADS = 100

POWER_UNITS = {"W", "kW", "MW"}

# --- essentials only at initial setup --------------------------------------

MINIMAL_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_NAME, default="loadManager"): selector.TextSelector(),
        vol.Required(CONF_POWER_SENSOR): selector.EntitySelector(
            selector.EntitySelectorConfig(domain="sensor")
        ),
        vol.Required(CONF_CONTRACTED_POWER, default=DEFAULTS[CONF_CONTRACTED_POWER]): selector.NumberSelector(
            selector.NumberSelectorConfig(min=50, step=50, unit_of_measurement="W", mode=selector.NumberSelectorMode.BOX)
        ),
    }
)


def _power_entity_selector() -> selector.EntitySelector:
    return selector.EntitySelector(selector.EntitySelectorConfig(domain="sensor"))


def _number(min_value, step, unit=None, max_value=None):
    cfg = {"min": min_value, "step": step, "mode": selector.NumberSelectorMode.BOX}
    if max_value is not None:
        cfg["max"] = max_value
    if unit is not None:
        cfg["unit_of_measurement"] = unit
    return selector.NumberSelector(selector.NumberSelectorConfig(**cfg))


# --- advanced options menu (everything else, after setup) -------------------

def _duration(key):
    low, high = LIMITS[key]
    return _number(low, 1, "min" if key == "suspension_minutes" else "s", high)


def _advanced_schema(current):
    power = current[CONF_CONTRACTED_POWER]
    minutes = current.get("suspension_minutes", DEFAULT_SUSPENSION_MINUTES)
    return vol.Schema({
        vol.Optional(CONF_POWER_SENSOR): _power_entity_selector(),
        vol.Optional(CONF_CONTRACTED_POWER, default=DEFAULTS[CONF_CONTRACTED_POWER]): _number(50, 50, "W"),
        vol.Optional(CONF_TIMER_RED_SECONDS, default=DEFAULTS[CONF_TIMER_RED_SECONDS]): _duration(CONF_TIMER_RED_SECONDS),
        vol.Optional(CONF_TIMER_YELLOW_SECONDS, default=DEFAULTS[CONF_TIMER_YELLOW_SECONDS]): _duration(CONF_TIMER_YELLOW_SECONDS),
        vol.Optional(CONF_DELAY_BETWEEN_SWITCHOFF, default=DEFAULTS[CONF_DELAY_BETWEEN_SWITCHOFF]): _duration(CONF_DELAY_BETWEEN_SWITCHOFF),
        vol.Optional(CONF_DELAY_RESTORE_SECONDS, default=DEFAULTS[CONF_DELAY_RESTORE_SECONDS]): _duration(CONF_DELAY_RESTORE_SECONDS),
        vol.Optional(CONF_EXPONENTIAL_PAUSE_BASE, default=DEFAULTS[CONF_EXPONENTIAL_PAUSE_BASE]): _duration(CONF_EXPONENTIAL_PAUSE_BASE),
        vol.Optional(CONF_LOOP_INTERVAL_SECONDS, default=DEFAULTS[CONF_LOOP_INTERVAL_SECONDS]): _duration(CONF_LOOP_INTERVAL_SECONDS),
        vol.Optional(CONF_NOTIFICATION_SERVICE): selector.EntitySelector(
            selector.EntitySelectorConfig(domain="notify")
        ),
        vol.Optional(CONF_YELLOW_FACTOR, default=DEFAULTS[CONF_YELLOW_FACTOR]): _number(1, 0.01, None, 2),
        vol.Optional(CONF_RED_FACTOR, default=DEFAULTS[CONF_RED_FACTOR]): _number(1, 0.01, None, 3),
        vol.Optional(CONF_HYSTERESIS, default=min(50, power / 10)): _number(0, 1, "W", power / 10),
        vol.Optional("max_power_age", default=60): _duration("max_power_age"),
        vol.Required("suspension_minutes", default=minutes): _duration("suspension_minutes"),
    })

# Managed loads are collected initially and editable from the options menu.
# Aggressive mode needs no extra fields: it is derived from the NORMAL values
# above (see core.StateManager.set_aggressive).

DEVICE_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_NAME): str,
        vol.Optional("icon"): selector.IconSelector(),
        vol.Required("entity_id"): selector.EntitySelector(
            selector.EntitySelectorConfig(domain=["switch", "climate", "input_boolean"])
        ),
        vol.Required("priority", default=1): _number(1, 1, None, MAX_LOADS),
        vol.Optional("power_sensor"): _power_entity_selector(),
        vol.Optional("estimated_power", default=0): _number(0, 10, "W"),
        vol.Optional("enabled", default=True): selector.BooleanSelector(),
        **{vol.Optional("power_" + mode): _number(0, 10, "W")
           for mode in HVAC_POWER_MODES},
    }
)


def _power_error(hass, entity_id):
    state = hass.states.get(entity_id)
    if state is None or state.attributes.get("unit_of_measurement") not in POWER_UNITS:
        return "invalid_power_sensor"
    return None


def _timer_errors(data):
    fields = (CONF_TIMER_RED_SECONDS, CONF_TIMER_YELLOW_SECONDS,
              CONF_DELAY_BETWEEN_SWITCHOFF, CONF_DELAY_RESTORE_SECONDS,
              CONF_EXPONENTIAL_PAUSE_BASE, CONF_LOOP_INTERVAL_SECONDS,
              "max_power_age", "suspension_minutes")
    return {key: "whole_duration" for key in fields
            if key in data and not float(data[key]).is_integer()}


def _global_errors(hass, data):
    if float(data.get(CONF_CONTRACTED_POWER, 0)) <= 0:
        return {"base": "invalid_settings"}
    if data.get(CONF_TIMER_RED_SECONDS, 10) > data.get(CONF_TIMER_YELLOW_SECONDS, 100):
        return {"base": "timer_order"}
    if data.get(CONF_RED_FACTOR, 1.33) <= data.get(CONF_YELLOW_FACTOR, 1.10):
        return {"base": "invalid_settings"}
    band = data.get(CONF_HYSTERESIS, 0)
    if not isinstance(band, (float, int)) or band > data[CONF_CONTRACTED_POWER] / 10:
        return {"base": "invalid_hysteresis"}
    error = _power_error(hass, data[CONF_POWER_SENSOR])
    return {CONF_POWER_SENSOR: error} if error else {}


def _canonical_row(row):
    if not isinstance(row, dict):
        return row
    result = dict(row)
    result["entity_id"] = load_entity_id(row)
    for key in ("switch", "climate", "input_boolean"):
        result.pop(key, None)
    return result


def _device_form(device):
    data = dict(device)
    estimate = data.get("estimated_power", 0)
    if isinstance(estimate, dict):
        data["estimated_power"] = estimate.get("heat", 0)
        data.update({"power_" + mode: value for mode, value in estimate.items() if mode in HVAC_POWER_MODES})
    return data


def _device_data(data):
    result = {k: v for k, v in data.items() if not k.startswith("power_")}
    if icon := load_icon(result.pop("icon", None)):
        result["icon"] = icon
    # power_sensor is a different field from the per-mode power inputs.
    if data.get("power_sensor"):
        result["power_sensor"] = data["power_sensor"]
    if data["entity_id"].startswith("climate."):
        modes = {mode: data["power_" + mode] for mode in HVAC_POWER_MODES if "power_" + mode in data}
        if modes:
            modes.setdefault("heat", data.get("estimated_power", 0))
            result["estimated_power"] = modes
    return result


def _device_errors(hass, data, devices, editing=None):
    if data.get("icon", "").strip() and not load_icon(data["icon"]):
        return {"icon": "invalid_icon"}
    if not data.get("name", "").strip():
        return {"name": "empty_name"}
    if not float(data.get("priority", 1)).is_integer() or not 1 <= data.get("priority", 1) <= MAX_LOADS:
        return {"priority": "invalid_order"}
    entity_id = data["entity_id"]
    if any(load_entity_id(d) == entity_id and entity_id != editing for d in devices):
        return {"entity_id": "duplicate_device"}
    if data.get("power_sensor"):
        error = _power_error(hass, data["power_sensor"])
        if error:
            return {"power_sensor": error}
    elif not has_estimate(_device_data(data).get("estimated_power", 0)):
        return {"estimated_power": "missing_estimate"}
    return {}


def ordered_loads(devices):
    """Normalize saved priorities to consecutive positions, including excluded loads."""
    return [{**_canonical_row(d), "priority": i} for i, d in enumerate(
        sorted(devices, key=lambda d: d.get("priority", 0)), 1)]


def insert_load(devices, load, position):
    devices = [d for d in devices if d["entity_id"] != load["entity_id"]]
    devices.insert(max(0, min(int(position) - 1, len(devices))), load)
    return [{**d, "priority": i} for i, d in enumerate(devices, 1)]


class loadManagerConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow. Single instance."""

    VERSION = 3
    MINOR_VERSION = 3

    async def async_step_user(self, user_input: dict[str, Any] | None = None):
        # block a second instance
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()

        errors = _global_errors(self.hass, user_input) if user_input is not None else {}
        if user_input is not None and not errors:
            self._globals = dict(user_input)
            self._devices: list[dict[str, Any]] = []
            return await self.async_step_device()
        return self.async_show_form(step_id="user", data_schema=MINIMAL_SCHEMA, errors=errors)

    async def async_step_device(self, user_input: dict[str, Any] | None = None):
        """Add a managed load. Required as part of initial setup (not deferred to options)."""
        if len(self._devices) >= MAX_LOADS:
            return self.async_abort(reason="too_many_loads")
        errors = _device_errors(self.hass, user_input, self._devices) if user_input is not None else {}
        if user_input is not None and not errors:
            self._devices = insert_load(self._devices, _device_data(user_input), user_input["priority"])
            return await self.async_step_add_another()
        return self.async_show_form(step_id="device", data_schema=DEVICE_SCHEMA, errors=errors)

    async def async_step_add_another(self, user_input: dict[str, Any] | None = None):
        """Loop: add another load, or finish creating the (single) instance."""
        if user_input is None:
            return self.async_show_form(
                step_id="add_another",
                data_schema=vol.Schema(
                    {vol.Required("add_another", default=False): selector.BooleanSelector()}
                ),
            )
        if user_input.get("add_another"):
            return await self.async_step_device()
        data = {**self._globals, CONF_DEVICES: self._devices}
        return self.async_create_entry(title=self._globals.get(CONF_NAME, "loadManager"), data=data)

    # NOTE: HA has no variable-length repeating group inside one voluptuous
    # form; devices are added in immediate follow-up steps of the SAME initial
    # setup flow, before the entry is saved. At least one device is required.

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None):
        entry = self._get_reconfigure_entry()
        if getattr(getattr(entry, "runtime_data", None), "config_errors", None):
            return self.async_abort(reason="fix_settings_first")
        errors = _global_errors(self.hass, {**entry.data, **entry.options, **user_input}) if user_input is not None else {}
        if user_input is not None and not errors:
            return self.async_update_reload_and_abort(entry, data={**entry.data, **user_input},
                options={**entry.options, **user_input}, title=user_input[CONF_NAME])
        values = {**entry.data, **entry.options, **(user_input or {})}
        schema = MINIMAL_SCHEMA
        if errors.get("base") == "invalid_hysteresis":
            limit = values[CONF_CONTRACTED_POWER] / 10
            values[CONF_HYSTERESIS] = min(50, limit)
            schema = schema.extend({vol.Required(CONF_HYSTERESIS): _number(0, 1, "W", limit)})
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(schema, values),
            errors=errors,
        )

    @staticmethod
    def async_get_options_flow(config_entry):
        return loadManagerOptionsFlow()


class loadManagerOptionsFlow(config_entries.OptionsFlow):
    """Edit global settings or individual loads; retain unrelated options."""

    def _current(self):
        return {**self.config_entry.data, **self.config_entry.options}

    def _loads_busy(self):
        controller = getattr(self.config_entry, "runtime_data", None)
        return controller is not None and (
            controller.pending_command is not None or bool(controller.devices_switched_off)
        )

    async def async_step_init(self, user_input=None):
        controller = getattr(self.config_entry, "runtime_data", None)
        if getattr(controller, "config_errors", None):
            return await self.async_step_fix_settings()
        menu = ["advanced", "devices", "recovery"]
        if getattr(controller, "repair_targets", ()):
            menu.append("repair")
        return self.async_show_menu(step_id="init", menu_options=menu)

    async def async_step_fix_device(self, user_input=None):
        """Correct one damaged row at a time without committing a partial list."""
        if self._current() != self._repair_original:
            return self.async_abort(reason="configuration_changed")
        rows = self._fixed_loads
        i = self._bad_row
        errors = {}
        if user_input is not None:
            others = [d for n, d in enumerate(rows) if n != i and isinstance(d, dict)]
            errors = _device_errors(self.hass, user_input, others)
            if not errors:
                rows[i] = _device_data(user_input)
                return await self.async_step_fix_settings()
        source = rows[i] if isinstance(rows[i], dict) else {}
        values = _device_form(source)
        suggested = {}
        for field, validator in DEVICE_SCHEMA.schema.items():
            key = str(field)
            if key not in values:
                continue
            try:
                if key == "name" and not isinstance(values[key], str):
                    continue
                suggested[key] = validator(values[key])
            except (TypeError, ValueError, vol.Invalid):
                continue
        return self.async_show_form(step_id="fix_device", errors=errors,
            description_placeholders={"position": str(i + 1)},
            data_schema=self.add_suggested_values_to_schema(DEVICE_SCHEMA, suggested))

    async def async_step_fix_settings(self, user_input=None):
        current = self._current()
        if not hasattr(self, "_repair_original"):
            self._repair_original = current
        elif current != self._repair_original:
            return self.async_abort(reason="configuration_changed")
        fixed = {}
        rows = current.get("devices")
        if isinstance(rows, list) and "devices" in invalid_settings(current):
            if not hasattr(self, "_fixed_loads"):
                self._fixed_loads = [_canonical_row(row) for row in rows]
            seen = set()
            for i, row in enumerate(self._fixed_loads):
                if ("devices" in invalid_settings({"devices": [row]})
                        or row.get("entity_id") in seen):
                    self._bad_row = i
                    return await self.async_step_fix_device()
                if row.get("entity_id"):
                    seen.add(row["entity_id"])
            fixed["devices"] = self._fixed_loads
            current = {**current, **fixed}
        invalid = invalid_settings(current)
        if not invalid:
            if fixed:
                return self.async_create_entry(data={**self.config_entry.options, **fixed})
            return self.async_abort(reason="configuration_changed")
        safe = diagnostic_config(current, invalid)
        safe.setdefault(CONF_CONTRACTED_POWER, 3000)
        selectors = {str(k): v for k, v in _advanced_schema(safe).schema.items()}
        selectors["startup_limit"] = _number(0, 1)
        selectors["devices"] = selector.ObjectSelector({"multiple": True})
        errors = {}
        if user_input is not None:
            merged = {**current, **user_input}
            if invalid_settings(merged):
                errors = {"base": "invalid_settings"}
            else:
                errors = _timer_errors(user_input)
                if CONF_POWER_SENSOR in user_input:
                    error = _power_error(self.hass, user_input[CONF_POWER_SENSOR])
                    if error:
                        errors[CONF_POWER_SENSOR] = error
                if merged.get(CONF_RED_FACTOR, 1.33) <= merged.get(CONF_YELLOW_FACTOR, 1.10):
                    errors["base"] = "invalid_settings"
                if ({CONF_TIMER_RED_SECONDS, CONF_TIMER_YELLOW_SECONDS} & user_input.keys()
                        and merged.get(CONF_TIMER_RED_SECONDS, 10) > merged.get(CONF_TIMER_YELLOW_SECONDS, 100)):
                    errors["base"] = "timer_order"
            if not errors:
                return self.async_create_entry(data={**self.config_entry.options, **fixed, **user_input})
        schema = vol.Schema({vol.Required(k): selectors[k] for k in invalid})
        return self.async_show_form(step_id="fix_settings", errors=errors,
            description_placeholders={"fields": ", ".join(invalid.values())}, data_schema=schema)

    async def async_step_repair(self, user_input=None):
        controller = getattr(self.config_entry, "runtime_data", None)
        targets = getattr(controller, "repair_targets", ())
        if not targets:
            return self.async_abort(reason="configuration_changed")
        if user_input is None:
            self._repair_controller = controller
        if controller is not self._repair_controller:
            return self.async_abort(reason="configuration_changed")
        if controller.storage_locked:
            self._repair_target = "all"
        elif user_input is None:
            return self.async_show_form(step_id="repair", data_schema=vol.Schema({
                vol.Required("load"): selector.SelectSelector({"options": list(targets)})
            }))
        else:
            self._repair_target = user_input["load"]
        return await self.async_step_confirm_repair()

    async def async_step_confirm_repair(self, user_input=None):
        controller = getattr(self.config_entry, "runtime_data", None)
        target = self._repair_target
        if controller is not self._repair_controller or target not in controller.repair_targets:
            return self.async_abort(reason="configuration_changed")
        errors = {}
        if user_input is not None:
            if user_input.get("confirm") is True:
                result = await controller.async_repair(target)
                return self.async_abort(reason=result or "repair_complete")
            errors["base"] = "repair_confirm"
        return self.async_show_form(step_id="confirm_repair", errors=errors,
            description_placeholders={"target": target if target != "all" else
                ("Tutti i dati operativi" if self.hass.config.language == "it" else "All operational data")},
            data_schema=vol.Schema({vol.Required("confirm", default=False): selector.BooleanSelector()}))

    async def async_step_advanced(self, user_input=None):
        current = self._current()
        errors = {}
        if user_input is not None:
            merged = {**current, **user_input}
            errors = _timer_errors(user_input) or _global_errors(self.hass, merged)
            if not errors:
                options = {**self.config_entry.options, **user_input}
                options[CONF_NOTIFICATION_SERVICE] = user_input.get(CONF_NOTIFICATION_SERVICE)
                return self.async_create_entry(data=options)
            current = merged
        return self.async_show_form(step_id="advanced",
            data_schema=self.add_suggested_values_to_schema(_advanced_schema(current), current), errors=errors)

    def _draft_loads(self):
        if not hasattr(self, "_draft"):
            self._draft = ordered_loads(self._current()[CONF_DEVICES])
        return self._draft

    async def async_step_devices(self, user_input=None):
        if self._loads_busy():
            return self.async_abort(reason="loads_busy")
        devices = self._draft_loads()
        errors = {}
        if user_input is not None:
            edited = []
            moves = []
            for i, d in enumerate(devices, 1):
                values = user_input[f"load_{i}"]
                error = ("empty_name" if not values["name"].strip() else
                         "invalid_order" if not float(values["priority"]).is_integer() else None)
                if error:
                    return self.async_show_form(step_id="devices",
                        data_schema=self.cur_step["data_schema"], errors={"base": error},
                        description_placeholders={f"load_{n}": d["name"] for n, d in enumerate(devices, 1)})
                edited.append({**d, "name": values["name"], "enabled": values["enabled"]})
                position = int(values["priority"])
                if position != i:
                    moves.append((d["entity_id"], position))
            # Apply explicit moves in original row order, then renumber once.
            for entity_id, position in moves:
                load = next(d for d in edited if d["entity_id"] == entity_id)
                edited.remove(load)
                edited.insert(position - 1, load)
            self._draft = [{**d, "priority": i} for i, d in enumerate(edited, 1)]
            action = user_input.get("action", "save")
            if action == "add":
                return await self.async_step_add_device()
            if action == "advanced":
                editing = user_input.get("advanced_device", "none")
                if editing != "none":
                    self._editing = editing
                    return await self.async_step_edit_device()
                errors = {"base": "choose_load"}
            else:
                # Refuse overwriting a concurrent editor or an external configuration change.
                if self._current()[CONF_DEVICES] != self._draft_original:
                    return self.async_abort(reason="configuration_changed")
                return self.async_create_entry(data={**self.config_entry.options, CONF_DEVICES: self._draft})
            devices = self._draft
        else:
            if not hasattr(self, "_draft_original"):
                from copy import deepcopy
                self._draft_original = deepcopy(self._current()[CONF_DEVICES])
        fields = {}
        placeholders = {}
        for i, d in enumerate(devices, 1):
            key = f"load_{i}"
            placeholders[key] = d["name"]
            fields[vol.Required(key)] = section(vol.Schema({
                vol.Required("name", default=d["name"]): selector.TextSelector(),
                vol.Required("priority", default=i): _number(1, 1, None, len(devices)),
                vol.Required("enabled", default=d.get("enabled", True)): selector.BooleanSelector(),
            }), {"collapsed": False})
        fields[vol.Required("action", default="save")] = selector.SelectSelector({
            "options": ["save", "add", "advanced"], "translation_key": "load_action"})
        fields[vol.Optional("advanced_device", default="none")] = selector.SelectSelector({
            "options": [{"value": "none", "label": "—"}] + [
                {"value": d["entity_id"], "label": f'{d["priority"]} · {d["name"]}'} for d in devices]})
        return self.async_show_form(step_id="devices", data_schema=vol.Schema(fields),
            errors=errors, description_placeholders=placeholders)

    async def async_step_add_device(self, user_input=None):
        if len(self._draft_loads()) >= MAX_LOADS:
            return self.async_abort(reason="too_many_loads")
        self._editing = None
        return await self.async_step_edit_device(user_input)

    async def async_step_edit_device(self, user_input=None):
        if self._loads_busy():
            return self.async_abort(reason="loads_busy")
        devices = self._draft_loads()
        editing = getattr(self, "_editing", None)
        existing = next((d for d in devices if d["entity_id"] == editing), {})
        errors = {}
        if user_input is not None:
            if user_input.get("remove"):
                if len(devices) == 1:
                    errors = {"base": "last_device"}
                else:
                    self._draft = ordered_loads([d for d in devices if d["entity_id"] != editing])
                    return await self.async_step_devices()
            else:
                merged = {**_device_form(existing), **user_input}
                # Home Assistant omits a cleared optional selector on submit.
                if "icon" not in user_input:
                    merged.pop("icon", None)
                errors = _device_errors(self.hass, merged, devices, editing)
                if not errors:
                    load = _device_data(merged)
                    load.pop("remove", None)
                    remaining = [d for d in devices if d["entity_id"] != editing]
                    self._draft = insert_load(remaining, load, merged.get("priority", len(devices) + 1))
                    return await self.async_step_devices()
        schema = DEVICE_SCHEMA if editing is None else vol.Schema({
            key: value for key, value in DEVICE_SCHEMA.schema.items()
            if str(key) not in {"priority", "enabled"}
        })
        if editing is not None:
            schema = schema.extend({vol.Optional("remove", default=False): selector.BooleanSelector()})
        defaults = _device_form(existing) if existing else {"priority": len(devices) + 1}
        return self.async_show_form(step_id="edit_device", data_schema=self.add_suggested_values_to_schema(
            schema, defaults), errors=errors)


    async def async_step_recovery(self, user_input=None):
        controller = getattr(self.config_entry, "runtime_data", None)
        if controller is None:
            return self.async_abort(reason="not_loaded")
        if user_input is None:
            self._recovery_command = controller.pending_command
        if controller.pending_command is None or controller.pending_command is not self._recovery_command:
            return self.async_abort(reason="no_pending")
        errors = {}
        if user_input is not None:
            if not user_input.get("confirm"):
                errors = {"base": "confirm_required"}
            else:
                error = await controller.async_resolve_pending(self._recovery_command)
                if error is None:
                    return self.async_abort(reason="recovery_complete")
                errors = {"base": error}
        return self.async_show_form(step_id="recovery", errors=errors,
            description_placeholders={"load": self._recovery_command["entity_id"]},
            data_schema=vol.Schema({vol.Required("confirm", default=False): selector.BooleanSelector()}))
