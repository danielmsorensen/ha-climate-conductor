"""Preheat cap number."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.components.number import NumberMode, RestoreNumber
from homeassistant.const import UnitOfTime

from .const import DEFAULT_CAP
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
    """Add the preheat cap."""
    async_add_entities([PreheatCap(entry.runtime_data, "preheat_cap")])


class PreheatCap(ConductorEntity, RestoreNumber):
    """The earliest a room may start before its rule."""

    _attr_native_min_value = 0
    _attr_native_max_value = 720
    _attr_native_step = 5
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES
    _attr_mode = NumberMode.BOX

    @property
    def native_value(self) -> float:
        """Cap in minutes."""
        return self.conductor.cap

    async def async_added_to_hass(self) -> None:
        """Restore the last cap."""
        await super().async_added_to_hass()
        last = await self.async_get_last_number_data()
        if last is not None and last.native_value is not None:
            self.conductor.cap = last.native_value
        else:
            self.conductor.cap = DEFAULT_CAP

    async def async_set_native_value(self, value: float) -> None:
        """Set the cap and re-evaluate."""
        self.conductor.cap = value
        self.async_write_ha_state()
        await self.conductor.async_refresh()
