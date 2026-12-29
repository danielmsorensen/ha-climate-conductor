"""The Climate Conductor integration."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr

from . import services
from .const import DOMAIN
from .coordinator import Conductor

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.typing import ConfigType

type ConductorEntry = ConfigEntry[Conductor]

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.DATETIME,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]


CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, _config: ConfigType) -> bool:
    """Register the actions."""
    services.async_register(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConductorEntry) -> bool:
    """Set up a Climate Conductor system from a config entry."""
    conductor = Conductor(hass, entry)
    entry.runtime_data = conductor
    # Created first, so room devices can link to it.
    conductor.device_id = (
        dr.async_get(hass)
        .async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={(DOMAIN, entry.entry_id)},
            name=conductor.name,
        )
        .id
    )
    # Days first, so the day selects never start out unknown.
    await conductor.days.async_start()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    await conductor.async_start()
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def _async_reload(hass: HomeAssistant, entry: ConductorEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConductorEntry) -> bool:
    """Unload a Climate Conductor system."""
    await entry.runtime_data.async_stop()
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
