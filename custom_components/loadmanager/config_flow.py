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
from homeassistant.helpers import selector

from .const import (
    CONF_CONTRACTED_POWER,
    CONF_DELAY_BETWEEN_SWITCHOFF,
    CONF_DELAY_RESTORE_MINUTES,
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
    DOMAIN,
)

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

ADVANCED_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_POWER_SENSOR): _power_entity_selector(),
        vol.Optional(CONF_CONTRACTED_POWER, default=DEFAULTS[CONF_CONTRACTED_POWER]): _number(50, 50, "W"),
        vol.Optional(CONF_TIMER_RED_SECONDS, default=DEFAULTS[CONF_TIMER_RED_SECONDS]): _number(1, 1, "s"),
        vol.Optional(CONF_TIMER_YELLOW_SECONDS, default=DEFAULTS[CONF_TIMER_YELLOW_SECONDS]): _number(1, 1, "s"),
        vol.Optional(CONF_DELAY_BETWEEN_SWITCHOFF, default=DEFAULTS[CONF_DELAY_BETWEEN_SWITCHOFF]): _number(0, 1, "s"),
        vol.Optional(CONF_DELAY_RESTORE_MINUTES, default=DEFAULTS[CONF_DELAY_RESTORE_MINUTES]): _number(0, 1, "min"),
        vol.Optional(CONF_EXPONENTIAL_PAUSE_BASE, default=DEFAULTS[CONF_EXPONENTIAL_PAUSE_BASE]): _number(0, 1, "s"),
        vol.Optional(CONF_LOOP_INTERVAL_SECONDS, default=DEFAULTS[CONF_LOOP_INTERVAL_SECONDS]): _number(1, 1, "s"),
        vol.Optional(CONF_NOTIFICATION_SERVICE): selector.EntitySelector(
            selector.EntitySelectorConfig(domain="notify")
        ),
        vol.Optional(CONF_YELLOW_FACTOR, default=DEFAULTS[CONF_YELLOW_FACTOR]): _number(1, 0.01, None, 2),
        vol.Optional(CONF_RED_FACTOR, default=DEFAULTS[CONF_RED_FACTOR]): _number(1, 0.01, None, 3),
        vol.Optional(CONF_HYSTERESIS, default=DEFAULTS[CONF_HYSTERESIS]): _number(0, 1, "W"),
    }
)

# Managed loads are collected initially and editable from the options menu.
# Aggressive mode needs no extra fields: it is derived from the NORMAL values
# above (see core.StateManager.set_aggressive).
HVAC_POWER_MODES = ("heat", "cool", "dry", "fan_only", "auto", "heat_cool")
DEVICE_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_NAME): str,
        vol.Required("entity_id"): selector.EntitySelector(
            selector.EntitySelectorConfig(domain=["switch", "climate", "input_boolean"])
        ),
        vol.Required("priority", default=0): _number(0, 1, None, 100),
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


def _global_errors(hass, data):
    if float(data.get(CONF_CONTRACTED_POWER, 0)) <= 0:
        return {"base": "invalid_settings"}
    if data.get(CONF_RED_FACTOR, 1.33) <= data.get(CONF_YELLOW_FACTOR, 1.10):
        return {"base": "invalid_settings"}
    error = _power_error(hass, data[CONF_POWER_SENSOR])
    return {CONF_POWER_SENSOR: error} if error else {}


def _device_form(device):
    data = dict(device)
    estimate = data.get("estimated_power", 0)
    if isinstance(estimate, dict):
        data["estimated_power"] = estimate.get("heat", 0)
        data.update({"power_" + mode: value for mode, value in estimate.items() if mode in HVAC_POWER_MODES})
    return data


def _device_data(data):
    result = {k: v for k, v in data.items() if not k.startswith("power_")}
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
    entity_id = data["entity_id"]
    if any(d["entity_id"] == entity_id and d["entity_id"] != editing for d in devices):
        return {"entity_id": "duplicate_device"}
    if data.get("power_sensor"):
        error = _power_error(hass, data["power_sensor"])
        if error:
            return {"power_sensor": error}
    return {}


class loadManagerConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow. Single instance."""

    VERSION = 1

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
        errors = _device_errors(self.hass, user_input, self._devices) if user_input is not None else {}
        if user_input is not None and not errors:
            self._devices.append(_device_data(user_input))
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
        errors = _global_errors(self.hass, {**entry.data, **entry.options, **user_input}) if user_input is not None else {}
        if user_input is not None and not errors:
            return self.async_update_reload_and_abort(entry, data={**entry.data, **user_input},
                options={**entry.options, **user_input}, title=user_input[CONF_NAME])
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(MINIMAL_SCHEMA, {**entry.data, **entry.options}),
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
        return self.async_show_menu(step_id="init", menu_options=["advanced", "devices", "recovery"])

    async def async_step_advanced(self, user_input=None):
        current = self._current()
        errors = {}
        if user_input is not None:
            merged = {**current, **user_input}
            errors = _global_errors(self.hass, merged)
            if not errors:
                options = {**self.config_entry.options, **user_input}
                options[CONF_NOTIFICATION_SERVICE] = user_input.get(CONF_NOTIFICATION_SERVICE)
                return self.async_create_entry(data=options)
        return self.async_show_form(step_id="advanced",
            data_schema=self.add_suggested_values_to_schema(ADVANCED_SCHEMA, current), errors=errors)

    async def async_step_devices(self, user_input=None):
        if self._loads_busy():
            return self.async_abort(reason="loads_busy")
        return self.async_show_menu(step_id="devices",
            menu_options=["add_device", "choose_device", "remove_device"])

    async def async_step_add_device(self, user_input=None):
        self._editing = None
        return await self.async_step_edit_device(user_input)

    async def async_step_choose_device(self, user_input=None):
        if user_input is not None:
            self._editing = user_input["entity_id"]
            return await self.async_step_edit_device()
        return self._choose_form("choose_device")

    def _choose_form(self, step):
        devices = self._current()[CONF_DEVICES]
        return self.async_show_form(step_id=step, data_schema=vol.Schema({
            vol.Required("entity_id"): vol.In({d["entity_id"]: d["name"] for d in devices})}))

    async def async_step_edit_device(self, user_input=None):
        if self._loads_busy():
            return self.async_abort(reason="loads_busy")
        devices = list(self._current()[CONF_DEVICES])
        editing = getattr(self, "_editing", None)
        existing = next((d for d in devices if d["entity_id"] == editing), {})
        errors = {}
        if user_input is not None:
            errors = _device_errors(self.hass, user_input, devices, editing)
            if not errors:
                devices = [d for d in devices if d["entity_id"] != editing]
                devices.append(_device_data(user_input))
                return self.async_create_entry(data={**self.config_entry.options, CONF_DEVICES: devices})
        return self.async_show_form(step_id="edit_device", data_schema=self.add_suggested_values_to_schema(
            DEVICE_SCHEMA, _device_form(existing)), errors=errors)

    async def async_step_remove_device(self, user_input=None):
        if self._loads_busy():
            return self.async_abort(reason="loads_busy")
        if user_input is not None:
            devices = [d for d in self._current()[CONF_DEVICES] if d["entity_id"] != user_input["entity_id"]]
            if not devices:
                return self.async_abort(reason="last_device")
            return self.async_create_entry(data={**self.config_entry.options, CONF_DEVICES: devices})
        return self._choose_form("remove_device")


    async def async_step_recovery(self, user_input=None):
        controller = getattr(self.config_entry, "runtime_data", None)
        if controller is None:
            return self.async_abort(reason="not_loaded")
        if controller.pending_command is None:
            return self.async_abort(reason="no_pending")
        errors = {}
        if user_input is not None:
            if not user_input.get("confirm"):
                errors = {"base": "confirm_required"}
            else:
                error = await controller.async_resolve_pending()
                if error is None:
                    return self.async_abort(reason="recovery_complete")
                errors = {"base": error}
        return self.async_show_form(step_id="recovery", errors=errors,
            data_schema=vol.Schema({vol.Required("confirm", default=False): selector.BooleanSelector()}))
