"""Tests for the new thermostat taking over the original's entity ID."""

from __future__ import annotations

from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.southern_thermostat_timer.const import (
    CONF_HIDE_SOURCE,
    CONF_REPLACE_SOURCE,
    CONF_RUN_FAN_MODE,
    CONF_SOURCE,
    DOMAIN,
)

from .conftest import SOURCE_ATTRS

SOURCE = "climate.upstairs"
MOVED = "climate.upstairs_original"


@pytest.fixture
async def source_entry(
    hass: HomeAssistant, entity_registry: er.EntityRegistry
) -> er.RegistryEntry:
    """Register a source thermostat whose state follows entity ID renames."""
    assert await async_setup_component(hass, "homeassistant", {})
    registry_entry = entity_registry.async_get_or_create(
        "climate", "test", "upstairs", suggested_object_id="upstairs"
    )
    hass.states.async_set(SOURCE, "heat", SOURCE_ATTRS)

    @callback
    def _follow_rename(event: Event[er.EventEntityRegistryUpdatedData]) -> None:
        # A real entity moves its state when its entity ID is renamed.
        data = event.data
        if data["action"] != "update" or "old_entity_id" not in data:
            return
        entry = entity_registry.async_get(data["entity_id"])
        if entry is None or entry.platform != "test":
            return
        if (state := hass.states.get(data["old_entity_id"])) is not None:
            hass.states.async_remove(data["old_entity_id"])
            hass.states.async_set(data["entity_id"], state.state, state.attributes)

    hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, _follow_rename)
    return registry_entry


def _config_entry(source_id: str, replace: bool = True) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title="Upstairs",
        data={CONF_SOURCE: source_id},
        options={
            CONF_RUN_FAN_MODE: "Low",
            CONF_HIDE_SOURCE: True,
            CONF_REPLACE_SOURCE: replace,
        },
    )


async def test_takes_over_entity_id(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    source_entry: er.RegistryEntry,
) -> None:
    """The new thermostat gets the original's entity ID; removal undoes it."""
    entry = _config_entry(source_entry.id)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entity_registry.async_get(source_entry.id).entity_id == MOVED
    assert entity_registry.async_get(SOURCE).platform == DOMAIN
    state = hass.states.get(SOURCE)
    assert state.state == "heat"
    assert state.attributes["fan_timer_durations"] == [15, 60, 120, 240]
    assert "Low for 1 hour" in state.attributes["fan_modes"]
    assert hass.states.get(MOVED).state == "heat"

    # A reload keeps it as it is.
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entity_registry.async_get(source_entry.id).entity_id == MOVED
    assert entity_registry.async_get(SOURCE).platform == DOMAIN

    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    restored = entity_registry.async_get(source_entry.id)
    assert restored.entity_id == SOURCE
    assert restored.hidden_by is None
    assert hass.states.get(SOURCE).attributes.get("fan_timer_durations") is None


async def test_turning_off_gives_entity_id_back(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    source_entry: er.RegistryEntry,
) -> None:
    """Turning the option off gives the original its entity ID back."""
    entry = _config_entry(source_entry.id)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_REPLACE_SOURCE: False}
    )
    await hass.async_block_till_done()

    assert entity_registry.async_get(source_entry.id).entity_id == SOURCE
    climate_id = entity_registry.async_get_entity_id(
        "climate", DOMAIN, f"{entry.entry_id}_climate"
    )
    assert climate_id == "climate.upstairs_timer"
    assert hass.states.get(climate_id).attributes["fan_timer_durations"]
    assert hass.states.get(SOURCE).attributes.get("fan_timer_durations") is None


async def test_option_off_leaves_entity_ids(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    source_entry: er.RegistryEntry,
) -> None:
    """With the option off, the original keeps its entity ID."""
    entry = _config_entry(source_entry.id, replace=False)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entity_registry.async_get(source_entry.id).entity_id == SOURCE
