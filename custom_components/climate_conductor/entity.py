"""Base entities for Climate Conductor."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DOMAIN

if TYPE_CHECKING:
    from .coordinator import Conductor


class ConductorEntity(Entity):
    """Entity of a System, updated after each evaluation."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, conductor: Conductor, key: str) -> None:
        """Attach to the System's device."""
        self.conductor = conductor
        entry_id = conductor.entry.entry_id
        self._attr_translation_key = key
        self._attr_unique_id = f"{entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry_id)}, name=conductor.name
        )

    async def async_added_to_hass(self) -> None:
        """Refresh state after every evaluation."""
        await super().async_added_to_hass()
        self.async_on_remove(self.conductor.add_listener(self.async_write_ha_state))


class RoomEntity(ConductorEntity):
    """Entity of one room, on the room's own device."""

    def __init__(self, conductor: Conductor, key: str, room: str, title: str) -> None:
        """Attach to the room's device."""
        super().__init__(conductor, key)
        self.room = room
        entry_id = conductor.entry.entry_id
        self._attr_unique_id = f"{entry_id}_{room}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{entry_id}_{room}")},
            name=title,
            via_device_id=conductor.device_id,
        )
