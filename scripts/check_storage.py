"""Smoke-test the Store write hook with a real, temporary Home Assistant directory."""

import asyncio
from tempfile import TemporaryDirectory

from homeassistant.core import HomeAssistant

from custom_components.loadmanager.controller import LoadManagerController


async def check():
    with TemporaryDirectory() as root:
        hass = HomeAssistant(root)
        config = {"power_sensor": "sensor.test", "devices": []}
        first = LoadManagerController(hass, "test", config)
        await first.async_prepare()
        await first.async_set_aggressive(True)
        assert not first.storage_error and first._store.written
        await first.async_stop()
        second = LoadManagerController(hass, "test", config)
        await second.async_prepare()
        assert not second.storage_locked and second.aggressive and not second.is_active
        await second.async_stop()


if __name__ == "__main__":
    asyncio.run(check())
