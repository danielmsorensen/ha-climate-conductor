"""Shared fixtures for climate_conductor tests."""

from __future__ import annotations

import pytest
from homeassistant.const import CONF_NAME
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry, async_mock_service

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
    DEFAULT_FALLBACK_RATE,
    DEFAULT_HOLD,
    DEFAULT_MARGIN,
    DOMAIN,
    SUBENTRY_ROOM,
)

from .rules import rule_script, setup_rules

MATRIX = "matrix_helper.climate_profiles"
LABEL = "climate_rule"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Let Home Assistant load the integration under test."""


@pytest.fixture
def system_entry() -> MockConfigEntry:
    """Return a System config entry with default options."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="Home",
        data={},
        options={
            CONF_NAME: "Home",
            CONF_MATRIX: MATRIX,
            CONF_RULE_LABEL: LABEL,
            CONF_OCCUPANCY: [],
            CONF_WATCH: [],
            CONF_HOLD: DEFAULT_HOLD,
            CONF_MARGIN: DEFAULT_MARGIN,
            CONF_FALLBACK_RATE: DEFAULT_FALLBACK_RATE,
        },
    )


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

    async def start(occupancy=None, watch=None, entry_id=None, **extra):
        entry = MockConfigEntry(
            domain=DOMAIN,
            entry_id=entry_id or "system",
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
                **extra,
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
