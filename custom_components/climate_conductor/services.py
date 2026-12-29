"""Climate Conductor actions."""

from __future__ import annotations

from typing import TYPE_CHECKING

import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv

from .const import DOMAIN

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant, ServiceCall

    from .coordinator import Conductor

SET_DAY_TYPE_SCHEMA = vol.Schema(
    {
        vol.Optional("config_entry_id"): cv.string,
        vol.Required("type"): cv.string,
        vol.Optional("first_day"): cv.date,
        vol.Optional("last_day"): cv.date,
    }
)


def _conductor(hass: HomeAssistant, entry_id: str | None) -> Conductor:
    """Return the named System, or the only one."""
    loaded = [
        e
        for e in hass.config_entries.async_entries(DOMAIN)
        if e.state is ConfigEntryState.LOADED
    ]
    if entry_id is not None:
        loaded = [e for e in loaded if e.entry_id == entry_id]
    if len(loaded) != 1:
        msg = "Pick a loaded Climate Conductor system"
        raise ServiceValidationError(msg)
    return loaded[0].runtime_data


def async_register(hass: HomeAssistant) -> None:
    """Register the actions."""

    async def set_day_type(call: ServiceCall) -> None:
        conductor = _conductor(hass, call.data.get("config_entry_id"))
        await conductor.days.async_set(
            call.data["type"], call.data.get("first_day"), call.data.get("last_day")
        )

    hass.services.async_register(
        DOMAIN, "set_day_type", set_day_type, schema=SET_DAY_TYPE_SCHEMA
    )
