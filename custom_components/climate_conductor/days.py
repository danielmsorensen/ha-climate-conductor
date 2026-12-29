"""Keeps a System's Today / Tomorrow day types up to date."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.const import STATE_HOME
from homeassistant.core import CALLBACK_TYPE, Event, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.event import (
    EventStateChangedData,
    async_track_state_change_event,
    async_track_time_change,
)
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    CONF_DAY_CALENDAR,
    CONF_DAY_TYPES,
    CONF_DAY_WEEKEND,
    CONF_DAY_WFH,
    CONF_DAY_WORKDAY,
    CONF_STILL_HOME,
    CONF_STILL_HOME_TIME,
    CONF_WEEKEND_DAYS,
    CONF_WFH_DAYS,
    DEFAULT_STILL_HOME_TIME,
    DOMAIN,
    LOGGER,
    STORAGE_VERSION,
)
from .daytype import DayConfig, DayEvent, day_range, resolve

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant

HOURLY_MINUTE = 7  # re-read the calendar every hour at :07
CALENDAR_TIMEOUT = 15  # seconds


def day_config(options: Mapping[str, Any]) -> DayConfig:
    """Build the day config from a System's options."""
    base = DayConfig()
    return DayConfig(
        types=tuple(options.get(CONF_DAY_TYPES) or base.types),
        workday=options.get(CONF_DAY_WORKDAY) or base.workday,
        wfh=options.get(CONF_DAY_WFH) or base.wfh,
        weekend=options.get(CONF_DAY_WEEKEND) or base.weekend,
        wfh_days=frozenset(options.get(CONF_WFH_DAYS, base.wfh_days)),
        weekend_days=frozenset(options.get(CONF_WEEKEND_DAYS, base.weekend_days)),
    )


def _when(value: str) -> datetime | None:
    """Parse an event bound: a date (local midnight) or a datetime."""
    if parsed := dt_util.parse_datetime(value):
        return dt_util.as_local(parsed)
    if day := dt_util.parse_date(value):
        return dt_util.start_of_local_day(day)
    return None


class DayKeeper:
    """Today / Tomorrow: picks (by hand or action) win, then calendar, then weekday."""

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, on_change: Callable[[], None]
    ) -> None:
        """Read the day options."""
        self.hass = hass
        self.cfg = day_config(entry.options)
        self.calendar: str | None = entry.options.get(CONF_DAY_CALENDAR)
        self.people: list[str] = list(entry.options.get(CONF_STILL_HOME) or [])
        self.check_time: str = (
            entry.options.get(CONF_STILL_HOME_TIME) or DEFAULT_STILL_HOME_TIME
        )
        self.today: str | None = None
        self.tomorrow: str | None = None
        self._picks: dict[str, str] = {}  # ISO date -> type, sticks for that day
        self._found: dict[str, str] = {}  # ISO date -> type from calendar/weekday
        self._on_change = on_change
        self._entry = entry
        self._stopped = False
        self._lock = asyncio.Lock()  # one calendar read at a time, in order
        self._unsubs: list[CALLBACK_TYPE] = []
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}.days"
        )

    @property
    def options(self) -> list[str]:
        """Selectable day types."""
        return self.cfg.options

    async def async_start(self) -> None:
        """Load picks, subscribe and work out the days."""
        stored = await self._store.async_load() or {}
        # Re-match saved values: the day types may have changed since.
        self._picks = self._matched(stored.get("picks", {}))
        self._found = self._matched(stored.get("found", {}))
        hass = self.hass
        self._unsubs.append(
            async_track_time_change(hass, self._on_midnight, hour=0, minute=0, second=0)
        )
        self._unsubs.append(
            async_track_time_change(
                hass, self._on_hourly, minute=HOURLY_MINUTE, second=0
            )
        )
        if self.people:
            h, m, s = (int(x) for x in (self.check_time + ":0:0").split(":")[:3])
            self._unsubs.append(
                async_track_time_change(
                    hass, self._on_check_time, hour=h, minute=m, second=s
                )
            )
        if self.calendar:
            self._unsubs.append(
                async_track_state_change_event(hass, [self.calendar], self._on_calendar)
            )
        await self.async_update()

    def _matched(self, saved: dict[str, str]) -> dict[str, str]:
        return {k: kind for k, v in saved.items() if (kind := self.cfg.match(v))}

    async def async_stop(self) -> None:
        """Unsubscribe and save now (a reload loads straight away)."""
        self._stopped = True
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        await self._store.async_save(self._data())

    def _spawn(self) -> None:
        if not self._stopped:
            self._entry.async_create_background_task(
                self.hass, self.async_update(), f"{DOMAIN} day types"
            )

    @callback
    def _on_midnight(self, _now: datetime) -> None:
        self._spawn()

    @callback
    def _on_hourly(self, _now: datetime) -> None:
        if dt_util.now().hour:  # midnight run covers 00:07 too
            self._spawn()

    @callback
    def _on_calendar(self, event: Event[EventStateChangedData]) -> None:
        old, new = event.data["old_state"], event.data["new_state"]
        if old is None or new is None or old.state != new.state:
            self._spawn()

    @callback
    def _on_check_time(self, _now: datetime) -> None:
        home = any(
            (s := self.hass.states.get(p)) is not None and s.state == STATE_HOME
            for p in self.people
        )
        today = dt_util.now().date().isoformat()
        if home and self.today == self.cfg.workday and today not in self._picks:
            self._pick_days([dt_util.now().date()], self.cfg.wfh)

    async def async_update(self) -> None:
        """Re-read the calendar for today and tomorrow, then apply."""
        async with self._lock:
            if self._stopped:
                return
            today = dt_util.now().date()
            days = [today, today + timedelta(days=1)]
            events = await self._events(days[0], days[-1] + timedelta(days=1))
            if self._stopped:
                return
            self._resolve(days, events)

    def _resolve(self, days: list[date], events: list[DayEvent] | None) -> None:
        for day in days:
            key = day.isoformat()
            if events is not None or key not in self._found:
                self._found[key] = resolve(day, events or [], self.cfg)
        self._apply()

    async def _events(self, first: date, end: date) -> list[DayEvent] | None:
        """Return the calendar's events in [first, end), or None on failure."""
        if not self.calendar:
            return []
        try:
            async with asyncio.timeout(CALENDAR_TIMEOUT):
                resp = await self.hass.services.async_call(
                    "calendar",
                    "get_events",
                    {
                        "entity_id": self.calendar,
                        "start_date_time": dt_util.start_of_local_day(first),
                        "end_date_time": dt_util.start_of_local_day(end),
                    },
                    blocking=True,
                    return_response=True,
                )
            raw = (resp or {}).get(self.calendar, {}).get("events", [])
        except Exception:  # noqa: BLE001
            LOGGER.debug("Day calendar %s unreadable", self.calendar, exc_info=True)
            return None
        events = []
        for e in raw:
            start, end_ = _when(str(e.get("start"))), _when(str(e.get("end")))
            if start and end_:
                events.append(DayEvent(str(e.get("summary") or ""), start, end_))
        return events

    def _apply(self) -> None:
        today = dt_util.now().date()
        keep = {today.isoformat(), (today + timedelta(days=1)).isoformat()}
        self._picks = {k: v for k, v in self._picks.items() if k >= min(keep)}
        self._found = {k: v for k, v in self._found.items() if k in keep}
        values = [self._picks.get(day) or self._found.get(day) for day in sorted(keep)]
        changed = values != [self.today, self.tomorrow]
        self.today, self.tomorrow = values
        self._store.async_delay_save(self._data, 1)
        if changed:
            self._on_change()

    def _data(self) -> dict[str, Any]:
        return {"picks": self._picks, "found": self._found}

    def _pick_days(self, days: list[date], kind: str) -> None:
        for day in days:
            self._picks[day.isoformat()] = kind
        self._apply()

    def _kind(self, value: str) -> str:
        kind = self.cfg.match(value)
        if kind is None:
            msg = f"Unknown day type {value!r}; use one of {', '.join(self.options)}"
            raise ServiceValidationError(msg)
        return kind

    def pick(self, offset: int, value: str) -> None:
        """Pick today (0) or tomorrow (1) by hand; sticks for that day."""
        today = dt_util.now().date()
        self._pick_days([today + timedelta(days=offset)], self._kind(value))

    async def async_set(
        self, value: str, first: date | None, last: date | None
    ) -> None:
        """Set a range of days: a calendar event if there is a calendar, else picks."""
        kind = self._kind(value)
        today = dt_util.now().date()
        first = first or today
        try:
            days = day_range(first, last)
        except ValueError as err:
            raise ServiceValidationError(str(err)) from err
        soon = [d for d in days if 0 <= (d - today).days <= 1]
        if self.calendar:
            await self.hass.services.async_call(
                "calendar",
                "create_event",
                {
                    "entity_id": self.calendar,
                    "summary": kind,
                    "start_date": days[0],
                    "end_date": days[-1] + timedelta(days=1),
                },
                blocking=True,
            )
            self._pick_days(soon, kind)
        else:
            ahead = [d for d in days if d >= today]
            if not ahead:
                msg = "All those days are in the past"
                raise ServiceValidationError(msg)
            self._pick_days(ahead, kind)
