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

    _attr_event_types = [EVENT_SHED, EVENT_RESTORED]

    def __init__(self, controller) -> None:
        super().__init__(controller, "events", "Eventi Carichi")
        self._controller = controller
        self._last_count = len(controller.event_log.events)
        latest = controller.event_log.events[0] if controller.event_log.events else None
        self._last_signature = (latest.type, latest.device, latest.timestamp) if latest else None
        controller.add_update_listener(self._on_update)

    def _on_update(self) -> None:
        events = self._controller.event_log.events
        if not events:
            return
        latest = events[0]
        signature = (latest.type, latest.device, latest.timestamp)
        if signature == self._last_signature:
            return
        self._last_signature = signature
        event_type = EVENT_SHED if latest.type == "DISTACCO" else EVENT_RESTORED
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
