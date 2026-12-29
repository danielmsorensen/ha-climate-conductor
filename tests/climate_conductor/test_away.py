from datetime import timedelta

from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import async_fire_time_changed

from custom_components.climate_conductor.const import CONF_AWAY_CALENDAR

OCC = [{"condition": "state", "entity_id": "person.a", "state": "home"}]
SWITCH = "switch.home_away"
AWAY = "datetime.home_away_until"
CAL = "calendar.away"


async def tick(hass, freezer, seconds):
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()


async def go_away(hass, conductor, minutes):
    """Leave with Away on, back in `minutes` (10:00 + minutes)."""
    when = dt_util.now() + timedelta(minutes=minutes)
    await hass.services.async_call(
        "datetime", "set_value", {"entity_id": AWAY, "datetime": when}, blocking=True
    )
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": SWITCH}, blocking=True
    )
    hass.states.async_set("person.a", "not_home")
    await conductor.async_refresh()
    return when.replace(microsecond=0)


async def test_away_preheats_for_return(hass, setup):
    start, _, _ = setup
    conductor = await start(occupancy=OCC)
    await go_away(hass, conductor, 20)
    assert hass.states.get(SWITCH).state == "on"
    # Living needs 150 min to reach 21: preheat for the 10:20 return.
    assert conductor.plan.rooms["living"].reason == "away"


async def test_away_until_ignored_while_switch_off(hass, setup):
    start, _, _ = setup
    conductor = await start(occupancy=OCC)
    await go_away(hass, conductor, 20)
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": SWITCH}, blocking=True
    )
    assert conductor.plan.rooms["living"].value == "off"


async def test_switch_off_at_until_then_return_hold(hass, setup):
    start, _, freezer = setup
    conductor = await start(occupancy=OCC)
    until = await go_away(hass, conductor, 20)
    await tick(hass, freezer, 21 * 60)
    assert conductor.away_on is False
    assert hass.states.get(SWITCH).state == "off"
    assert conductor.return_until == until + timedelta(minutes=60)
    # 10:21, still in the 09:00-10:30 window, nobody home: kept warm.
    assert conductor.plan.rooms["living"].reason == "return"


async def test_arrival_ends_away_and_return_hold(hass, setup):
    start, _, freezer = setup
    conductor = await start(occupancy=OCC)
    await go_away(hass, conductor, 20)
    await tick(hass, freezer, 21 * 60)
    hass.states.async_set("person.a", "home")
    await tick(hass, freezer, 6)
    assert conductor.return_until is None
    assert conductor.plan.rooms["living"].reason == "window"


async def test_arrival_switches_away_off(hass, setup):
    start, _, freezer = setup
    conductor = await start(occupancy=OCC)
    await go_away(hass, conductor, 120)
    hass.states.async_set("person.a", "home")
    await tick(hass, freezer, 6)
    assert conductor.away_on is False
    assert conductor.return_until is None


async def test_switch_on_while_home_waits_for_leaving(hass, setup):
    start, _, _ = setup
    conductor = await start(occupancy=OCC)
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": SWITCH}, blocking=True
    )
    await conductor.async_refresh()
    assert conductor.away_on is True
    assert conductor.away is False
    assert conductor.plan.rooms["living"].reason == "window"


async def test_away_until_edit_settles(hass, setup):
    start, _, freezer = setup
    conductor = await start(occupancy=OCC)
    await go_away(hass, conductor, 20)
    before = conductor.plan
    later = dt_util.now() + timedelta(minutes=600)
    await hass.services.async_call(
        "datetime", "set_value", {"entity_id": AWAY, "datetime": later}, blocking=True
    )
    await tick(hass, freezer, 5)
    assert conductor.plan is before
    await tick(hass, freezer, 20)
    assert conductor.plan.rooms["living"].value == "off"


async def test_away_calendar(hass, setup):
    start, _, _ = setup
    hass.states.async_set(CAL, "on", {"end_time": "2026-12-10 10:20:00"})
    conductor = await start(occupancy=OCC, **{CONF_AWAY_CALENDAR: CAL})
    hass.states.async_set("person.a", "not_home")
    await conductor.async_refresh()
    assert conductor.away is True
    assert conductor.plan.rooms["living"].reason == "away"
    hass.states.async_set(CAL, "off", {})
    await conductor.async_refresh()
    assert conductor.away is False
    assert conductor.plan.rooms["living"].reason == "return"
