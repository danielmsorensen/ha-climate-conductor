"""Config flow for Climate Conductor."""

from __future__ import annotations

from datetime import date, time, timedelta
from typing import TYPE_CHECKING, Any, cast

import voluptuous as vol
from homeassistant.config_entries import ConfigSubentryFlow, SubentryFlowResult
from homeassistant.const import CONF_NAME
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import condition, selector
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.schema_config_entry_flow import (
    SchemaCommonFlowHandler,
    SchemaConfigFlowHandler,
    SchemaFlowError,
    SchemaFlowFormStep,
)
from homeassistant.helpers.template import Template

from .const import (
    CONF_AREA,
    CONF_AWAY_CALENDAR,
    CONF_CLIMATES,
    CONF_DAY_CALENDAR,
    CONF_DAY_TYPES,
    CONF_DAY_WEEKEND,
    CONF_DAY_WFH,
    CONF_DAY_WORKDAY,
    CONF_FALLBACK_RATE,
    CONF_HOLD,
    CONF_MARGIN,
    CONF_MATRIX,
    CONF_NOTIFY,
    CONF_OCCUPANCY,
    CONF_RETURN_HOLD,
    CONF_RULE_LABEL,
    CONF_STILL_HOME,
    CONF_STILL_HOME_TIME,
    CONF_WATCH,
    CONF_WEEKEND_DAYS,
    CONF_WFH_DAYS,
    DEFAULT_FALLBACK_RATE,
    DEFAULT_HOLD,
    DEFAULT_MARGIN,
    DEFAULT_RETURN_HOLD,
    DEFAULT_STILL_HOME_TIME,
    DOMAIN,
    SUBENTRY_ROOM,
)
from .daytype import WEEKDAYS, DayConfig

if TYPE_CHECKING:
    from collections.abc import Mapping

    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant


def _number(
    minimum: float, maximum: float, step: float, unit: str | None = None
) -> selector.NumberSelector:
    config = selector.NumberSelectorConfig(
        min=minimum, max=maximum, step=step, mode=selector.NumberSelectorMode.BOX
    )
    if unit:
        config["unit_of_measurement"] = unit
    return selector.NumberSelector(config)


SETTINGS_SCHEMA = {
    vol.Required(CONF_MATRIX): selector.EntitySelector(
        selector.EntitySelectorConfig(integration="matrix_helper")
    ),
    vol.Required(CONF_RULE_LABEL): selector.LabelSelector(),
    vol.Optional(CONF_OCCUPANCY, default=[]): selector.ConditionSelector(),
    vol.Optional(CONF_WATCH, default=[]): selector.EntitySelector(
        selector.EntitySelectorConfig(multiple=True)
    ),
    vol.Optional(CONF_HOLD, default=DEFAULT_HOLD): _number(0, 720, 1, "min"),
    vol.Optional(CONF_MARGIN, default=DEFAULT_MARGIN): _number(1, 3, 0.05),
    vol.Optional(CONF_FALLBACK_RATE, default=DEFAULT_FALLBACK_RATE): _number(
        1, 600, 1, "min/°C"
    ),
    vol.Optional(CONF_AWAY_CALENDAR): selector.EntitySelector(
        selector.EntitySelectorConfig(domain="calendar")
    ),
    vol.Optional(CONF_RETURN_HOLD, default=DEFAULT_RETURN_HOLD): _number(
        0, 720, 5, "min"
    ),
    vol.Optional(CONF_NOTIFY, default=False): selector.BooleanSelector(),
}


async def _validate(
    handler: SchemaCommonFlowHandler, user_input: dict[str, Any]
) -> dict[str, Any]:
    """Check the occupancy conditions can actually run."""
    conditions = user_input.get(CONF_OCCUPANCY) or []
    try:
        await condition.async_validate_conditions_config(
            handler.parent_handler.hass, conditions
        )
    except (vol.Invalid, HomeAssistantError) as err:
        msg = "invalid_condition"
        raise SchemaFlowError(msg) from err
    # The selector already parsed the conditions (timedelta, Template...);
    # options are stored as JSON, so turn them back into config values.
    user_input[CONF_OCCUPANCY] = json_safe(conditions)
    return user_input


def json_safe(value: Any) -> Any:
    """Return parsed condition config as JSON-storable config."""
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [json_safe(v) for v in value]
    if isinstance(value, timedelta):
        return str(value)
    if isinstance(value, Template):
        return value.template
    if isinstance(value, (date, time)):  # datetime is a date
        return value.isoformat()
    return value


CONFIG_FLOW = {
    "user": SchemaFlowFormStep(
        vol.Schema({vol.Required(CONF_NAME): selector.TextSelector()}).extend(
            SETTINGS_SCHEMA
        ),
        validate_user_input=_validate,
    )
}
_DAYS = DayConfig()
_WEEKDAYS = selector.SelectSelector(
    selector.SelectSelectorConfig(
        options=list(WEEKDAYS), multiple=True, translation_key="weekday"
    )
)
DAYS_SCHEMA = {
    vol.Optional(CONF_DAY_TYPES, default=list(_DAYS.types)): selector.TextSelector(
        selector.TextSelectorConfig(multiple=True)
    ),
    vol.Optional(CONF_DAY_WORKDAY, default=_DAYS.workday): selector.TextSelector(),
    vol.Optional(CONF_DAY_WFH, default=_DAYS.wfh): selector.TextSelector(),
    vol.Optional(CONF_DAY_WEEKEND, default=_DAYS.weekend): selector.TextSelector(),
    vol.Optional(CONF_WFH_DAYS, default=["tue", "fri"]): _WEEKDAYS,
    vol.Optional(CONF_WEEKEND_DAYS, default=["sat", "sun"]): _WEEKDAYS,
    vol.Optional(CONF_DAY_CALENDAR): selector.EntitySelector(
        selector.EntitySelectorConfig(domain="calendar")
    ),
    vol.Optional(CONF_STILL_HOME, default=[]): selector.EntitySelector(
        selector.EntitySelectorConfig(domain="person", multiple=True)
    ),
    vol.Optional(
        CONF_STILL_HOME_TIME, default=DEFAULT_STILL_HOME_TIME
    ): selector.TimeSelector(),
}

OPTIONS_FLOW = {
    "init": SchemaFlowFormStep(
        vol.Schema(SETTINGS_SCHEMA), validate_user_input=_validate, next_step="days"
    ),
    "days": SchemaFlowFormStep(vol.Schema(DAYS_SCHEMA)),
}


def area_climates(hass: HomeAssistant, area_id: str) -> list[str]:
    """Return an area's Better Thermostat climates, else all its climates."""
    ent_reg = er.async_get(hass)
    dev_reg = dr.async_get(hass)
    found: list[er.RegistryEntry] = []
    for entry in ent_reg.entities.values():
        if entry.domain != "climate" or entry.disabled:
            continue
        area = entry.area_id
        if area is None and entry.device_id:
            device = dev_reg.async_get(entry.device_id)
            area = device.area_id if device else None
        if area == area_id:
            found.append(entry)
    bt = [e.entity_id for e in found if e.platform == "better_thermostat"]
    return sorted(bt or [e.entity_id for e in found])


class RoomSubentryFlow(ConfigSubentryFlow):
    """Add or change a room."""

    def __init__(self) -> None:
        """Start with no area chosen."""
        self._area: str | None = None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Pick the room's area."""
        if user_input is not None:
            area = user_input[CONF_AREA]
            if any(
                s.unique_id == area
                for s in self._get_entry().subentries.values()
                if s.subentry_type == SUBENTRY_ROOM
            ):
                return self.async_abort(reason="already_configured")
            self._area = area
            return await self.async_step_climates()
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({vol.Required(CONF_AREA): selector.AreaSelector()}),
        )

    async def async_step_climates(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Pick the climates the room controls."""
        area = cast("str", self._area)
        if user_input is not None:
            data = {CONF_AREA: area, CONF_CLIMATES: user_input[CONF_CLIMATES]}
            if self.source == "reconfigure":
                return self.async_update_and_abort(
                    self._get_entry(), self._get_reconfigure_subentry(), data=data
                )
            area_entry = ar.async_get(self.hass).async_get_area(area)
            return self.async_create_entry(
                title=area_entry.name if area_entry else area,
                data=data,
                unique_id=area,
            )
        if self.source == "reconfigure":
            suggested = self._get_reconfigure_subentry().data[CONF_CLIMATES]
        else:
            suggested = area_climates(self.hass, area)
        return self.async_show_form(
            step_id="climates",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_CLIMATES, default=suggested
                    ): selector.EntitySelector(
                        selector.EntitySelectorConfig(domain="climate", multiple=True)
                    )
                }
            ),
        )

    async def async_step_reconfigure(
        self, _user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Change a room's climates."""
        self._area = self._get_reconfigure_subentry().data[CONF_AREA]
        return await self.async_step_climates()


class ClimateConductorConfigFlow(SchemaConfigFlowHandler, domain=DOMAIN):
    """Set up a Climate Conductor system."""

    VERSION = 1
    config_flow = CONFIG_FLOW
    options_flow = OPTIONS_FLOW

    def async_config_entry_title(self, options: Mapping[str, Any]) -> str:
        """Use the system name as title."""
        return cast("str", options[CONF_NAME])

    @classmethod
    def async_get_supported_subentry_types(
        cls, _config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Rooms are subentries."""
        return {SUBENTRY_ROOM: RoomSubentryFlow}
