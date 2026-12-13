"""Tests for the Southern Thermostat fan timer."""

from __future__ import annotations

from datetime import timedelta

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
import pytest
from pytest_homeassistant_custom_component.common import (
    async_fire_time_changed,
    async_mock_service,
)

from .conftest import SOURCE, set_source

CLIMATE = "climate.upstairs_southern"
SWITCH = "switch.upstairs_southern_fan_timer"
NUMBER = "number.upstairs_southern_fan_timer_duration"
SENSOR = "sensor.upstairs_southern_fan_timer_ends"


async def test_entities_mirror_source(hass: HomeAssistant, setup_entry) -> None:
    """The new thermostat shows the source's state and the timer entities exist."""
    state = hass.states.get(CLIMATE)
    assert state.state == "heat"
    assert state.attributes["fan_mode"] == "Auto low"
    assert state.attributes["fan_modes"] == ["Auto low", "Low"]
    assert state.attributes["current_temperature"] == 70
    assert state.attributes["temperature"] == 68
    assert state.attributes["fan_timer_active"] is False
    assert hass.states.get(SWITCH).state == "off"
    assert hass.states.get(NUMBER).state == "30.0"
    assert hass.states.get(SENSOR).state == "unknown"

    set_source(hass, "cool", temperature=74)
    await hass.async_block_till_done()
    state = hass.states.get(CLIMATE)
    assert state.state == "cool"
    assert state.attributes["temperature"] == 74

    hass.states.async_set(SOURCE, "unavailable")
    await hass.async_block_till_done()
    assert hass.states.get(CLIMATE).state == "unavailable"


async def test_actions_forwarded(hass: HomeAssistant, setup_entry) -> None:
    """Thermostat actions are passed on to the source."""
    temp_calls = async_mock_service(hass, "climate", "set_temperature")
    mode_calls = async_mock_service(hass, "climate", "set_hvac_mode")
    await hass.services.async_call(
        "climate",
        "set_temperature",
        {"entity_id": CLIMATE, "temperature": 66},
        blocking=True,
    )
    await hass.services.async_call(
        "climate",
        "set_hvac_mode",
        {"entity_id": CLIMATE, "hvac_mode": "cool"},
        blocking=True,
    )
    assert temp_calls[-1].data == {"entity_id": SOURCE, "temperature": 66}
    assert mode_calls[-1].data == {"entity_id": SOURCE, "hvac_mode": "cool"}


async def test_timer_runs_and_restores(
    hass: HomeAssistant, setup_entry, freezer: FrozenDateTimeFactory
) -> None:
    """Starting the timer turns the fan on; it goes back to auto at the end."""
    calls = async_mock_service(hass, "climate", "set_fan_mode")

    await hass.services.async_call(
        "southern_thermostat",
        "start_fan_timer",
        {"entity_id": CLIMATE, "duration": {"minutes": 10}},
        blocking=True,
    )
    assert calls[-1].data == {"entity_id": SOURCE, "fan_mode": "Low"}
    set_source(hass, fan_mode="Low")
    await hass.async_block_till_done()

    assert hass.states.get(SWITCH).state == "on"
    assert hass.states.get(SENSOR).state != "unknown"
    climate = hass.states.get(CLIMATE)
    assert climate.attributes["fan_timer_active"] is True
    assert climate.attributes["fan_timer_restore_fan_mode"] == "Auto low"

    # Unrelated source updates do not stop the timer.
    set_source(hass, fan_mode="Low", current_temperature=71)
    await hass.async_block_till_done()
    assert hass.states.get(SWITCH).state == "on"

    freezer.tick(timedelta(minutes=10, seconds=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    assert calls[-1].data == {"entity_id": SOURCE, "fan_mode": "Auto low"}
    assert hass.states.get(SWITCH).state == "off"
    assert hass.states.get(SENSOR).state == "unknown"


async def test_restart_keeps_original_mode(
    hass: HomeAssistant, setup_entry, freezer: FrozenDateTimeFactory
) -> None:
    """Extending a running timer still restores the mode from before it began."""
    calls = async_mock_service(hass, "climate", "set_fan_mode")
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": SWITCH}, blocking=True
    )
    set_source(hass, fan_mode="Low")
    await hass.async_block_till_done()

    freezer.tick(timedelta(minutes=20))
    await hass.services.async_call(
        "southern_thermostat",
        "start_fan_timer",
        {"entity_id": CLIMATE, "duration": {"minutes": 30}},
        blocking=True,
    )
    freezer.tick(timedelta(minutes=15))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(SWITCH).state == "on"

    freezer.tick(timedelta(minutes=16))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(SWITCH).state == "off"
    assert calls[-1].data["fan_mode"] == "Auto low"


async def test_switch_off_restores_now(hass: HomeAssistant, setup_entry) -> None:
    """Turning the switch off ends the timer and restores the fan mode."""
    calls = async_mock_service(hass, "climate", "set_fan_mode")
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": SWITCH}, blocking=True
    )
    set_source(hass, fan_mode="Low")
    await hass.async_block_till_done()

    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": SWITCH}, blocking=True
    )
    assert calls[-1].data["fan_mode"] == "Auto low"
    assert hass.states.get(SWITCH).state == "off"


async def test_cancel_without_restore(hass: HomeAssistant, setup_entry) -> None:
    """cancel_fan_timer with restore false leaves the fan running."""
    calls = async_mock_service(hass, "climate", "set_fan_mode")
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": SWITCH}, blocking=True
    )
    set_source(hass, fan_mode="Low")
    await hass.async_block_till_done()

    await hass.services.async_call(
        "southern_thermostat",
        "cancel_fan_timer",
        {"entity_id": CLIMATE, "restore": False},
        blocking=True,
    )
    assert len(calls) == 1
    assert hass.states.get(SWITCH).state == "off"


async def test_manual_change_cancels(
    hass: HomeAssistant, setup_entry, freezer: FrozenDateTimeFactory
) -> None:
    """A fan mode change at the thermostat during the timer wins."""
    calls = async_mock_service(hass, "climate", "set_fan_mode")
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": SWITCH}, blocking=True
    )
    set_source(hass, fan_mode="Low")
    await hass.async_block_till_done()

    set_source(hass, fan_mode="Auto low")
    await hass.async_block_till_done()
    assert hass.states.get(SWITCH).state == "off"

    freezer.tick(timedelta(hours=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert len(calls) == 1


async def test_duration_number(
    hass: HomeAssistant, setup_entry, freezer: FrozenDateTimeFactory
) -> None:
    """The duration entity sets how long the switch runs the fan."""
    calls = async_mock_service(hass, "climate", "set_fan_mode")
    await hass.services.async_call(
        "number", "set_value", {"entity_id": NUMBER, "value": 5}, blocking=True
    )
    assert hass.states.get(NUMBER).state == "5.0"
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": SWITCH}, blocking=True
    )
    set_source(hass, fan_mode="Low")
    await hass.async_block_till_done()

    freezer.tick(timedelta(minutes=5, seconds=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(SWITCH).state == "off"
    assert calls[-1].data["fan_mode"] == "Auto low"


async def test_invalid_fan_mode(hass: HomeAssistant, setup_entry) -> None:
    """An unknown fan mode is refused."""
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            "southern_thermostat",
            "start_fan_timer",
            {"entity_id": CLIMATE, "fan_mode": "Turbo"},
            blocking=True,
        )


async def test_restore_waits_for_unavailable_source(
    hass: HomeAssistant, setup_entry, freezer: FrozenDateTimeFactory
) -> None:
    """If the thermostat is offline when the timer ends, restore when it is back."""
    calls = async_mock_service(hass, "climate", "set_fan_mode")
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": SWITCH}, blocking=True
    )
    set_source(hass, fan_mode="Low")
    await hass.async_block_till_done()

    hass.states.async_set(SOURCE, "unavailable")
    freezer.tick(timedelta(minutes=31))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert len(calls) == 1

    set_source(hass, fan_mode="Low")
    await hass.async_block_till_done()
    assert calls[-1].data["fan_mode"] == "Auto low"


async def test_timer_survives_reload(
    hass: HomeAssistant, setup_entry, freezer: FrozenDateTimeFactory
) -> None:
    """A running timer resumes after the entry reloads."""
    calls = async_mock_service(hass, "climate", "set_fan_mode")
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": SWITCH}, blocking=True
    )
    set_source(hass, fan_mode="Low")
    await hass.async_block_till_done()

    freezer.tick(timedelta(seconds=5))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_reload(setup_entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(SWITCH).state == "on"

    freezer.tick(timedelta(minutes=31))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(SWITCH).state == "off"
    assert calls[-1].data["fan_mode"] == "Auto low"
