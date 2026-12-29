"""Constants for climate_conductor."""

from __future__ import annotations

from logging import Logger, getLogger

LOGGER: Logger = getLogger(__package__)

DOMAIN = "climate_conductor"

CONF_MATRIX = "matrix"
CONF_RULE_LABEL = "rule_label"
CONF_OCCUPANCY = "occupancy"
CONF_WATCH = "watch"
CONF_HOLD = "unoccupied_hold"
CONF_MARGIN = "preheat_margin"
CONF_FALLBACK_RATE = "fallback_rate"
CONF_AREA = "area"
CONF_CLIMATES = "climates"
CONF_AWAY_CALENDAR = "away_calendar"
CONF_RETURN_HOLD = "return_hold"
CONF_NOTIFY = "notify_unoccupied"

SUBENTRY_ROOM = "room"

MODE_OFF = "off"
MODE_WATCH = "watch"
MODE_ACTIVE = "active"
MODES = [MODE_OFF, MODE_WATCH, MODE_ACTIVE]

DEFAULT_HOLD = 120
DEFAULT_CAP = 180
DEFAULT_MARGIN = 1.25
DEFAULT_FALLBACK_RATE = 60
DEFAULT_RETURN_HOLD = 60

STORAGE_VERSION = 1
