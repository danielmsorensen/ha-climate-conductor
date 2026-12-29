"""Evaluation loop: gather inputs, plan, report and (in Active) apply."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.components import persistent_notification
from homeassistant.const import CONF_NAME, STATE_UNAVAILABLE, STATE_UNKNOWN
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
    CONF_CLIMATES,
    CONF_FALLBACK_RATE,
    CONF_HOLD,
    CONF_MARGIN,
    CONF_MATRIX,
    CONF_OCCUPANCY,
    CONF_RULE_LABEL,
    CONF_WATCH,
    DEFAULT_CAP,
    DEFAULT_FALLBACK_RATE,
    DEFAULT_HOLD,
    DEFAULT_MARGIN,
    DOMAIN,
    LOGGER,
    MODE_ACTIVE,
    MODE_OFF,
    MODE_WATCH,
    STORAGE_VERSION,
    SUBENTRY_ROOM,
)
from .inputs import (
    collect_script_rules,
    drifted,
    is_flaky,
    read_room,
    read_rows,
)
from .planner import Plan, PlanInput, RoomReading, Rule, Value, plan

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine

    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.condition import ConditionsChecker

TICK = timedelta(minutes=5)
COOLDOWN = 5  # seconds between event-driven evaluations
DRIFT_CHECK = 30  # seconds after a write to check it stuck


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
        self.away_until: datetime | None = None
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
        self._unsubs.append(async_at_started(self.hass, self._on_started))

    async def async_stop(self) -> None:
        """Unsubscribe everything and stop any run in progress from acting."""
        self._stopped = True
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        self._cancel_timer()
        if self._drift_unsub:
            self._drift_unsub()
            self._drift_unsub = None
        self._debouncer.async_shutdown()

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
            self._recovered |= {
                room
                for room, climates in self.rooms.items()
                if event.data["entity_id"] in climates
            }
        self._spawn(self.async_request())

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
        if self._occupancy_error:
            self.occupied = False  # fail safe: don't heat a maybe-empty house
        else:
            self.occupied = self._checker(None) if self._checker else True
        now = dt_util.now()
        self.readings = {r: read_room(self.hass, self.rooms[r]) for r in rooms}
        result = plan(
            PlanInput(
                now=now.hour * 60 + now.minute,
                rules=self._rules,
                rows=data,
                rooms=rooms,
                readings=self.readings,
                occupied=self.occupied,
                away_in=self._away_in(now),
                cap=self.cap,
                margin=float(self.options.get(CONF_MARGIN, DEFAULT_MARGIN)),
                fallback_rate=float(
                    self.options.get(CONF_FALLBACK_RATE, DEFAULT_FALLBACK_RATE)
                ),
                hold=int(self.options.get(CONF_HOLD, DEFAULT_HOLD)),
            )
        )
        self.plan = result
        self._schedule(now, result.next_change)
        if self.mode == MODE_ACTIVE:
            await self._apply(result)
        if not self._stopped:
            self._report(errors + result.errors)

    def _away_in(self, now: datetime) -> int | None:
        if self.away_until is None:
            return None
        minutes = round((self.away_until - now).total_seconds() / 60)
        return minutes if minutes > 0 else None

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
            if self._drift_unsub:
                self._drift_unsub()
            self._drift_unsub = async_call_later(
                self.hass, DRIFT_CHECK, self._on_drift_check
            )

    async def _write(self, room: str, value: Value) -> bool:
        climates = self.rooms.get(room) or []
        if not climates:
            return False
        # One context per write, so the logbook shows each write on its own.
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
        """Resend once if a thermostat reverted a write (e.g. a TRV restoring its own setpoint)."""
        rooms, self._drift_rooms = self._drift_rooms, {}
        if self.mode != MODE_ACTIVE or self.plan is None:
            return
        for room, value in rooms.items():
            if self._stopped:
                return
            room_plan = self.plan.rooms.get(room)
            if room_plan is None or room_plan.value != value:
                continue
            if drifted(self.hass, self.rooms.get(room) or [], value):
                LOGGER.debug("%s: %s drifted, resending", self.name, room)
                await self._write(room, value)

    def _stored(self) -> dict[str, Any]:
        return {"sent": self._sent, "flaky": self._flaky}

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
