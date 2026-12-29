from datetime import timedelta

import pytest
from homeassistant.core import SupportsResponse
from homeassistant.exceptions import ServiceValidationError
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import async_fire_time_changed

from custom_components.climate_conductor import coordinator
from custom_components.climate_conductor.const import (
    CONF_DAY_CALENDAR,
    CONF_DAY_TYPES,
    CONF_STILL_HOME,
    CONF_STILL_HOME_TIME,
    DOMAIN,
)

TODAY = "select.home_today"
TOMORROW = "select.home_tomorrow"
CAL = "calendar.days"
# START (conftest) is Thursday 2026-12-10 10:00 UTC: Workday, tomorrow WFH.


def state(hass, entity_id):
    return hass.states.get(entity_id).state


async def tick(hass, freezer, delta):
    freezer.tick(delta)
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()


async def to_midnight(hass, freezer):
    now = dt_util.now()
    midnight = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0)
    await tick(hass, freezer, midnight - now + timedelta(seconds=1))


@pytest.fixture
def calendar(hass):
    """A fake calendar: list of (summary, start, end) ISO strings."""
    events: list[dict] = []
    created: list[dict] = []

    async def get_events(call):
        return {CAL: {"events": list(events)}}

    async def create_event(call):
        created.append(dict(call.data))

    hass.services.async_register(
        "calendar", "get_events", get_events, supports_response=SupportsResponse.ONLY
    )
    hass.services.async_register("calendar", "create_event", create_event)
    hass.states.async_set(CAL, "off")
    return events, created


def event(summary, start, end):
    return {"summary": summary, "start": start, "end": end}


async def pick(hass, entity_id, option):
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": entity_id, "option": option},
        blocking=True,
    )


async def test_weekday_defaults(hass, setup):
    start, _, _ = setup
    await start()
    assert state(hass, TODAY) == "Workday"
    assert state(hass, TOMORROW) == "WFH"
    assert hass.states.get(TODAY).attributes["options"] == [
        "Workday",
        "WFH",
        "Weekend",
        "Holiday",
    ]


async def test_calendar_event_sets_days(hass, setup, calendar):
    start, _, _ = setup
    events, _ = calendar
    events.append(event("Holiday", "2026-12-10", "2026-12-12"))
    await start(**{CONF_DAY_CALENDAR: CAL})
    assert state(hass, TODAY) == "Holiday"
    assert state(hass, TOMORROW) == "Holiday"


async def test_calendar_turning_on_updates(hass, setup, calendar):
    start, _, _ = setup
    events, _ = calendar
    await start(**{CONF_DAY_CALENDAR: CAL})
    events.append(
        event("WFH", "2026-12-10T09:00:00+00:00", "2026-12-10T17:00:00+00:00")
    )
    hass.states.async_set(CAL, "on")
    await hass.async_block_till_done()
    assert state(hass, TODAY) == "WFH"


async def test_hourly_picks_up_new_tomorrow_event(hass, setup, calendar):
    start, _, freezer = setup
    events, _ = calendar
    await start(**{CONF_DAY_CALENDAR: CAL})
    events.append(event("Holiday", "2026-12-11", "2026-12-12"))
    await tick(hass, freezer, timedelta(hours=1))
    assert state(hass, TOMORROW) == "Holiday"


async def test_calendar_failure_keeps_days(hass, setup, calendar):
    start, _, freezer = setup
    events, _ = calendar
    events.append(event("Holiday", "2026-12-10", "2026-12-12"))
    await start(**{CONF_DAY_CALENDAR: CAL})

    async def broken(call):
        raise ValueError

    hass.services.async_register(
        "calendar", "get_events", broken, supports_response=SupportsResponse.ONLY
    )
    await tick(hass, freezer, timedelta(hours=1))
    assert state(hass, TODAY) == "Holiday"


async def test_manual_today_sticks_until_midnight(hass, setup, calendar):
    start, _, freezer = setup
    events, _ = calendar
    await start(**{CONF_DAY_CALENDAR: CAL})
    await pick(hass, TODAY, "Holiday")
    events.append(event("WFH", "2026-12-10", "2026-12-11"))
    hass.states.async_set(CAL, "on")
    await tick(hass, freezer, timedelta(hours=1))
    assert state(hass, TODAY) == "Holiday"
    await to_midnight(hass, freezer)
    assert state(hass, TODAY) == "WFH"  # Friday default


async def test_manual_tomorrow_becomes_today(hass, setup):
    start, _, freezer = setup
    await start()
    await pick(hass, TOMORROW, "Holiday")
    await tick(hass, freezer, timedelta(hours=1))
    assert state(hass, TOMORROW) == "Holiday"
    await to_midnight(hass, freezer)
    assert state(hass, TODAY) == "Holiday"
    assert state(hass, TOMORROW) == "Weekend"


async def test_pick_survives_restart(hass, setup):
    start, _, _ = setup
    conductor = await start()
    await pick(hass, TODAY, "Holiday")
    await hass.config_entries.async_reload(conductor.entry.entry_id)
    await hass.async_block_till_done()
    assert state(hass, TODAY) == "Holiday"


async def test_still_home_makes_wfh(hass, setup):
    start, _, freezer = setup
    await start(**{CONF_STILL_HOME: ["person.a"], CONF_STILL_HOME_TIME: "10:05:00"})
    await tick(hass, freezer, timedelta(minutes=6))
    assert state(hass, TODAY) == "WFH"


async def test_still_home_nobody_home(hass, setup):
    start, _, freezer = setup
    await start(**{CONF_STILL_HOME: ["person.a"], CONF_STILL_HOME_TIME: "10:05:00"})
    hass.states.async_set("person.a", "not_home")
    await tick(hass, freezer, timedelta(minutes=6))
    assert state(hass, TODAY) == "Workday"


async def test_day_change_reruns_rules(hass, setup, monkeypatch):
    start, _, freezer = setup
    conductor = await start()
    await tick(hass, freezer, timedelta(seconds=10))  # past the debounce cooldown
    seen = []
    real = coordinator.collect_script_rules

    async def spy(hass_, label):
        seen.append(hass.states.get(TODAY).state)
        return await real(hass_, label)

    monkeypatch.setattr(coordinator, "collect_script_rules", spy)
    await pick(hass, TODAY, "Holiday")
    await hass.async_block_till_done()
    # Rules re-ran, and saw the new day type.
    assert seen == ["Holiday"]
    assert conductor.days.today == "Holiday"


async def call_set(hass, **data):
    await hass.services.async_call(DOMAIN, "set_day_type", data, blocking=True)


async def test_set_day_type_with_calendar(hass, setup, calendar):
    start, _, _ = setup
    _, created = calendar
    await start(**{CONF_DAY_CALENDAR: CAL})
    await call_set(hass, type="holiday", first_day="2026-12-10", last_day="2026-12-14")
    assert created == [
        {
            "entity_id": CAL,
            "summary": "Holiday",
            "start_date": dt_util.parse_date("2026-12-10"),
            "end_date": dt_util.parse_date("2026-12-15"),
        }
    ]
    assert state(hass, TODAY) == "Holiday"
    assert state(hass, TOMORROW) == "Holiday"


async def test_set_day_type_without_calendar_keeps_range(hass, setup):
    start, _, freezer = setup
    await start()
    await call_set(hass, type="Holiday", first_day="2026-12-11", last_day="2026-12-12")
    assert state(hass, TODAY) == "Workday"
    assert state(hass, TOMORROW) == "Holiday"
    await to_midnight(hass, freezer)
    assert state(hass, TOMORROW) == "Holiday"
    await to_midnight(hass, freezer)
    assert state(hass, TODAY) == "Holiday"
    assert state(hass, TOMORROW) == "Weekend"


async def test_set_day_type_defaults_to_today(hass, setup):
    start, _, _ = setup
    await start()
    await call_set(hass, type="WFH")
    assert state(hass, TODAY) == "WFH"


@pytest.mark.parametrize(
    "data",
    [
        {"type": "Nope"},
        {"type": "WFH", "first_day": "2026-12-12", "last_day": "2026-12-11"},
        {"type": "WFH", "config_entry_id": "missing"},
    ],
)
async def test_set_day_type_rejects(hass, setup, data):
    start, _, _ = setup
    await start()
    with pytest.raises(ServiceValidationError):
        await call_set(hass, **data)


async def test_saved_value_not_in_options_dropped(hass, setup):
    start, _, _ = setup
    conductor = await start()
    await pick(hass, TODAY, "Holiday")
    hass.config_entries.async_update_entry(
        conductor.entry,
        options={
            **conductor.entry.options,
            CONF_DAY_TYPES: ["Workday", "WFH", "Weekend"],
        },
    )
    await hass.async_block_till_done()
    assert state(hass, TODAY) == "Workday"


async def test_still_home_keeps_hand_pick(hass, setup):
    start, _, freezer = setup
    await start(**{CONF_STILL_HOME: ["person.a"], CONF_STILL_HOME_TIME: "10:05:00"})
    await pick(hass, TODAY, "Workday")
    await tick(hass, freezer, timedelta(minutes=6))
    assert state(hass, TODAY) == "Workday"


async def test_set_day_type_past_range_rejected(hass, setup):
    start, _, _ = setup
    await start()
    with pytest.raises(ServiceValidationError):
        await call_set(hass, type="WFH", first_day="2026-12-01", last_day="2026-12-02")


async def test_selects_never_unknown_at_setup(hass, setup):
    start, _, _ = setup
    seen = []
    hass.bus.async_listen(
        "state_changed",
        lambda e: (
            seen.append(e.data["new_state"].state)
            if e.data["entity_id"] == TODAY and e.data["new_state"]
            else None
        ),
    )
    await start()
    assert seen == ["Workday"]
