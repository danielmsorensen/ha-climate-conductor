"""Away-until datetime."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.components.datetime import DateTimeEntity
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.util import dt as dt_util

from .entity import ConductorEntity

if TYPE_CHECKING:
    from datetime import datetime

    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from . import ConductorEntry


async def async_setup_entry(
    _hass: HomeAssistant,
    entry: ConductorEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the away-until entity."""
    async_add_entities([AwayUntil(entry.runtime_data, "away_until")])


class AwayUntil(ConductorEntity, DateTimeEntity, RestoreEntity):
    """While nobody is home before this time, preheat for the return."""

    @property
    def native_value(self) -> datetime | None:
        """Away-until time."""
        return self.conductor.away_until

    async def async_added_to_hass(self) -> None:
        """Restore the last value."""
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None and (value := dt_util.parse_datetime(last.state)):
            self.conductor.away_until = value

    async def async_set_value(self, value: datetime) -> None:
        """Set away-until and re-evaluate."""
        self.conductor.away_until = value
        self.async_write_ha_state()
        await self.conductor.async_refresh()
