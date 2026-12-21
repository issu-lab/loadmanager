"""Shared entity base."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DOMAIN


class LoadManagerEntity(Entity):
    """Base entity attached to the per-instance device."""

    _attr_has_entity_name = True

    def __init__(self, controller, key: str, name: str) -> None:
        self._controller = controller
        self._attr_unique_id = f"{controller.entry_id}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, controller.entry_id)},
            name="loadManager",  # application identity
            model="loadManager",
        )

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self._controller.add_update_listener(self.async_write_ha_state))
