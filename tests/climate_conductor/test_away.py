from datetime import timedelta

from homeassistant.components import persistent_notification
from homeassistant.core import State
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import async_fire_time_changed, mock_restore_cache

from custom_components.climate_conductor.const import CONF_AWAY_CALENDAR, CONF_NOTIFY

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


def heating_note(hass, conductor):
    notes = persistent_notification._async_get_or_create_notifications(hass)  # noqa: SLF001
    return notes.get(f"climate_conductor_{conductor.entry.entry_id}_heating")


async def test_notify_heating_empty_house(hass, setup):
    start, _, freezer = setup
    conductor = await start(occupancy=OCC, **{CONF_NOTIFY: True})
    conductor.mode = "active"
    await go_away(hass, conductor, 20)
    note = heating_note(hass, conductor)
    assert note is not None
    assert note["message"] == "living: 21 °C, preheating for return at 10:20"
    hass.states.async_set("person.a", "home")
    await tick(hass, freezer, 6)
    assert heating_note(hass, conductor) is None


async def test_notify_return_hold(hass, setup):
    start, _, freezer = setup
    conductor = await start(occupancy=OCC, **{CONF_NOTIFY: True})
    conductor.mode = "active"
    await go_away(hass, conductor, 20)
    await tick(hass, freezer, 21 * 60)
    note = heating_note(hass, conductor)
    assert note["message"] == "living: 21 °C, keeping warm until 11:20"


async def test_no_notify_unless_enabled_and_active(hass, setup):
    start, _, _ = setup
    conductor = await start(occupancy=OCC, **{CONF_NOTIFY: True})
    await go_away(hass, conductor, 20)  # Watch mode
    assert heating_note(hass, conductor) is None


async def test_restart_keeps_open_ended_away(hass, setup):
    start, _, _ = setup
    past = (dt_util.now() - timedelta(hours=1)).isoformat()
    mock_restore_cache(hass, [State(SWITCH, "on"), State(AWAY, past)])
    conductor = await start(occupancy=OCC)
    assert conductor.away_on is True


async def test_restart_after_return_time_ends_away(hass, setup, hass_storage):
    start, _, _ = setup
    past = dt_util.now() - timedelta(minutes=30)
    mock_restore_cache(hass, [State(SWITCH, "on"), State(AWAY, past.isoformat())])
    hass_storage["climate_conductor.system"] = {
        "version": 1,
        "minor_version": 1,
        "key": "climate_conductor.system",
        "data": {"sent": {}, "flaky": False, "armed_until": past.isoformat()},
    }
    hass.states.async_set("person.a", "not_home")
    conductor = await start(occupancy=OCC)
    assert conductor.away_on is False
    assert conductor.return_until == past.replace(microsecond=0) + timedelta(
        minutes=60
    ) or conductor.return_until == past + timedelta(minutes=60)


async def test_calendar_unavailable_is_not_an_end(hass, setup):
    start, _, _ = setup
    hass.states.async_set(CAL, "on", {"end_time": "2026-12-10 18:00:00"})
    conductor = await start(occupancy=OCC, **{CONF_AWAY_CALENDAR: CAL})
    hass.states.async_set("person.a", "not_home")
    await conductor.async_refresh()
    hass.states.async_set(CAL, "unavailable")
    await conductor.async_refresh()
    assert conductor.return_until is None


async def test_calendar_end_leaves_later_switch_on(hass, setup):
    start, _, _ = setup
    hass.states.async_set(CAL, "on", {"end_time": "2026-12-10 10:20:00"})
    conductor = await start(occupancy=OCC, **{CONF_AWAY_CALENDAR: CAL})
    await go_away(hass, conductor, 600)
    hass.states.async_set(CAL, "off", {})
    await conductor.async_refresh()
    assert conductor.away_on is True
    assert conductor.away is True
    assert conductor.return_until is None


async def test_switch_state_written_in_off_mode(hass, setup):
    start, _, _ = setup
    conductor = await start(occupancy=OCC)
    conductor.mode = "off"
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": SWITCH}, blocking=True
    )
    assert hass.states.get(SWITCH).state == "on"


async def test_return_hold_saved_in_watch_mode(hass, setup, hass_storage):
    start, _, freezer = setup
    conductor = await start(occupancy=OCC)
    await go_away(hass, conductor, 20)
    await tick(hass, freezer, 21 * 60)
    await tick(hass, freezer, 15)
    assert hass_storage["climate_conductor.system"]["data"]["return_until"]


async def test_unload_dismisses_heating_note(hass, setup):
    start, _, _ = setup
    conductor = await start(occupancy=OCC, **{CONF_NOTIFY: True})
    conductor.mode = "active"
    await go_away(hass, conductor, 20)
    assert heating_note(hass, conductor) is not None
    await hass.config_entries.async_unload(conductor.entry.entry_id)
    assert heating_note(hass, conductor) is None
