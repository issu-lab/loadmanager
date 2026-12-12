"""Native Home Assistant Load Manager integration (pre-release).

No AppDaemon. No MQTT. Pure HA core APIs.
"""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv

from .const import DOMAIN, PLATFORMS
from .controller import LoadManagerController

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

type LoadManagerConfigEntry = ConfigEntry[LoadManagerController]


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Register integration-wide pieces (none needed yet)."""
    return True


async def async_setup_entry(hass: HomeAssistant, entry: LoadManagerConfigEntry) -> bool:
    """Set up one Load Manager instance from a config entry."""
    config = {**entry.data, **entry.options}
    controller = LoadManagerController(hass, entry.entry_id, config)
    entry.runtime_data = controller

    await controller.async_start()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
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
    """Adopt ascending consecutive order once, retaining settings and identities."""
    if entry.version > 2:
        return False
    if entry.version == 1:
        from .config_flow import ordered_loads
        data, options = dict(entry.data), dict(entry.options)
        for values in (data, options):
            if "devices" in values:
                values["devices"] = ordered_loads(values["devices"])
        hass.config_entries.async_update_entry(entry, data=data, options=options, version=2)
    return True
