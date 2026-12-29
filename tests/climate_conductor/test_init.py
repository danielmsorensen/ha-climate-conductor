from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import device_registry as dr

from custom_components.climate_conductor.const import DOMAIN


async def test_setup_unload(hass, system_entry):
    system_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(system_entry.entry_id)
    await hass.async_block_till_done()
    assert system_entry.state is ConfigEntryState.LOADED

    assert await hass.config_entries.async_unload(system_entry.entry_id)
    assert system_entry.state is ConfigEntryState.NOT_LOADED


async def test_room_devices_link_to_system_without_deprecation(hass, setup, caplog):
    start, _, _ = setup
    conductor = await start()
    assert "via_device" not in caplog.text
    devices = dr.async_get(hass)
    entry_id = conductor.entry.entry_id
    system = devices.async_get_device_by_identifier((DOMAIN, entry_id), entry_id)
    room = devices.async_get_device_by_identifier(
        (DOMAIN, f"{entry_id}_living"), entry_id
    )
    assert room.via_device_id == system.id
