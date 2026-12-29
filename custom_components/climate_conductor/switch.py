"""Away switch."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import STATE_ON
from homeassistant.helpers.restore_state import RestoreEntity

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
    """Add the Away switch."""
    async_add_entities([AwaySwitch(entry.runtime_data, "away")])


class AwaySwitch(ConductorEntity, SwitchEntity, RestoreEntity):
    """While on and nobody is home, only preheat for the Away until time."""

    @property
    def is_on(self) -> bool:
        """Whether Away is on."""
        return self.conductor.away_on

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Whether Away applies now and any return hold."""
        until = self.conductor.return_until
        return {
            "away": self.conductor.away,
            "return_hold_until": until.isoformat() if until else None,
        }

    async def async_added_to_hass(self) -> None:
        """Restore the last state."""
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None:
            self.conductor.away_on = last.state == STATE_ON

    async def async_turn_on(self, **_kwargs: Any) -> None:
        """Turn Away on."""
        await self.conductor.async_set_away(True)  # noqa: FBT003

    async def async_turn_off(self, **_kwargs: Any) -> None:
        """Turn Away off."""
        await self.conductor.async_set_away(False)  # noqa: FBT003
