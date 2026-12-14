"""Active-rules and per-room desired sensors."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.sensor import SensorEntity

from .const import SUBENTRY_ROOM
from .entity import ConductorEntity, RoomEntity

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from . import ConductorEntry

MAX_STATE = 255


async def async_setup_entry(
    _hass: HomeAssistant,
    entry: ConductorEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the System and room sensors."""
    conductor = entry.runtime_data
    async_add_entities([ActiveRules(conductor, "active_rules")])
    for sub in entry.subentries.values():
        if sub.subentry_type != SUBENTRY_ROOM:
            continue
        async_add_entities(
            [DesiredTemperature(conductor, "desired", sub.data["area"], sub.title)],
            config_subentry_id=sub.subentry_id,
        )


class ActiveRules(ConductorEntity, SensorEntity):
    """Rules that set at least one room, highest priority first."""

    @property
    def native_value(self) -> str | None:
        """Comma-separated active rules."""
        plan = self.conductor.plan
        if plan is None:
            return None
        return (", ".join(plan.active) or "No active rules")[:MAX_STATE]

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Full rule list and errors."""
        plan = self.conductor.plan
        return {
            "rules": plan.active if plan else [],
            "errors": self.conductor.errors,
        }


class DesiredTemperature(RoomEntity, SensorEntity):
    """What the room should be at, and why."""

    @property
    def native_value(self) -> float | str | None:
        """Desired °C, or "off"."""
        plan = self.conductor.plan
        if plan is None or self.room not in plan.rooms:
            return None
        return plan.rooms[self.room].value

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Winning rule, reason, next change and learned rate."""
        plan = self.conductor.plan
        room_plan = plan.rooms.get(self.room) if plan else None
        reading = self.conductor.readings.get(self.room)
        at = self.conductor.next_change_at
        return {
            "rule": room_plan.rule if room_plan else None,
            "reason": room_plan.reason if room_plan else None,
            "next_change": at.isoformat() if at else None,
            "rate": reading.rate if reading else None,
        }
