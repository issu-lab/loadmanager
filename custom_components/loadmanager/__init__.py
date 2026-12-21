"""Native Home Assistant Load Manager integration (pre-release).

No AppDaemon. No MQTT. Pure HA core APIs.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_CEILING
from pathlib import Path

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import HomeAssistant, callback
from homeassistant.components import persistent_notification
from homeassistant.helpers.event import async_track_state_change_event, async_track_state_report_event

from homeassistant.helpers import config_validation as cv
from homeassistant.loader import async_get_integration
from homeassistant.setup import async_when_setup

from .const import DOMAIN, PLATFORMS
from .controller import LoadManagerController
from .validation import hysteresis, invalid_settings

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

type LoadManagerConfigEntry = ConfigEntry[LoadManagerController]


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Register the optional dashboard module once, outside entry reloads."""
    async_when_setup(hass, "frontend", _async_register_card)
    return True


async def _async_register_card(hass: HomeAssistant, _component: str) -> None:
    """Expose just the bundled module. Headless systems need no frontend."""
    from homeassistant.components.frontend import add_extra_js_url
    from homeassistant.components.http import StaticPathConfig

    version = (await async_get_integration(hass, DOMAIN)).version
    url = f"/loadmanager/loadmanager-card-{version}.js"
    path = Path(__file__).with_name("loadmanager-card.js")
    await hass.http.async_register_static_paths([StaticPathConfig(url, str(path), True)])
    add_extra_js_url(hass, url)


async def async_setup_entry(hass: HomeAssistant, entry: LoadManagerConfigEntry) -> bool:
    """Set up one Load Manager instance from a config entry."""
    config = {**entry.data, **entry.options}
    controller = LoadManagerController(hass, entry.entry_id, config)
    entry.runtime_data = controller

    await controller.async_prepare()

    @callback
    def report(event):
        state = event.data.get("new_state")
        if state is not None:
            controller.record_report(state, event.data.get("last_reported", state.last_updated))

    try:
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
        if not controller.config_errors:
            for track in (async_track_state_change_event, async_track_state_report_event):
                entry.async_on_unload(track(hass, [controller.power_sensor], report))
        await controller.async_start()
        entry.async_on_unload(hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, controller.async_shutdown))
    except BaseException:
        await controller.async_stop()
        await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
        raise
    entry.async_on_unload(entry.add_update_listener(_async_reload_entry))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: LoadManagerConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        await entry.runtime_data.async_stop()
    return unload_ok


async def _async_reload_entry(hass: HomeAssistant, entry: LoadManagerConfigEntry) -> None:
    """Reload entry when options change."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Keep per-layer overrides and migrate minutes exactly once."""
    if entry.version > 3:
        return False
    if entry.version == 3 and entry.minor_version >= 3:
        return True

    from .config_flow import ordered_loads

    data, options = dict(entry.data), dict(entry.options)
    for values in (data, options):
        values.pop("cycle_protection", None)
        if entry.version == 1 and "devices" in values and "devices" not in invalid_settings(values):
            values["devices"] = ordered_loads(values["devices"])
        if "delay_restore_minutes" in values:
            minutes = values.pop("delay_restore_minutes")
            try:
                seconds = Decimal(str(minutes)) * 60
                if not seconds.is_finite() or abs(seconds) > 10**15:
                    raise ValueError
                # Never shorten a legacy fractional delay.
                values.setdefault("delay_restore_seconds", int(seconds.to_integral_value(rounding=ROUND_CEILING)))
            except (InvalidOperation, ValueError):
                # Require an explicit replacement in seconds before starting.
                values.setdefault("delay_restore_seconds", None)
    config = {**data, **options}
    corrected = (config.get("hysteresis") if "contracted_power" in invalid_settings(config)
                 else hysteresis(config))
    if "hysteresis" in config and corrected != config["hysteresis"]:
        layer = options if "hysteresis" in options else data
        layer["hysteresis"] = corrected
        message = (f"Isteresi corretta a {corrected:g} W per rispettare il limite del 10%."
                   if hass.config.language == "it" else
                   f"Hysteresis reset to {corrected:g} W to respect the 10% limit.")
        persistent_notification.async_create(hass, message, "loadManager", f"loadmanager_{entry.entry_id}_hysteresis")
    hass.config_entries.async_update_entry(entry, data=data, options=options, version=3, minor_version=3)
    return True
