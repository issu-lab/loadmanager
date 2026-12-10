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
        vol.Required(CONF_NAME, default="Load Manager"): selector.TextSelector(),
        vol.Required(CONF_POWER_SENSOR): selector.EntitySelector(
            selector.EntitySelectorConfig(domain="sensor")
        ),
        vol.Required(CONF_CONTRACTED_POWER, default=DEFAULTS[CONF_CONTRACTED_POWER]): selector.NumberSelector(
            selector.NumberSelectorConfig(min=0, step=50, unit_of_measurement="W", mode=selector.NumberSelectorMode.BOX)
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
        vol.Optional(CONF_CONTRACTED_POWER, default=DEFAULTS[CONF_CONTRACTED_POWER]): _number(0, 50, "W"),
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

# NOTE (draft): managed loads (`devices`) are collected in the initial flow
# (async_step_device + async_step_add_another), not in the advanced options.
# Aggressive mode needs no extra fields: it is derived from the NORMAL values
# above (see core.StateManager.set_aggressive).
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
    }
)


class LoadManagerConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow. Single instance."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None):
        # block a second instance
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()

        if user_input is not None:
            self._globals = dict(user_input)
            self._devices: list[dict[str, Any]] = []
            return await self.async_step_device()
        return self.async_show_form(step_id="user", data_schema=MINIMAL_SCHEMA)

    async def async_step_device(self, user_input: dict[str, Any] | None = None):
        """Add a managed load. Required as part of initial setup (not deferred to options)."""
        if user_input is not None:
            self._devices.append(dict(user_input))
            return await self.async_step_add_another()
        return self.async_show_form(step_id="device", data_schema=DEVICE_SCHEMA)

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
        return self.async_create_entry(title=self._globals.get(CONF_NAME, "Load Manager"), data=data)

    # NOTE: HA has no variable-length repeating group inside one voluptuous
    # form; devices are added in immediate follow-up steps of the SAME initial
    # setup flow, before the entry is saved. At least one device is required.

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None):
        entry = self._get_reconfigure_entry()
        if user_input is not None:
            return self.async_update_reload_and_abort(entry, data={**entry.data, **user_input})
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(MINIMAL_SCHEMA, entry.data),
        )

    @staticmethod
    def async_get_options_flow(config_entry):
        return LoadManagerOptionsFlow()


class LoadManagerOptionsFlow(config_entries.OptionsFlow):
    """Dedicated settings menu for everything beyond the essentials."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None):
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        current = {**self.config_entry.data, **self.config_entry.options}
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(ADVANCED_SCHEMA, current),
        )
