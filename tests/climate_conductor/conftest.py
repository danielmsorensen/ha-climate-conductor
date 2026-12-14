"""Shared fixtures for climate_conductor tests."""

from __future__ import annotations

import pytest
from homeassistant.const import CONF_NAME
from pytest_homeassistant.common import MockConfigEntry

from custom_components.climate_conductor.const import (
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
)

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
