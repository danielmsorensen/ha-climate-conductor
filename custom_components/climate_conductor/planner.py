"""
Pure rule planner: layered rules -> desired value per room.

Mirrors the ha-blueprints climate_engine `plan` template. No Home Assistant
state access here, so it can be unit tested directly.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

from homeassistant.util import slugify

if TYPE_CHECKING:
    from collections.abc import Mapping

DAY = 1440

type Value = float | Literal["off"]
type Occupancy = Literal["required", "hold", "always"]
type Reason = Literal["window", "preheat", "hold", "away", "return", "none"]


@dataclass(frozen=True)
class Rule:
    """One evaluated rule."""

    entity_id: str
    name: str
    active: bool
    profile: str
    priority: int
    start: int  # minute of day
    end: int  # minute of day; start == end means all day
    preheat: bool
    occupancy: Occupancy


@dataclass(frozen=True)
class RoomReading:
    """What a room's thermostat reports."""

    current: float | None
    rate: float | None  # °C/min, None = unknown


@dataclass(frozen=True)
class PlanInput:
    """Everything the planner needs."""

    now: int  # minute of day
    rules: list[Rule]
    rows: dict[str, dict[str, float | None]]  # slug(profile) -> {room: cell}
    rooms: list[str]
    readings: dict[str, RoomReading]
    occupied: bool
    away_in: int | None  # minutes until the return, None if unknown
    cap: float
    margin: float
    fallback_rate: float  # min/°C
    hold: int
    away: bool = False  # nobody home and Away on: only preheat for the return
    return_in: int | None = None  # minutes left acting occupied after a return
    # (room, rule) -> minutes left to its target when it started preheating; it
    # keeps preheating while the target is no further away than that.
    latched: Mapping[tuple[str, str], int] = field(default_factory=dict)


@dataclass(frozen=True)
class RoomPlan:
    """Decision for one room."""

    value: Value
    rule: str | None
    reason: Reason
    until: int | None = None  # preheat/away: minutes to the target


@dataclass(frozen=True)
class Plan:
    """Planner output."""

    rooms: dict[str, RoomPlan]
    active: list[str]
    errors: list[str]
    next_change: int | None  # minutes from now


def in_window(m: int, start: int, end: int) -> bool:
    """Return whether minute m is inside [start, end), wrapping midnight."""
    if start == end:
        return True
    if start < end:
        return start <= m < end
    return m >= start or m < end


def _lead(inp: PlanInput, room: str, val: Value) -> float:
    """Minutes a room needs to reach val."""
    if val == "off":
        return 0
    reading = inp.readings.get(room)
    if reading is None or reading.current is None:
        return inp.cap
    rate = (
        reading.rate
        if reading.rate is not None and reading.rate > 0.001  # noqa: PLR2004
        else 1 / inp.fallback_rate
    )
    return min(inp.cap, max(0, (val - reading.current) / rate * inp.margin))


def plan(inp: PlanInput) -> Plan:  # noqa: PLR0912, PLR0915
    """Compute the desired value of every room."""
    now = inp.now
    away = inp.away
    away_in = inp.away_in if away and inp.away_in and inp.away_in > 0 else None
    returning = inp.return_in is not None and inp.return_in > 0 and not away
    occupied = inp.occupied or returning
    at = (now + (away_in or 0)) % DAY
    chosen: dict[str, RoomPlan] = {}
    active: list[str] = []
    errors: list[str] = []
    candidates: list[float] = []

    for r in sorted(inp.rules, key=lambda r: (r.priority, r.entity_id)):
        row = inp.rows.get(slugify(r.profile))
        if not isinstance(row, dict):
            errors.append(f'{r.name}: no matrix row "{r.profile}"')
            continue
        if not r.active:
            continue
        inwin = in_window(now, r.start, r.end)
        at_in = in_window(at, r.start, r.end)
        until_start = (r.start - now) % DAY
        since = (now - r.start) % DAY
        always = r.occupancy == "always"
        held = r.occupancy == "hold" and not away
        hold_on = held and since < inp.hold
        on_now = not away and inwin and (always or occupied or hold_on)
        may_pre = not away and r.preheat and not inwin and (always or occupied or held)
        away_pre = away_in is not None and at_in

        used = False
        for room, cell in row.items():
            if cell is None or room not in inp.rooms:
                continue
            val: Value = "off" if cell <= 0 else float(cell)
            lead = _lead(inp, room, val)
            # Once preheating, keep going: lead shrinks as the room warms.
            limit = inp.latched.get((room, r.name))
            if may_pre and until_start > lead:
                candidates.append(until_start - lead)
            if away_pre and away_in is not None and away_in > lead:
                candidates.append(away_in - lead)
            reason: Reason | None = None
            if on_now:
                if always or inp.occupied:
                    reason = "window"
                else:
                    reason = "hold" if hold_on else "return"
            elif may_pre and (
                until_start <= lead or (limit is not None and until_start <= limit)
            ):
                reason = "preheat"
            elif (
                away_pre
                and away_in is not None
                and (away_in <= lead or (limit is not None and away_in <= limit))
            ):
                reason = "away"
            if reason is not None:
                until = {"preheat": until_start, "away": away_in}.get(reason)
                chosen[room] = RoomPlan(val, r.name, reason, until)
                used = True

        if r.start != r.end:
            candidates.append(until_start)
            candidates.append((r.end - now) % DAY)
        if on_now and hold_on and not occupied:
            candidates.append(inp.hold - since)
        if used:
            active.append(r.name)

    if away_in is not None:
        candidates.append(away_in)
    if returning and inp.return_in is not None:
        candidates.append(inp.return_in)

    rooms = {
        room: chosen.get(room, RoomPlan("off", None, "none")) for room in inp.rooms
    }
    positive = [c for c in candidates if c > 0]
    next_change = math.ceil(min(positive)) if positive else None
    return Plan(rooms, list(reversed(active)), errors, next_change)
