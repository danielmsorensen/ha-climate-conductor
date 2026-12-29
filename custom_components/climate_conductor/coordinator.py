"""Evaluation loop: gather inputs, plan, report and (in Active) apply."""

from __future__ import annotations

import math
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.components import persistent_notification
from homeassistant.const import (
    CONF_NAME,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import CALLBACK_TYPE, Context, Event, callback
from homeassistant.helpers import condition
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.event import (
    EventStateChangedData,
    async_call_later,
    async_track_point_in_time,
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    CONF_AREA,
    CONF_AWAY_CALENDAR,
    CONF_CLIMATES,
    CONF_FALLBACK_RATE,
    CONF_HOLD,
    CONF_MARGIN,
    CONF_MATRIX,
    CONF_NOTIFY,
    CONF_OCCUPANCY,
    CONF_RETURN_HOLD,
    CONF_RULE_LABEL,
    CONF_WATCH,
    DEFAULT_CAP,
    DEFAULT_FALLBACK_RATE,
    DEFAULT_HOLD,
    DEFAULT_MARGIN,
    DEFAULT_RETURN_HOLD,
    DOMAIN,
    LOGGER,
    MODE_ACTIVE,
    MODE_OFF,
    MODE_WATCH,
    STORAGE_VERSION,
    SUBENTRY_ROOM,
)
from .days import DayKeeper
from .inputs import (
    collect_script_rules,
    drifted,
    is_flaky,
    read_room,
    read_rows,
)
from .planner import Plan, PlanInput, RoomPlan, RoomReading, Rule, Value, plan

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine

    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.condition import ConditionsChecker

TICK = timedelta(minutes=5)
COOLDOWN = 5  # seconds between event-driven evaluations
DRIFT_CHECK = 30  # seconds after a write to check it stuck
AWAY_SETTLE = 20  # seconds an away-until edit waits for the next field edit


class Conductor:
    """One System: evaluates rules and drives its rooms."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Read the System's options and rooms."""
        self.hass = hass
        self.entry = entry
        self.options = entry.options
        self.name: str = entry.options.get(CONF_NAME, entry.title)
        self.rooms: dict[str, list[str]] = {
            sub.data[CONF_AREA]: list(sub.data[CONF_CLIMATES])
            for sub in entry.subentries.values()
            if sub.subentry_type == SUBENTRY_ROOM
        }
        self.mode: str = MODE_WATCH
        self.device_id: str | None = None
        self.away_on = False
        self.away_until: datetime | None = None
        self.away = False  # effective: Away on (or calendar) and nobody home
        self.return_until: datetime | None = None
        self.return_at: datetime | None = None  # when Away expects someone back
        self.titles = {
            sub.data[CONF_AREA]: sub.title
            for sub in entry.subentries.values()
            if sub.subentry_type == SUBENTRY_ROOM
        }
        self._heating_note: str | None = None
        self._armed_until: datetime | None = None  # Away timer, kept over restarts
        self._user_touched: set[str] = set()
        self._started = False
        self._plan_at: datetime | None = None
        self._away_timer: CALLBACK_TYPE | None = None
        self._settle: CALLBACK_TYPE | None = None
        self.cap: float = DEFAULT_CAP
        self.plan: Plan | None = None
        self.occupied: bool | None = None
        self.errors: list[str] = []
        self.readings: dict[str, RoomReading] = {}
        self.next_change_at: datetime | None = None
        self.context = Context()
        self._listeners: list[Callable[[], None]] = []
        self._unsubs: list[CALLBACK_TYPE] = []
        self._timer: CALLBACK_TYPE | None = None
        self._checker: ConditionsChecker | None = None
        self._resend = False
        self._retry_flaky = False
        self._rules_stale = True
        self._rules: list[Rule] = []
        self._rule_errors: list[str] = []
        self._occupancy_error = False
        self._stopped = False
        self._sent: dict[str, Value] = {}
        self._flaky = True
        self._recovered: set[str] = set()
        self._drift_rooms: dict[str, Value] = {}
        self._drift_unsub: CALLBACK_TYPE | None = None
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}"
        )
        self.days = DayKeeper(hass, entry, self._on_day_change)
        self._debouncer = Debouncer(
            hass, LOGGER, cooldown=COOLDOWN, immediate=True, function=self._run
        )

    @property
    def notification_id(self) -> str:
        """Persistent notification used for errors."""
        return f"{DOMAIN}_{self.entry.entry_id}"

    def add_listener(self, cb: Callable[[], None]) -> Callable[[], None]:
        """Call cb after each evaluation; return a remover."""
        self._listeners.append(cb)
        return lambda: self._listeners.remove(cb)

    async def async_start(self) -> None:
        """Load state, build the occupancy check and subscribe."""
        stored = await self._store.async_load() or {}
        self._sent = stored.get("sent", {})
        self._flaky = stored.get("flaky", True)
        if until := stored.get("return_until"):
            self.return_until = dt_util.parse_datetime(until)
        if armed := stored.get("armed_until"):
            self._armed_until = dt_util.parse_datetime(armed)

        conditions = self.options.get(CONF_OCCUPANCY) or []
        occupancy_entities: set[str] = set()
        if conditions:
            try:
                conf = await condition.async_validate_conditions_config(
                    self.hass, conditions
                )
                self._checker = await condition.async_conditions_from_config(
                    self.hass, conf, LOGGER, f"{self.name} occupancy"
                )
                for cond in conf:
                    occupancy_entities |= condition.async_extract_entities(cond)
            except Exception:  # noqa: BLE001
                LOGGER.warning("%s: invalid occupancy condition", self.name)
                self._occupancy_error = True

        watched = set(self.options.get(CONF_WATCH) or []) | occupancy_entities
        if watched:
            self._unsubs.append(
                async_track_state_change_event(
                    self.hass, sorted(watched), self._on_state_only
                )
            )
        self._unsubs.append(
            async_track_state_change_event(
                self.hass, [self.options[CONF_MATRIX]], self._on_rules_input
            )
        )
        climates = [c for room in self.rooms.values() for c in room]
        if climates:
            # Temperature/rate updates only move preheat: re-plan, keep rules.
            self._unsubs.append(
                async_track_state_change_event(self.hass, climates, self._on_reading)
            )
        self._unsubs.append(async_track_time_interval(self.hass, self._on_tick, TICK))
        if calendar := self.options.get(CONF_AWAY_CALENDAR):
            self._unsubs.append(
                async_track_state_change_event(self.hass, [calendar], self._on_calendar)
            )
        # Away may have ended while Home Assistant was down.
        await self.days.async_start()
        self._expire_while_down()
        self._start_away_timer()
        self._unsubs.append(async_at_started(self.hass, self._on_started))

    async def async_stop(self) -> None:
        """Unsubscribe everything and stop any run in progress from acting."""
        self._stopped = True
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        self._cancel_timer()
        for unsub in (self._drift_unsub, self._away_timer, self._settle):
            if unsub:
                unsub()
        self._drift_unsub = self._away_timer = self._settle = None
        persistent_notification.async_dismiss(
            self.hass, f"{self.notification_id}_heating"
        )
        await self.days.async_stop()
        self._debouncer.async_shutdown()

    # Away

    async def async_set_away(self, on: bool) -> None:  # noqa: FBT001
        """Turn Away on or off by hand."""
        self.away_on = on
        if not on:
            self.return_until = None
        self._start_away_timer()
        self._notify()
        await self.async_refresh()

    async def async_set_away_until(self, value: datetime) -> None:
        """Set the return time; while Away is on, apply once edits settle."""
        self.away_until = value
        self._start_away_timer()
        if self._settle:
            self._settle()
            self._settle = None
        if self.away_on and not self._stopped:
            self._settle = async_call_later(self.hass, AWAY_SETTLE, self._on_settled)
        else:
            self._notify()

    @callback
    def _on_settled(self, _now: datetime) -> None:
        self._settle = None
        self._spawn(self.async_refresh())

    def _start_away_timer(self) -> None:
        """Turn Away off at the return time. A past time set by hand is ignored."""
        if self._away_timer:
            self._away_timer()
            self._away_timer = None
        armed = None
        if (
            self.away_on
            and self.away_until is not None
            and self.away_until > dt_util.now()
            and not self._stopped
        ):
            self._away_timer = async_track_point_in_time(
                self.hass, self._on_away_end, self.away_until
            )
            armed = self.away_until
        if armed != self._armed_until:
            self._armed_until = armed
            self._save()

    def _expire_while_down(self) -> None:
        """End Away if its timer was due while Home Assistant was down."""
        armed = self._armed_until
        if (
            self.away_on
            and armed is not None
            and armed == self.away_until
            and armed <= dt_util.now()
        ):
            self._end_away(armed)

    @callback
    def _on_away_end(self, _now: datetime) -> None:
        self._away_timer = None
        if self.away_until is not None:
            self._end_away(self.away_until)
        self._notify()
        self._spawn(self.async_refresh())

    def _end_away(self, returned: datetime) -> None:
        self.away_on = False
        self._start_away_timer()
        self._start_return_hold(returned)

    def _start_return_hold(self, returned: datetime) -> None:
        hold = int(self.options.get(CONF_RETURN_HOLD, DEFAULT_RETURN_HOLD))
        if hold and not self._is_occupied():
            self.return_until = returned + timedelta(minutes=hold)
            self._save()

    @callback
    def _on_calendar(self, event: Event[EventStateChangedData]) -> None:
        old, new = event.data["old_state"], event.data["new_state"]
        # Only a real event end; not unavailable or a reload.
        if (
            old is not None
            and new is not None
            and old.state == STATE_ON
            and new.state == STATE_OFF
            and not self.away_on
        ):
            self._start_return_hold(dt_util.now())
        self._spawn(self.async_request())

    def _save(self) -> None:
        if not self._stopped:
            self._store.async_delay_save(self._stored, 1)

    def _calendar_away(self) -> tuple[bool, datetime | None]:
        calendar = self.options.get(CONF_AWAY_CALENDAR)
        state = self.hass.states.get(calendar) if calendar else None
        if state is None or state.state != STATE_ON:
            return False, None
        end = dt_util.parse_datetime(str(state.attributes.get("end_time") or ""))
        if end is not None and end.tzinfo is None:
            end = end.replace(tzinfo=dt_util.get_default_time_zone())
        return True, end

    def _is_occupied(self) -> bool:
        if self._occupancy_error:
            return False  # fail safe: don't heat a maybe-empty house
        return self._checker(None) if self._checker else True

    def _away_inputs(self, now: datetime) -> tuple[int | None, int | None]:
        """Set self.away; return (minutes to the return, minutes of return hold)."""
        cal_on, cal_end = self._calendar_away()
        returns: list[datetime | None] = []
        if self.away_on:
            returns.append(self.away_until)
        if cal_on:
            returns.append(cal_end)
        self.away = bool(returns) and not self.occupied
        until = min((r for r in returns if r is not None and r > now), default=None)
        self.return_at = until
        if self.return_until is not None and (
            self.occupied or self.return_until <= now
        ):
            self.return_until = None
            self._save()
        return _minutes(now, until), _minutes(now, self.return_until)

    def _notify(self) -> None:
        for cb in list(self._listeners):
            cb()

    def _spawn(self, coro: Coroutine[Any, Any, None]) -> None:
        if self._stopped:
            coro.close()
            return
        self.entry.async_create_background_task(self.hass, coro, f"{DOMAIN} run")

    @callback
    def _on_state_only(self, event: Event[EventStateChangedData]) -> None:
        old, new = event.data["old_state"], event.data["new_state"]
        if old is not None and new is not None and old.state == new.state:
            return
        self._rules_stale = True
        self._spawn(self.async_request())

    @callback
    def _on_day_change(self) -> None:
        # Write the day selects first: rule scripts read their states.
        self._notify()
        self._rules_stale = True
        if self._started:  # before that, the startup run covers it
            self._spawn(self.async_request())

    @callback
    def _on_rules_input(self, _event: Event[EventStateChangedData]) -> None:
        self._rules_stale = True
        self._spawn(self.async_request())

    @callback
    def _on_reading(self, event: Event[EventStateChangedData]) -> None:
        old, new = event.data["old_state"], event.data["new_state"]
        down = (STATE_UNAVAILABLE, STATE_UNKNOWN)
        if (
            old is not None
            and new is not None
            and old.state in down
            and new.state not in down
        ):
            # Back with whatever it had before: resend this room.
            self._recovered |= self._rooms_of(event.data["entity_id"])
        if new is not None and new.context.user_id:
            # Changed by a user: the drift check must leave it alone.
            self._user_touched |= self._rooms_of(event.data["entity_id"])
        self._spawn(self.async_request())

    def _rooms_of(self, entity_id: str) -> set[str]:
        return {room for room, climates in self.rooms.items() if entity_id in climates}

    @callback
    def _on_tick(self, _now: datetime) -> None:
        self._rules_stale = True
        self._retry_flaky = True
        self._spawn(self.async_request())

    @callback
    def _on_timer(self, _now: datetime) -> None:
        self._timer = None
        self._rules_stale = True
        self._spawn(self.async_request())

    @callback
    def _on_started(self, _hass: HomeAssistant) -> None:
        self._started = True
        self._spawn(self.async_refresh(resend=True))

    async def async_request(self, *, resend: bool = False) -> None:
        """Evaluate soon, at most once per cooldown."""
        self._resend |= resend
        await self._debouncer.async_call()

    async def async_refresh(self, *, resend: bool = False) -> None:
        """Evaluate now, re-running the rule scripts."""
        self._resend |= resend
        self._rules_stale = True
        await self._run()

    async def _run(self) -> None:
        if self.mode == MODE_OFF or self._stopped:
            return
        rows = read_rows(self.hass, self.options[CONF_MATRIX])
        if rows is None or not rows[0]:
            self._report(["Matrix unavailable"])
            return
        data, columns = rows
        if self._rules_stale:
            self._rules_stale = False
            rules, rule_errors = await collect_script_rules(
                self.hass, self.options[CONF_RULE_LABEL]
            )
            if self._stopped:
                return
            self._rules, self._rule_errors = rules, rule_errors
        errors = list(self._rule_errors)
        if self._occupancy_error:
            errors.append("Occupancy condition is invalid")
        errors += [
            f"Room {room} is not a matrix column"
            for room in self.rooms
            if room not in columns
        ]
        rooms = [room for room in self.rooms if room in columns]
        was_occupied = self.occupied
        self.occupied = self._is_occupied()
        if self.occupied and was_occupied is False and self._started:
            # Someone is home: Away and any return hold are over. Not during
            # startup, when occupancy entities may still be loading.
            self.away_on = False
            self._start_away_timer()
        now = dt_util.now()
        away_in, return_in = self._away_inputs(now)
        self.readings = {r: read_room(self.hass, self.rooms[r]) for r in rooms}
        latched = self._latch_limits(now)
        result = plan(
            PlanInput(
                now=now.hour * 60 + now.minute,
                rules=self._rules,
                rows=data,
                rooms=rooms,
                readings=self.readings,
                occupied=self.occupied,
                away_in=away_in,
                cap=self.cap,
                margin=float(self.options.get(CONF_MARGIN, DEFAULT_MARGIN)),
                fallback_rate=float(
                    self.options.get(CONF_FALLBACK_RATE, DEFAULT_FALLBACK_RATE)
                ),
                hold=int(self.options.get(CONF_HOLD, DEFAULT_HOLD)),
                away=self.away,
                return_in=return_in,
                latched=latched,
            )
        )
        self.plan = result
        self._plan_at = now
        self._schedule(now, result.next_change)
        if self.mode == MODE_ACTIVE:
            await self._apply(result)
        if not self._stopped:
            self._notify_heating(result)
            self._report(errors + result.errors)

    def _latch_limits(self, now: datetime) -> dict[tuple[str, str], int]:
        """Rooms preheating last run, and how far off their target may now be."""
        if self.plan is None or self._plan_at is None:
            return {}
        elapsed = (now - self._plan_at).total_seconds() / 60
        return {
            (room, p.rule): math.floor(p.until - elapsed) + 1
            for room, p in self.plan.rooms.items()
            if p.reason in ("preheat", "away") and p.rule and p.until is not None
        }

    def _cancel_timer(self) -> None:
        if self._timer:
            self._timer()
            self._timer = None
        self.next_change_at = None

    def _schedule(self, now: datetime, minutes: int | None) -> None:
        self._cancel_timer()
        if minutes is None or self._stopped:
            return
        at = now.replace(second=0, microsecond=0) + timedelta(minutes=minutes)
        self.next_change_at = at
        self._timer = async_track_point_in_time(self.hass, self._on_timer, at)

    async def _apply(self, result: Plan) -> None:
        # Flaky thermostats are only retried on the 5-min tick, so attribute
        # churn can't turn into a stream of writes.
        resend = self._resend or (self._flaky and self._retry_flaky)
        self._resend = False
        self._retry_flaky = False
        recovered, self._recovered = self._recovered, set()
        written: dict[str, Value] = {}
        for room, room_plan in result.rooms.items():
            if self._stopped or self.mode != MODE_ACTIVE:
                return
            value = room_plan.value
            if not resend and room not in recovered and self._sent.get(room) == value:
                continue
            if await self._write(room, value):
                written[room] = value
        self._sent = {room: p.value for room, p in result.rooms.items()}
        self._flaky = any(is_flaky(self.hass, c) for c in self.rooms.values())
        await self._store.async_save(self._stored())
        if written and not self._stopped:
            self._drift_rooms.update(written)
            self._user_touched -= written.keys()
            if self._drift_unsub is None:
                self._drift_unsub = async_call_later(
                    self.hass, DRIFT_CHECK, self._on_drift_check
                )

    async def _write(self, room: str, value: Value) -> bool:
        climates = self.rooms.get(room) or []
        if not climates:
            return False
        # One context per write, so the logbook shows each write on its own.
        # A failed call still counts as written: the drift check retries it.
        self.context = Context()
        try:
            if value == "off":
                await self.hass.services.async_call(
                    "climate",
                    "turn_off",
                    {"entity_id": climates},
                    blocking=True,
                    context=self.context,
                )
            else:
                await self.hass.services.async_call(
                    "climate",
                    "set_temperature",
                    {"entity_id": climates, "temperature": value, "hvac_mode": "heat"},
                    blocking=True,
                    context=self.context,
                )
        except Exception:  # noqa: BLE001
            LOGGER.warning("%s: could not set %s", self.name, room, exc_info=True)
        return True

    @callback
    def _on_drift_check(self, _now: datetime) -> None:
        self._drift_unsub = None
        self._spawn(self._check_drift())

    async def _check_drift(self) -> None:
        """Resend once if a thermostat reverted a write (TRV restoring its own)."""
        rooms, self._drift_rooms = self._drift_rooms, {}
        if self.mode != MODE_ACTIVE or self.plan is None:
            return
        for room, value in rooms.items():
            if self._stopped:
                return
            room_plan = self.plan.rooms.get(room)
            if room_plan is None or room_plan.value != value:
                continue
            if room in self._user_touched:
                continue
            if drifted(self.hass, self.rooms.get(room) or [], value):
                LOGGER.debug("%s: %s drifted, resending", self.name, room)
                await self._write(room, value)

    def _stored(self) -> dict[str, Any]:
        return {
            "sent": self._sent,
            "flaky": self._flaky,
            "return_until": self.return_until.isoformat()
            if self.return_until
            else None,
        }

    def _notify_heating(self, result: Plan) -> None:
        """Keep a notification listing rooms heated while nobody is home."""
        lines: list[str] = []
        if (
            self.options.get(CONF_NOTIFY)
            and self.mode == MODE_ACTIVE
            and self.occupied is False
        ):
            for room, p in result.rooms.items():
                if p.value == "off":
                    continue
                lines.append(
                    f"{self.titles.get(room, room)}: {p.value:g} °C, {self._why(p)}"
                )
        message = "\n".join(lines) or None
        if message == self._heating_note:
            return
        self._heating_note = message
        note_id = f"{self.notification_id}_heating"
        if message is None:
            persistent_notification.async_dismiss(self.hass, note_id)
        else:
            persistent_notification.async_create(
                self.hass,
                message,
                title=f"{self.name}: heating with nobody home",
                notification_id=note_id,
            )

    def _why(self, p: RoomPlan) -> str:
        def hhmm(when: datetime | None) -> str:
            return dt_util.as_local(when).strftime("%H:%M") if when else "?"

        if p.reason == "away":
            return f"preheating for return at {hhmm(self.return_at)}"
        if p.reason == "return":
            return f"keeping warm until {hhmm(self.return_until)}"
        if p.reason == "preheat":
            return f"preheating for {p.rule}"
        if p.reason == "hold":
            return f"{p.rule} (hold)"
        return str(p.rule)

    def _report(self, errors: list[str]) -> None:
        self.errors = errors
        if errors:
            persistent_notification.async_create(
                self.hass,
                "\n".join(errors),
                title=self.name,
                notification_id=self.notification_id,
            )
        else:
            persistent_notification.async_dismiss(self.hass, self.notification_id)
        for cb in list(self._listeners):
            cb()


def _minutes(now: datetime, until: datetime | None) -> int | None:
    """Whole minutes until `until`, rounded up so it never flips early."""
    if until is None or until <= now:
        return None
    return math.ceil((until - now).total_seconds() / 60)
