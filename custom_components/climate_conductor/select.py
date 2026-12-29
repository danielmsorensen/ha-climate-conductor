"""Mode select."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.components.select import SelectEntity
from homeassistant.helpers.restore_state import RestoreEntity

from .const import MODE_ACTIVE, MODES
from .entity import ConductorEntity

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from . import ConductorEntry
    from .coordinator import Conductor


async def async_setup_entry(
    _hass: HomeAssistant,
    entry: ConductorEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the mode select."""
    conductor = entry.runtime_data
    async_add_entities(
        [
            ModeSelect(conductor, "mode"),
            DaySelect(conductor, "today", 0),
            DaySelect(conductor, "tomorrow", 1),
        ]
    )


class DaySelect(ConductorEntity, SelectEntity):
    """Today's or tomorrow's day type; a pick sticks for that day."""

    def __init__(self, conductor: Conductor, key: str, offset: int) -> None:
        """Bind to day offset 0 (today) or 1 (tomorrow)."""
        super().__init__(conductor, key)
        self._offset = offset
        self._attr_options = conductor.days.options

    @property
    def current_option(self) -> str | None:
        """Current day type."""
        days = self.conductor.days
        return days.tomorrow if self._offset else days.today

    async def async_select_option(self, option: str) -> None:
        """Pick a day type by hand."""
        self.conductor.days.pick(self._offset, option)


class ModeSelect(ConductorEntity, SelectEntity, RestoreEntity):
    """Off / Watch / Active."""

    _attr_options = MODES

    @property
    def current_option(self) -> str:
        """Current mode."""
        return self.conductor.mode

    async def async_added_to_hass(self) -> None:
        """Restore the last mode."""
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None and last.state in MODES:
            self.conductor.mode = last.state

    async def async_select_option(self, option: str) -> None:
        """Switch mode; going Active resends everything."""
        self.conductor.mode = option
        self.async_write_ha_state()
        await self.conductor.async_refresh(resend=option == MODE_ACTIVE)
