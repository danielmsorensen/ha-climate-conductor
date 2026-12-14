from homeassistant.config_entries import ConfigEntryState


async def test_setup_unload(hass, system_entry):
    system_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(system_entry.entry_id)
    await hass.async_block_till_done()
    assert system_entry.state is ConfigEntryState.LOADED

    assert await hass.config_entries.async_unload(system_entry.entry_id)
    assert system_entry.state is ConfigEntryState.NOT_LOADED
