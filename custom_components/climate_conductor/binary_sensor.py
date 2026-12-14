"""Occupied binary sensor."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)

from .entity import ConductorEntity

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from . import ConductorEntry


async def async_setup_entry(
    _hass: HomeAssistant,
    entry: ConductorEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the occupied sensor."""
    async_add_entities([Occupied(entry.runtime_data, "occupied")])


class Occupied(ConductorEntity, BinarySensorEntity):
    """Whether the house counts as occupied."""

    _attr_device_class = BinarySensorDeviceClass.OCCUPANCY

    @property
    def is_on(self) -> bool | None:
        """Occupancy at the last evaluation."""
        return self.conductor.occupied
