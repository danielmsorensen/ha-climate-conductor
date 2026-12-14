from homeassistant.const import STATE_UNAVAILABLE

from custom_components.climate_conductor.inputs import (
    collect_script_rules,
    is_flaky,
    parse_hhmm,
    read_room,
    read_rows,
)
from custom_components.climate_conductor.planner import RoomReading

from .rules import rule_script, setup_rules


def test_parse_hhmm():
    assert parse_hhmm("06:30:00") == 390
    assert parse_hhmm("23:05") == 1385


async def test_collect_script_rules(hass):
    label_id = await setup_rules(
        hass,
        {
            "evening": rule_script(profile="Evening", priority=40, start="06:30:00"),
            "night": rule_script(profile="Night", active=False, end="07:00:00"),
            "broken": {"sequence": [{"action": "does.not_exist"}]},
        },
    )
    rules, errors = await collect_script_rules(hass, label_id)
    assert [r.entity_id for r in rules] == ["script.evening", "script.night"]
    evening = rules[0]
    assert evening.profile == "Evening"
    assert evening.priority == 40
    assert evening.start == 390
    assert evening.end == 0
    assert evening.active is True
    assert evening.occupancy == "required"
    assert rules[1].active is False
    assert rules[1].end == 420
    assert errors == ["script.broken: not a climate rule script"]


async def test_read_rows_unavailable(hass):
    assert read_rows(hass, "matrix_helper.x") is None
    hass.states.async_set("matrix_helper.x", "ok", {"columns": ["living"]})
    assert read_rows(hass, "matrix_helper.x") is None


async def test_read_rows(hass):
    hass.states.async_set(
        "matrix_helper.x",
        "ok",
        {
            "data": {"evening": {"living": 21, "bedroom": None, "hall": "x"}},
            "columns": ["living", "bedroom", "hall"],
        },
    )
    rows, columns = read_rows(hass, "matrix_helper.x")
    assert rows == {"evening": {"living": 21.0, "bedroom": None, "hall": None}}
    assert columns == ["living", "bedroom", "hall"]


async def test_read_room_and_flaky(hass):
    hass.states.async_set(
        "climate.a", "heat", {"current_temperature": 19.5, "heating_power": 0.03}
    )
    hass.states.async_set("climate.b", "heat", {"current_temperature": 18})
    assert read_room(hass, ["climate.a", "climate.b"]) == RoomReading(19.5, 0.03)
    assert read_room(hass, ["climate.b"]) == RoomReading(18.0, None)
    assert read_room(hass, ["climate.none"]) == RoomReading(None, None)
    assert not is_flaky(hass, ["climate.a", "climate.b"])
    hass.states.async_set("climate.b", STATE_UNAVAILABLE)
    assert is_flaky(hass, ["climate.a", "climate.b"])
    hass.states.async_set("climate.c", "heat", {"degraded_mode": True})
    assert is_flaky(hass, ["climate.c"])
