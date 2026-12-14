"""Helpers that create climate_rule-style scripts in tests."""

from __future__ import annotations

from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import label_registry as lr
from homeassistant.setup import async_setup_component


def rule_script(  # noqa: PLR0913
    *,
    active: bool = True,
    profile: str = "Evening",
    priority: int = 50,
    start: str = "00:00:00",
    end: str = "00:00:00",
    preheat: bool = False,
    occupancy: str = "required",
) -> dict:
    """Return a script config answering like the climate_rule blueprint."""
    return {
        "sequence": [
            {
                "variables": {
                    "result": {
                        "active": active,
                        "name": "{{ state_attr(this.entity_id, 'friendly_name') }}",
                        "entity_id": "{{ this.entity_id }}",
                        "profile": profile,
                        "priority": priority,
                        "from": start,
                        "to": end,
                        "preheat": preheat,
                        "occupancy": occupancy,
                    }
                }
            },
            {"stop": "done", "response_variable": "result"},
        ]
    }


async def setup_rules(hass, scripts: dict[str, dict], label: str = "Climate rule"):
    """Set up scripts and give them all the label; return the label id."""
    assert await async_setup_component(hass, "script", {"script": scripts})
    await hass.async_block_till_done()
    label_id = lr.async_get(hass).async_create(label).label_id
    ent_reg = er.async_get(hass)
    for key in scripts:
        ent_reg.async_update_entity(f"script.{key}", labels={label_id})
    return label_id
