"""Native event platform for shed/restoration events."""

from __future__ import annotations

from homeassistant.components.event import EventEntity

from .entity import LoadManagerEntity

EVENT_SHED = "shed"
EVENT_RESTORED = "restored"


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    entity = LoadManagerEvent(entry.runtime_data)
    async_add_entities([entity])


class LoadManagerEvent(LoadManagerEntity, EventEntity):
    """Fires native HA events instead of MQTT `registro_eventi`."""

    _attr_event_types = [EVENT_SHED, EVENT_RESTORED, "external"]

    def __init__(self, controller) -> None:
        super().__init__(controller, "events", "Eventi Carichi")
        self._controller = controller
        self._latest = controller.event_log.events[0] if controller.event_log.events else None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self._controller.add_update_listener(self._on_update))

    def _on_update(self) -> None:
        # Several outstanding requests can receive feedback on the same tick.
        fresh = []
        for event in self._controller.event_log.events:
            if event is self._latest:
                break
            fresh.append(event)
        for event in reversed(fresh):
            self._publish(event)
            self._latest = event

    def _publish(self, latest) -> None:
        event_type = EVENT_SHED if latest.type == "DISTACCO" else EVENT_RESTORED
        if latest.type == "EXTERNAL":
            event_type = "external"
        self._trigger_event(
            event_type,
            {
                "device": latest.device,
                "priority": latest.priority,
                "power": latest.power,
                "reason": latest.reason,
            },
        )
        self.async_write_ha_state()
