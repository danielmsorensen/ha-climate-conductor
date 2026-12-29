"""Diagnostics for Climate Conductor."""

from __future__ import annotations

from dataclasses import asdict
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from . import ConductorEntry


async def async_get_config_entry_diagnostics(
    _hass: HomeAssistant, entry: ConductorEntry
) -> dict[str, Any]:
    """Return the System's settings, rooms and last decision."""
    conductor = entry.runtime_data
    plan = conductor.plan
    return {
        "mode": conductor.mode,
        "options": dict(entry.options),
        "rooms": conductor.rooms,
        "occupied": conductor.occupied,
        "away_on": conductor.away_on,
        "away": conductor.away,
        "away_until": conductor.away_until.isoformat()
        if conductor.away_until
        else None,
        "return_until": conductor.return_until.isoformat()
        if conductor.return_until
        else None,
        "days": {"today": conductor.days.today, "tomorrow": conductor.days.tomorrow},
        "cap": conductor.cap,
        "plan": {
            "rooms": {room: asdict(p) for room, p in plan.rooms.items()},
            "active": plan.active,
            "next_change": plan.next_change,
        }
        if plan
        else None,
        "readings": {room: asdict(r) for room, r in conductor.readings.items()},
        "errors": conductor.errors,
    }
