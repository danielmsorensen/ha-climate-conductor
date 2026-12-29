from custom_components.climate_conductor.diagnostics import (
    async_get_config_entry_diagnostics,
)


async def test_diagnostics(hass, setup):
    start, _, _ = setup
    conductor = await start()
    diag = await async_get_config_entry_diagnostics(hass, conductor.entry)
    assert diag["mode"] == "watch"
    assert diag["options"]["matrix"] == "matrix_helper.climate_profiles"
    assert diag["rooms"] == {
        "living": ["climate.living"],
        "bedroom": ["climate.bedroom"],
    }
    assert diag["plan"]["rooms"]["living"] == {
        "value": 21.0,
        "rule": "evening",
        "reason": "window",
        "until": None,
    }
    assert diag["plan"]["active"] == ["evening"]
    assert diag["errors"] == []
