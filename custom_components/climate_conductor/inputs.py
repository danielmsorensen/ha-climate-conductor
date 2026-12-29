"""Read planner inputs from Home Assistant."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import Context
from homeassistant.helpers import entity_registry as er

from .const import LOGGER
from .planner import RoomReading, Rule

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

OCCUPANCY_MODES = ("required", "hold", "always")


def parse_hhmm(value: str) -> int:
    """Return minutes of day for "HH:MM[:SS]"."""
    return int(value[:2]) * 60 + int(value[3:5])


def _float(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        return float(value)
    except TypeError, ValueError:
        return None


def _rule(entity_id: str, resp: Mapping[str, Any]) -> Rule:
    occupancy = resp.get("occupancy", "required")
    return Rule(
        entity_id=entity_id,
        name=str(resp.get("name") or entity_id),
        active=bool(resp["active"]),
        profile=str(resp.get("profile") or ""),
        priority=int(resp.get("priority", 50)),
        start=parse_hhmm(str(resp.get("from", "00:00:00"))),
        end=parse_hhmm(str(resp.get("to", "00:00:00"))),
        preheat=bool(resp.get("preheat", False)),
        occupancy=occupancy if occupancy in OCCUPANCY_MODES else "required",
    )


async def collect_script_rules(
    hass: HomeAssistant, label_id: str
) -> tuple[list[Rule], list[str]]:
    """Run every script with the label; return its rules and errors."""
    entries = er.async_entries_for_label(er.async_get(hass), label_id)
    scripts = sorted(e.entity_id for e in entries if e.domain == "script")
    rules: list[Rule] = []
    errors: list[str] = []
    for entity_id in scripts:
        try:
            resp = await hass.services.async_call(
                "script",
                entity_id.removeprefix("script."),
                blocking=True,
                return_response=True,
                context=Context(),
            )
            if not isinstance(resp, Mapping) or "active" not in resp:
                msg = "no rule response"
                raise TypeError(msg)  # noqa: TRY301
            rules.append(_rule(entity_id, resp))
        except Exception:  # noqa: BLE001
            LOGGER.debug("Rule script %s failed", entity_id, exc_info=True)
            errors.append(f"{entity_id}: not a climate rule script")
    return rules, errors


def read_rows(
    hass: HomeAssistant, matrix_entity_id: str
) -> tuple[dict[str, dict[str, float | None]], list[str]] | None:
    """Return (rows, columns) of a matrix, or None if it has no data."""
    state = hass.states.get(matrix_entity_id)
    if state is None:
        return None
    data = state.attributes.get("data")
    if not isinstance(data, Mapping):
        return None
    rows = {
        str(key): {str(col): _float(v) for col, v in row.items()}
        for key, row in data.items()
        if isinstance(row, Mapping)
    }
    columns = [str(c) for c in state.attributes.get("columns") or []]
    return rows, columns


def read_room(hass: HomeAssistant, climates: list[str]) -> RoomReading:
    """Return the first climate's temperature and learned heating rate."""
    state = hass.states.get(climates[0]) if climates else None
    if state is None:
        return RoomReading(None, None)
    return RoomReading(
        _float(state.attributes.get("current_temperature")),
        _float(state.attributes.get("heating_power")),
    )


def drifted(hass: HomeAssistant, climates: list[str], value: float | str) -> bool:
    """Return whether a thermostat no longer shows what was sent, unless a user changed it."""
    for entity_id in climates:
        state = hass.states.get(entity_id)
        if (
            state is None
            or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN)
            or state.context.user_id
        ):
            continue
        if value == "off":
            if state.state != "off":
                return True
            continue
        if state.state != "heat":
            return True
        target = _float(state.attributes.get("temperature"))
        if target is not None and abs(target - float(value)) > 0.05:  # noqa: PLR2004
            return True
    return False


def is_flaky(hass: HomeAssistant, climates: list[str]) -> bool:
    """Return whether any climate is unavailable or degraded."""
    for entity_id in climates:
        state = hass.states.get(entity_id)
        if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return True
        if state.attributes.get("degraded_mode") is True:
            return True
    return False
