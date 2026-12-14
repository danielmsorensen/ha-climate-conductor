from datetime import timedelta

from homeassistant.components import persistent_notification
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import CoreState
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import async_fire_time_changed

from custom_components.climate_conductor.const import CONF_RULE_LABEL

from .conftest import MATRIX, set_matrix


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
