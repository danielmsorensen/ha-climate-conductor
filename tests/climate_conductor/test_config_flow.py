import json

from homeassistant import config_entries
from homeassistant.const import CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.climate_conductor.const import (
    CONF_AREA,
    CONF_CLIMATES,
    CONF_DAY_CALENDAR,
    CONF_DAY_TYPES,
    CONF_DAY_WFH,
    CONF_DAY_WORKDAY,
    CONF_FALLBACK_RATE,
    CONF_HOLD,
    CONF_MARGIN,
    CONF_MATRIX,
    CONF_OCCUPANCY,
    CONF_RULE_LABEL,
    CONF_STILL_HOME,
    CONF_STILL_HOME_TIME,
    CONF_WFH_DAYS,
    DOMAIN,
    SUBENTRY_ROOM,
)

from .conftest import LABEL, MATRIX

USER_INPUT = {CONF_NAME: "Home", CONF_MATRIX: MATRIX, CONF_RULE_LABEL: LABEL}


async def test_user_flow_creates_entry(hass):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], USER_INPUT
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Home"
    options = result["options"]
    assert options[CONF_MATRIX] == MATRIX
    assert options[CONF_RULE_LABEL] == LABEL
    assert options[CONF_HOLD] == 120
    assert options[CONF_MARGIN] == 1.25
    assert options[CONF_FALLBACK_RATE] == 60


async def test_invalid_occupancy_condition(hass):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    bad = [
        {
            "condition": "device",
            "device_id": "missing",
            "domain": "light",
            "type": "is_on",
            "entity_id": "light.x",
        }
    ]
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**USER_INPUT, CONF_OCCUPANCY: bad}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_condition"}


async def test_options_flow_updates(hass, system_entry):
    system_entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(system_entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_MATRIX: MATRIX, CONF_RULE_LABEL: LABEL, CONF_HOLD: 90}
    )
    assert result["step_id"] == "days"
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert system_entry.options[CONF_HOLD] == 90
    assert system_entry.options[CONF_DAY_TYPES] == [
        "Workday",
        "WFH",
        "Weekend",
        "Holiday",
    ]
    assert system_entry.options[CONF_WFH_DAYS] == ["tue", "fri"]


async def test_options_flow_days(hass, system_entry):
    system_entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(system_entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_MATRIX: MATRIX, CONF_RULE_LABEL: LABEL}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            CONF_DAY_TYPES: ["Office", "Home"],
            CONF_DAY_WORKDAY: "Office",
            CONF_DAY_WFH: "Home",
            CONF_WFH_DAYS: [],
            CONF_DAY_CALENDAR: "calendar.days",
            CONF_STILL_HOME: ["person.a"],
            CONF_STILL_HOME_TIME: "07:30:00",
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    opts = system_entry.options
    assert opts[CONF_DAY_TYPES] == ["Office", "Home"]
    assert opts[CONF_DAY_CALENDAR] == "calendar.days"
    assert opts[CONF_STILL_HOME_TIME] == "07:30:00"
    assert opts[CONF_WFH_DAYS] == []


def _area_with_climates(hass):
    area = ar.async_get(hass).async_create("Bedroom")
    ent_reg = er.async_get(hass)
    bt = ent_reg.async_get_or_create("climate", "better_thermostat", "bt1")
    trv = ent_reg.async_get_or_create("climate", "wiser", "trv1")
    ent_reg.async_update_entity(bt.entity_id, area_id=area.id)
    ent_reg.async_update_entity(trv.entity_id, area_id=area.id)
    return area, bt.entity_id, trv.entity_id


async def _start_room(hass, entry):
    return await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_ROOM),
        context={"source": config_entries.SOURCE_USER},
    )


async def test_room_subentry_suggests_bt_climates(hass, system_entry):
    system_entry.add_to_hass(hass)
    area, bt, _trv = _area_with_climates(hass)
    result = await _start_room(hass, system_entry)
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_AREA: area.id}
    )
    assert result["step_id"] == "climates"
    key = next(k for k in result["data_schema"].schema if k == CONF_CLIMATES)
    assert key.default() == [bt]
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_CLIMATES: [bt]}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    sub = next(iter(system_entry.subentries.values()))
    assert sub.title == "Bedroom"
    assert sub.unique_id == area.id
    assert sub.data == {CONF_AREA: area.id, CONF_CLIMATES: [bt]}


async def test_room_falls_back_to_all_climates(hass, system_entry):
    system_entry.add_to_hass(hass)
    area = ar.async_get(hass).async_create("Office")
    ent_reg = er.async_get(hass)
    trv = ent_reg.async_get_or_create("climate", "wiser", "trv2")
    ent_reg.async_update_entity(trv.entity_id, area_id=area.id)
    result = await _start_room(hass, system_entry)
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_AREA: area.id}
    )
    key = next(k for k in result["data_schema"].schema if k == CONF_CLIMATES)
    assert key.default() == [trv.entity_id]


async def test_room_duplicate_aborts(hass):
    area = ar.async_get(hass).async_create("Kitchen")
    entry = MockConfigEntry(
        domain=DOMAIN,
        options=USER_INPUT,
        subentries_data=[
            {
                "data": {CONF_AREA: area.id, CONF_CLIMATES: []},
                "subentry_type": SUBENTRY_ROOM,
                "title": "Kitchen",
                "unique_id": area.id,
            }
        ],
    )
    entry.add_to_hass(hass)
    result = await _start_room(hass, entry)
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_AREA: area.id}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_room_reconfigure(hass):
    area = ar.async_get(hass).async_create("Den")
    entry = MockConfigEntry(
        domain=DOMAIN,
        options=USER_INPUT,
        subentries_data=[
            {
                "data": {CONF_AREA: area.id, CONF_CLIMATES: ["climate.a"]},
                "subentry_id": "den",
                "subentry_type": SUBENTRY_ROOM,
                "title": "Den",
                "unique_id": area.id,
            }
        ],
    )
    entry.add_to_hass(hass)
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_ROOM),
        context={"source": config_entries.SOURCE_RECONFIGURE, "subentry_id": "den"},
    )
    assert result["step_id"] == "climates"
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_CLIMATES: ["climate.b"]}
    )
    assert result["reason"] == "reconfigure_successful"
    assert entry.subentries["den"].data[CONF_CLIMATES] == ["climate.b"]


async def test_occupancy_with_for_is_json_safe(hass):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    occupancy = [
        {
            "condition": "or",
            "conditions": [
                {
                    "condition": "state",
                    "entity_id": "person.a",
                    "state": "home",
                    "for": {"minutes": 2},
                },
                {
                    "condition": "template",
                    "value_template": "{{ is_state('person.b', 'home') }}",
                },
            ],
        }
    ]
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**USER_INPUT, CONF_OCCUPANCY: occupancy}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    stored = result["options"][CONF_OCCUPANCY]
    json.dumps(stored)
    inner = stored[0]["conditions"]
    assert inner[0]["for"] == "0:02:00"
    assert inner[1]["value_template"] == "{{ is_state('person.b', 'home') }}"
