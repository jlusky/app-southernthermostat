"""Fixtures for Southern Thermostat Timer tests."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.southern_thermostat_timer.const import (
    CONF_DEFAULT_DURATION,
    CONF_HIDE_SOURCE,
    CONF_RUN_FAN_MODE,
    CONF_SOURCE,
    DOMAIN,
)

SOURCE = "climate.upstairs"
SOURCE_ATTRS = {
    "hvac_modes": ["off", "heat", "cool", "heat_cool"],
    "fan_modes": ["Auto low", "Low"],
    "fan_mode": "Auto low",
    "current_temperature": 70,
    "temperature": 68,
    "min_temp": 45,
    "max_temp": 95,
    "hvac_action": "idle",
    "supported_features": 1 | 8 | 128 | 256,
    "friendly_name": "Upstairs",
}


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Enable custom integrations in every test."""
    return


def set_source(hass: HomeAssistant, state: str = "heat", **attrs) -> None:
    """Set the wrapped thermostat's state."""
    hass.states.async_set(SOURCE, state, {**SOURCE_ATTRS, **attrs})


@pytest.fixture
def config_entry() -> MockConfigEntry:
    """Return a config entry for the wrapped thermostat."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="Upstairs Southern",
        data={CONF_SOURCE: SOURCE},
        options={
            CONF_RUN_FAN_MODE: "Low",
            CONF_HIDE_SOURCE: True,
            CONF_DEFAULT_DURATION: {"minutes": 30},
        },
    )


@pytest.fixture
async def setup_entry(hass: HomeAssistant, config_entry: MockConfigEntry):
    """Set up the integration with a fake source thermostat."""
    assert await async_setup_component(hass, "homeassistant", {})
    set_source(hass)
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    return config_entry
