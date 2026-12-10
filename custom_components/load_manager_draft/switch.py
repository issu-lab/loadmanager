"""Native switch platform (replaces MQTT `automazione carichi` switch)."""

from __future__ import annotations

from homeassistant.components.switch import SwitchEntity

from .entity import LoadManagerEntity


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    async_add_entities([
        LoadManagerAutomationSwitch(entry.runtime_data),
        LoadManagerAggressiveSwitch(entry.runtime_data),
    ])


class LoadManagerAutomationSwitch(LoadManagerEntity, SwitchEntity):
    """Enable / disable automatic load management."""

    _attr_icon = "mdi:power-settings"

    def __init__(self, controller) -> None:
        super().__init__(controller, "automation", "Automazione Carichi")

    @property
    def is_on(self) -> bool:
        return self._controller.is_active

    async def async_turn_on(self, **kwargs) -> None:
        await self._controller.async_set_active(True)

    async def async_turn_off(self, **kwargs) -> None:
        await self._controller.async_set_active(False)


class LoadManagerAggressiveSwitch(LoadManagerEntity, SwitchEntity):
    """Aggressive mode: shed earlier (lower thresholds + shorter timing),

    derived from the configured NORMAL values; restoration stays untouched.
    Has effect only while the automation master switch is ON.
    """

    _attr_icon = "mdi:flash-alert"

    def __init__(self, controller) -> None:
        super().__init__(controller, "aggressive", "Modalita Aggressiva")

    @property
    def is_on(self) -> bool:
        return self._controller.aggressive

    async def async_turn_on(self, **kwargs) -> None:
        await self._controller.async_set_aggressive(True)

    async def async_turn_off(self, **kwargs) -> None:
        await self._controller.async_set_aggressive(False)
