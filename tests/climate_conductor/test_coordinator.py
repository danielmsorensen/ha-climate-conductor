from datetime import timedelta

import pytest
from homeassistant.components import persistent_notification
from homeassistant.const import CONF_NAME, EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import CoreState
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import (
    MockConfigEntry,
    async_fire_time_changed,
    async_mock_service,
)

from custom_components.climate_conductor.const import (
    CONF_AREA,
    CONF_CLIMATES,
    CONF_FALLBACK_RATE,
    CONF_HOLD,
    CONF_MARGIN,
    CONF_MATRIX,
    CONF_OCCUPANCY,
    CONF_RULE_LABEL,
    CONF_WATCH,
    DOMAIN,
    SUBENTRY_ROOM,
)

from .conftest import MATRIX
from .rules import rule_script, setup_rules

START = "2026-12-10 10:00:00+00:00"  # minute of day 600


def room(area, climate):
    return {
        "data": {CONF_AREA: area, CONF_CLIMATES: [climate]},
        "subentry_id": area,
        "subentry_type": SUBENTRY_ROOM,
        "title": area,
        "unique_id": area,
    }


def set_matrix(hass, living=21, bedroom=None):
    hass.states.async_set(
        MATRIX,
        "ok",
        {
            "data": {"evening": {"living": living, "bedroom": bedroom}},
            "columns": ["living", "bedroom"],
        },
    )


@pytest.fixture
async def setup(hass, freezer):
    await hass.config.async_set_time_zone("UTC")
    freezer.move_to(START)
    calls = {
        "set": async_mock_service(hass, "climate", "set_temperature"),
        "off": async_mock_service(hass, "climate", "turn_off"),
    }
    hass.states.async_set("climate.living", "heat", {"current_temperature": 19})
    hass.states.async_set("climate.bedroom", "off", {"current_temperature": 17})
    hass.states.async_set("person.a", "home")
    set_matrix(hass)
    label = await setup_rules(
        hass,
        {
            "evening": rule_script(profile="Evening", start="09:00", end="10:30"),
            "broken": {"sequence": [{"action": "does.not_exist"}]},
        },
    )
    # Only labelled when a test wants a failing rule.
    er.async_get(hass).async_update_entity("script.broken", labels=set())

    async def start(occupancy=None, watch=None):
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Home",
            options={
                CONF_NAME: "Home",
                CONF_MATRIX: MATRIX,
                CONF_RULE_LABEL: label,
                CONF_OCCUPANCY: occupancy or [],
                CONF_WATCH: watch or [],
                CONF_HOLD: 120,
                CONF_MARGIN: 1.25,
                CONF_FALLBACK_RATE: 60,
            },
            subentries_data=[
                room("living", "climate.living"),
                room("bedroom", "climate.bedroom"),
            ],
        )
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        return entry.runtime_data

    return start, calls, freezer


async def test_watch_mode_no_writes(hass, setup):
    start, calls, _ = setup
    conductor = await start()
    await conductor.async_refresh()
    assert conductor.mode == "watch"
    assert conductor.plan.rooms["living"].value == 21.0
    assert conductor.plan.rooms["bedroom"].value == "off"
    assert calls["set"] == []
    assert calls["off"] == []


async def test_active_applies_changes_only(hass, setup):
    start, calls, _ = setup
    conductor = await start()
    conductor.mode = "active"
    await conductor.async_refresh(resend=True)
    assert [c.data for c in calls["set"]] == [
        {"entity_id": ["climate.living"], "temperature": 21.0, "hvac_mode": "heat"}
    ]
    assert [c.data["entity_id"] for c in calls["off"]] == [["climate.bedroom"]]

    await conductor.async_refresh()
    assert len(calls["set"]) == 1
    assert len(calls["off"]) == 1

    set_matrix(hass, living=22)
    await conductor.async_refresh()
    assert [c.data["temperature"] for c in calls["set"]] == [21.0, 22.0]
    assert len(calls["off"]) == 1


async def test_resend_when_flaky(hass, setup):
    start, calls, _ = setup
    conductor = await start()
    conductor.mode = "active"
    hass.states.async_set("climate.bedroom", "unavailable")
    await conductor.async_refresh()
    sent = len(calls["set"])
    await conductor.async_refresh()
    assert len(calls["set"]) == sent + 1
    hass.states.async_set("climate.bedroom", "off", {"current_temperature": 17})
    await conductor.async_refresh()
    sent = len(calls["set"])
    await conductor.async_refresh()
    assert len(calls["set"]) == sent


async def test_resend_on_start(hass, setup):
    start, calls, _ = setup
    hass.set_state(CoreState.not_running)
    conductor = await start()
    conductor.mode = "active"
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
    await hass.async_block_till_done()
    assert len(calls["set"]) == 1


async def test_matrix_unavailable_no_writes(hass, setup):
    start, calls, _ = setup
    conductor = await start()
    conductor.mode = "active"
    hass.states.async_remove(MATRIX)
    await conductor.async_refresh(resend=True)
    assert calls["set"] == []
    assert calls["off"] == []
    assert conductor.errors == ["Matrix unavailable"]


async def test_failing_rule_other_rules_apply(hass, setup):
    start, _, _ = setup
    conductor = await start()
    label = conductor.options[CONF_RULE_LABEL]
    er.async_get(hass).async_update_entity("script.broken", labels={label})
    await conductor.async_refresh()
    assert conductor.plan.rooms["living"].value == 21.0
    assert conductor.errors == ["script.broken: not a climate rule script"]


async def test_failing_rule_reported(hass, setup):
    start, _, _ = setup
    conductor = await start()
    hass.states.async_set(MATRIX, "ok", {"data": {}, "columns": ["living", "bedroom"]})
    await conductor.async_refresh()
    assert conductor.errors == ['evening: no matrix row "Evening"']
    notes = persistent_notification._async_get_or_create_notifications(hass)  # noqa: SLF001
    assert any(key.startswith("climate_conductor_") for key in notes)
    set_matrix(hass)
    await conductor.async_refresh()
    assert not any(key.startswith("climate_conductor_") for key in notes)


async def test_occupancy_condition(hass, setup):
    start, _, _ = setup
    occ = [{"condition": "state", "entity_id": "person.a", "state": "home"}]
    conductor = await start(occupancy=occ)
    await conductor.async_refresh()
    assert conductor.occupied is True
    hass.states.async_set("person.a", "not_home")
    await conductor.async_refresh()
    assert conductor.occupied is False
    assert conductor.plan.rooms["living"].value == "off"


async def test_next_change_timer_fires(hass, setup):
    start, _, freezer = setup
    conductor = await start()
    await conductor.async_refresh()
    assert conductor.plan.rooms["living"].value == 21.0
    freezer.tick(timedelta(minutes=31))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()
    assert conductor.plan.rooms["living"].value == "off"


async def test_state_change_on_watch_reevaluates(hass, setup):
    start, _, freezer = setup
    conductor = await start(watch=["person.a"])
    await conductor.async_refresh()
    before = conductor.plan
    hass.states.async_set("person.a", "home", {"latitude": 1})
    freezer.tick(timedelta(seconds=6))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()
    assert conductor.plan is before
    hass.states.async_set("person.a", "not_home")
    freezer.tick(timedelta(seconds=6))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()
    assert conductor.plan is not before


async def test_off_mode_does_nothing(hass, setup):
    start, calls, _ = setup
    conductor = await start()
    conductor.mode = "off"
    conductor.plan = None
    await conductor.async_refresh(resend=True)
    assert conductor.plan is None
    assert calls["set"] == []
