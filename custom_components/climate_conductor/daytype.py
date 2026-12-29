"""Day types: which kind of day a date is. No Home Assistant imports."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
DEFAULT_TYPES = ("Workday", "WFH", "Weekend", "Holiday")
MAX_RANGE = 366  # days


@dataclass(frozen=True)
class DayConfig:
    """Day type names and weekday defaults."""

    types: tuple[str, ...] = DEFAULT_TYPES
    workday: str = "Workday"
    wfh: str = "WFH"
    weekend: str = "Weekend"
    wfh_days: frozenset[str] = field(default_factory=lambda: frozenset({"tue", "fri"}))
    weekend_days: frozenset[str] = field(
        default_factory=lambda: frozenset({"sat", "sun"})
    )

    @property
    def options(self) -> list[str]:
        """Types, plus any default not listed."""
        extra = [
            t for t in (self.workday, self.wfh, self.weekend) if t not in self.types
        ]
        return list(dict.fromkeys([*self.types, *extra]))

    def match(self, title: str) -> str | None:
        """Return the type a title names (any case), else None."""
        key = title.strip().lower()
        return next((t for t in self.options if t.lower() == key), None)


@dataclass(frozen=True)
class DayEvent:
    """A calendar event: title and span (all-day = local midnights)."""

    summary: str
    start: datetime
    end: datetime


def resolve(day: date, events: Iterable[DayEvent], cfg: DayConfig) -> str:
    """Shortest event titled with a type covering the day wins; else weekday."""
    best: tuple[timedelta, str] | None = None
    for e in events:
        begin = datetime(day.year, day.month, day.day, tzinfo=e.start.tzinfo)
        noon = begin + timedelta(hours=12)
        # Counts for the day it starts on and any day whose noon it covers,
        # so an evening event running past midnight stays on its own day.
        starts_today = begin <= e.start < begin + timedelta(days=1)
        if not (starts_today or e.start <= noon < e.end):
            continue
        kind = cfg.match(e.summary)
        if kind is not None and (best is None or e.end - e.start < best[0]):
            best = (e.end - e.start, kind)
    if best is not None:
        return best[1]
    weekday = WEEKDAYS[day.weekday()]
    if weekday in cfg.wfh_days:
        return cfg.wfh
    if weekday in cfg.weekend_days:
        return cfg.weekend
    return cfg.workday


def day_range(first: date, last: date | None) -> list[date]:
    """Return first..last inclusive (last None = first only)."""
    last = last or first
    if last < first:
        msg = "last day is before first day"
        raise ValueError(msg)
    count = (last - first).days + 1
    if count > MAX_RANGE:
        msg = f"more than {MAX_RANGE} days"
        raise ValueError(msg)
    return [first + timedelta(days=i) for i in range(count)]
