"""Tests for the Southern Thermostat Timer config flow."""

from __future__ import annotations

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er

from custom_components.southern_thermostat_timer.const import DOMAIN

from .conftest import SOURCE, set_source


def entry_options(hass: HomeAssistant) -> dict:
    """Return the options of the only Southern Thermostat Timer entry."""
    return dict(hass.config_entries.async_entries(DOMAIN)[0].options)


async def test_user_flow(
    hass: HomeAssistant, entity_registry: er.EntityRegistry
) -> None:
    """A thermostat with fan modes can be wrapped."""
    source_entry = entity_registry.async_get_or_create(
        "climate", "test", "upstairs", suggested_object_id="upstairs"
    )
    assert source_entry.entity_id == SOURCE
    set_source(hass)

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"source": SOURCE}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "fan"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            "run_fan_mode": "Low",
            "hide_source": True,
            "run_when_off": False,
            "default_duration": {"minutes": 45},
            "min_runtime": 10,
            "timer_durations": ["30", "15", "90"],
            "replace_source": False,
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Upstairs"
    assert result["data"] == {"source": source_entry.id}
    await hass.async_block_till_done()

    assert (
        entity_registry.async_get(SOURCE).hidden_by is er.RegistryEntryHider.INTEGRATION
    )
    assert hass.states.get("number.upstairs_fan_timer_duration").state == "45.0"
    assert hass.states.get("number.upstairs_minimum_runtime_per_hour").state == "10.0"
    assert entry_options(hass)["run_when_off"] is False
    assert entry_options(hass)["timer_durations"] == [15, 30, 90]

    entry = hass.config_entries.async_entries(DOMAIN)[0]
    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert entity_registry.async_get(SOURCE).hidden_by is None


async def test_no_fan_modes(hass: HomeAssistant) -> None:
    """A thermostat without fan modes is refused."""
    hass.states.async_set(
        SOURCE, "heat", {"hvac_modes": ["heat"], "supported_features": 1}
    )
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"source": SOURCE}
    )
    assert result["errors"] == {"source": "no_fan_modes"}


async def test_invalid_default_duration(hass: HomeAssistant) -> None:
    """A default duration over 24 hours is refused with a form error."""
    set_source(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"source": SOURCE}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            "run_fan_mode": "Low",
            "hide_source": True,
            "run_when_off": False,
            "default_duration": {"hours": 25},
            "min_runtime": 0,
        },
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"default_duration": "invalid_duration"}


async def test_invalid_timer_durations(hass: HomeAssistant) -> None:
    """Timer durations that are not whole minutes in range are refused."""
    set_source(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"source": SOURCE}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            "run_fan_mode": "Low",
            "hide_source": True,
            "run_when_off": False,
            "default_duration": {"minutes": 30},
            "min_runtime": 0,
            "timer_durations": ["15", "soon"],
        },
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"timer_durations": "invalid_timer_durations"}
