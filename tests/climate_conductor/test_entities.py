from datetime import datetime, timedelta

from homeassistant.core import State
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import mock_restore_cache

from .conftest import set_matrix

MODE = "select.home_mode"
AWAY = "datetime.home_away_until"
CAP = "number.home_preheat_cap"
OCCUPIED = "binary_sensor.home_occupied"
ACTIVE = "sensor.home_active_rules"
LIVING = "sensor.living_desired_temperature"
BEDROOM = "sensor.bedroom_desired_temperature"


async def test_mode_select_restores_and_switches(hass, setup):
    start, calls, _ = setup
    mock_restore_cache(hass, [State(MODE, "active")])
    conductor = await start()
    assert conductor.mode == "active"
    assert hass.states.get(MODE).state == "active"
    assert calls["set"]
    await hass.services.async_call(
        "select", "select_option", {"entity_id": MODE, "option": "off"}, blocking=True
    )
    assert conductor.mode == "off"


async def test_room_sensor_reports_reason(hass, setup):
    start, _, _ = setup
    await start()
    living = hass.states.get(LIVING)
    assert living.state == "21.0"
    assert living.attributes["rule"] == "evening"
    assert living.attributes["reason"] == "window"
    assert living.attributes["next_change"] == "2026-12-10T10:30:00+00:00"
    assert hass.states.get(BEDROOM).state == "off"
    assert hass.states.get(BEDROOM).attributes["reason"] == "none"
    assert hass.states.get(OCCUPIED).state == "on"


async def test_active_rules_sensor(hass, setup):
    start, _, _ = setup
    conductor = await start()
    assert hass.states.get(ACTIVE).state == "evening"
    hass.states.async_set(
        "matrix_helper.climate_profiles",
        "ok",
        {"data": {"other": {"living": 1}}, "columns": ["living", "bedroom"]},
    )
    await conductor.async_refresh()
    state = hass.states.get(ACTIVE)
    assert state.state == "No active rules"
    assert state.attributes["errors"] == ['evening: no matrix row "Evening"']
    set_matrix(hass)


async def test_active_rules_sensor_truncates(hass, setup):
    start, _, _ = setup
    conductor = await start()
    long_name = "x" * 300
    conductor.plan = conductor.plan.__class__(
        conductor.plan.rooms, [long_name], [], None
    )
    conductor._report([])  # noqa: SLF001
    assert len(hass.states.get(ACTIVE).state) == 255


async def test_away_until_sets_conductor(hass, setup):
    start, _, _ = setup
    conductor = await start()
    when = dt_util.now() + timedelta(hours=2)
    await hass.services.async_call(
        "datetime",
        "set_value",
        {"entity_id": AWAY, "datetime": when.isoformat()},
        blocking=True,
    )
    assert isinstance(conductor.away_until, datetime)
    assert conductor.away_until == when.replace(microsecond=0)


async def test_cap_number_sets_conductor(hass, setup):
    start, _, _ = setup
    conductor = await start()
    assert float(hass.states.get(CAP).state) == 180
    await hass.services.async_call(
        "number", "set_value", {"entity_id": CAP, "value": 90}, blocking=True
    )
    assert conductor.cap == 90
