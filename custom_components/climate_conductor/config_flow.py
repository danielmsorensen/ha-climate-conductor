"""Config flow for Climate Conductor."""

from __future__ import annotations

from homeassistant.config_entries import ConfigFlow

from .const import DOMAIN


class ClimateConductorConfigFlow(ConfigFlow, domain=DOMAIN):
    """Set up a Climate Conductor system."""

    VERSION = 1
