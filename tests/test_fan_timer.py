"""Tests for the Southern Thermostat Timer fan timer."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from unittest.mock import patch

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.entity_component import async_update_entity
from homeassistant.util import dt as dt_util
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
    assert state.attributes["fan_modes"] == [
        "Auto low",
        "Low",
        "Low for 15 min",
        "Low for 1 hour",
        "Low for 2 hours",
        "Low for 4 hours",
    ]
    assert state.attributes["fan_timer_durations"] == [15, 60, 120, 240]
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
    # Mocking the climate actions would also catch calls to our own entity,
    # so call the entity's methods directly.
    entity = hass.data["climate"].get_entity(CLIMATE)
    temp_calls = async_mock_service(hass, "climate", "set_temperature")
    mode_calls = async_mock_service(hass, "climate", "set_hvac_mode")
    fan_calls = async_mock_service(hass, "climate", "set_fan_mode")
    await entity.async_set_temperature(temperature=66)
    await entity.async_set_hvac_mode("cool")
    await entity.async_set_fan_mode("Low")
    assert temp_calls[-1].data == {"entity_id": SOURCE, "temperature": 66}
    assert mode_calls[-1].data == {"entity_id": SOURCE, "hvac_mode": "cool"}
    assert fan_calls[-1].data == {"entity_id": SOURCE, "fan_mode": "Low"}


async def test_timer_runs_and_restores(
    hass: HomeAssistant, setup_entry, freezer: FrozenDateTimeFactory
) -> None:
    """Starting the timer turns the fan on; it goes back to auto at the end."""
    calls = async_mock_service(hass, "climate", "set_fan_mode")

    await hass.services.async_call(
        "southern_thermostat_timer",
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
        "southern_thermostat_timer",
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
        "southern_thermostat_timer",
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
            "southern_thermostat_timer",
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


MIN_RUNTIME = "number.upstairs_southern_minimum_runtime_per_hour"
RUNTIME = "sensor.upstairs_southern_runtime_this_hour"


def _top_of_next_hour():
    now = dt_util.now()
    return (now + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)


async def _move_to(hass: HomeAssistant, freezer: FrozenDateTimeFactory, moment):
    freezer.move_to(moment)
    async_fire_time_changed(hass, moment)
    await hass.async_block_till_done()


async def _set_min_runtime(hass: HomeAssistant, minutes: float) -> None:
    await hass.services.async_call(
        "number",
        "set_value",
        {"entity_id": MIN_RUNTIME, "value": minutes},
        blocking=True,
    )


async def test_hourly_minimum_runs_fan_every_quiet_hour(
    hass: HomeAssistant, setup_entry, freezer: FrozenDateTimeFactory
) -> None:
    """A quiet hour gets a make-up run, and the make-up run does not count."""
    calls = async_mock_service(hass, "climate", "set_fan_mode")
    hour = _top_of_next_hour()
    await _move_to(hass, freezer, hour + timedelta(minutes=1))
    await _set_min_runtime(hass, 10)

    await _move_to(hass, freezer, hour + timedelta(hours=1))
    assert calls[-1].data == {"entity_id": SOURCE, "fan_mode": "Low"}
    assert hass.states.get(SWITCH).state == "on"
    set_source(hass, fan_mode="Low", hvac_action="fan")
    await hass.async_block_till_done()

    await _move_to(hass, freezer, hour + timedelta(hours=1, minutes=10, seconds=1))
    assert calls[-1].data["fan_mode"] == "Auto low"
    assert hass.states.get(SWITCH).state == "off"
    set_source(hass, fan_mode="Auto low", hvac_action="idle")
    await hass.async_block_till_done()

    # The make-up run belonged to the previous hour, so this hour is short too.
    await _move_to(hass, freezer, hour + timedelta(hours=2))
    assert len(calls) == 3
    assert calls[-1].data["fan_mode"] == "Low"


async def test_hourly_minimum_met_by_hvac(
    hass: HomeAssistant, setup_entry, freezer: FrozenDateTimeFactory
) -> None:
    """Heating for longer than the minimum means no make-up run."""
    calls = async_mock_service(hass, "climate", "set_fan_mode")
    hour = _top_of_next_hour()
    await _move_to(hass, freezer, hour + timedelta(minutes=1))
    await _set_min_runtime(hass, 10)

    set_source(hass, hvac_action="heating")
    await hass.async_block_till_done()
    await _move_to(hass, freezer, hour + timedelta(minutes=16))
    set_source(hass, hvac_action="idle")
    await hass.async_block_till_done()
    await _move_to(hass, freezer, hour + timedelta(minutes=20))
    await async_update_entity(hass, RUNTIME)
    assert float(hass.states.get(RUNTIME).state) == 15.0

    await _move_to(hass, freezer, hour + timedelta(hours=1))
    assert calls == []
    assert hass.states.get(SWITCH).state == "off"


async def test_hourly_minimum_short_hvac_run(
    hass: HomeAssistant, setup_entry, freezer: FrozenDateTimeFactory
) -> None:
    """Heating for less than the minimum still gets a make-up run."""
    calls = async_mock_service(hass, "climate", "set_fan_mode")
    hour = _top_of_next_hour()
    await _move_to(hass, freezer, hour + timedelta(minutes=1))
    await _set_min_runtime(hass, 10)

    set_source(hass, hvac_action="cooling")
    await hass.async_block_till_done()
    await _move_to(hass, freezer, hour + timedelta(minutes=6))
    set_source(hass, hvac_action="idle")
    await hass.async_block_till_done()

    await _move_to(hass, freezer, hour + timedelta(hours=1))
    assert calls[-1].data["fan_mode"] == "Low"


async def test_hourly_minimum_off_by_default(
    hass: HomeAssistant, setup_entry, freezer: FrozenDateTimeFactory
) -> None:
    """With the minimum at 0, nothing happens at the top of the hour."""
    calls = async_mock_service(hass, "climate", "set_fan_mode")
    assert hass.states.get(MIN_RUNTIME).state == "0"
    await _move_to(hass, freezer, _top_of_next_hour())
    assert calls == []


async def test_hourly_minimum_leaves_user_timer_alone(
    hass: HomeAssistant, setup_entry, freezer: FrozenDateTimeFactory
) -> None:
    """A timer someone started is not cut short or replaced."""
    calls = async_mock_service(hass, "climate", "set_fan_mode")
    hour = _top_of_next_hour()
    await _move_to(hass, freezer, hour - timedelta(minutes=2))
    await _set_min_runtime(hass, 10)
    await hass.services.async_call(
        "southern_thermostat_timer",
        "start_fan_timer",
        {"entity_id": CLIMATE, "duration": {"minutes": 45}},
        blocking=True,
    )
    await _move_to(hass, freezer, hour)
    assert len(calls) == 1
    assert hass.states.get(SWITCH).state == "on"


async def test_hourly_minimum_skipped_when_off(
    hass: HomeAssistant, setup_entry, freezer: FrozenDateTimeFactory
) -> None:
    """By default the minimum does not run while the thermostat is off."""
    calls = async_mock_service(hass, "climate", "set_fan_mode")
    hour = _top_of_next_hour()
    await _move_to(hass, freezer, hour + timedelta(minutes=1))
    await _set_min_runtime(hass, 10)
    set_source(hass, "off", hvac_action="off")
    await hass.async_block_till_done()

    await _move_to(hass, freezer, hour + timedelta(hours=1))
    assert calls == []


async def test_hourly_minimum_runs_when_off_if_checked(
    hass: HomeAssistant, setup_entry, freezer: FrozenDateTimeFactory
) -> None:
    """With run_when_off checked, the minimum runs while the thermostat is off."""
    hass.config_entries.async_update_entry(
        setup_entry, options={**setup_entry.options, "run_when_off": True}
    )
    await hass.async_block_till_done()
    calls = async_mock_service(hass, "climate", "set_fan_mode")
    hour = _top_of_next_hour()
    await _move_to(hass, freezer, hour + timedelta(minutes=1))
    await _set_min_runtime(hass, 10)
    set_source(hass, "off", hvac_action="off")
    await hass.async_block_till_done()

    await _move_to(hass, freezer, hour + timedelta(hours=1))
    assert calls[-1].data == {"entity_id": SOURCE, "fan_mode": "Low"}


async def test_reload_right_after_start(hass: HomeAssistant, setup_entry) -> None:
    """A reload before the delayed save still keeps the running timer."""
    async_mock_service(hass, "climate", "set_fan_mode")
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": SWITCH}, blocking=True
    )
    assert await hass.config_entries.async_reload(setup_entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(SWITCH).state == "on"


async def test_failed_restart_keeps_timer(hass: HomeAssistant, setup_entry) -> None:
    """If restarting fails, the running timer and its return mode are kept."""
    async_mock_service(hass, "climate", "set_fan_mode")
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": SWITCH}, blocking=True
    )
    set_source(hass, fan_mode="Low")
    await hass.async_block_till_done()
    ends_at = hass.states.get(SENSOR).state

    async def _fail(call: ServiceCall) -> None:
        raise HomeAssistantError("thermostat did not respond")

    hass.services.async_register("climate", "set_fan_mode", _fail)
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "southern_thermostat_timer",
            "start_fan_timer",
            {"entity_id": CLIMATE, "fan_mode": "Auto low", "duration": {"hours": 2}},
            blocking=True,
        )
    assert hass.states.get(SWITCH).state == "on"
    assert hass.states.get(SENSOR).state == ends_at
    climate = hass.states.get(CLIMATE)
    assert climate.attributes["fan_timer_restore_fan_mode"] == "Auto low"


async def test_failed_first_start_clears(hass: HomeAssistant, setup_entry) -> None:
    """If the first start fails, no timer is left running."""

    async def _fail(call: ServiceCall) -> None:
        raise HomeAssistantError("thermostat did not respond")

    hass.services.async_register("climate", "set_fan_mode", _fail)
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "switch", "turn_on", {"entity_id": SWITCH}, blocking=True
        )
    assert hass.states.get(SWITCH).state == "off"


async def test_restore_report_does_not_cancel_new_timer(
    hass: HomeAssistant, setup_entry, freezer: FrozenDateTimeFactory
) -> None:
    """A late report of the previous restore does not stop a newer timer."""
    calls = async_mock_service(hass, "climate", "set_fan_mode")
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": SWITCH}, blocking=True
    )
    set_source(hass, fan_mode="Low")
    await hass.async_block_till_done()

    # The timer ends and restores Auto low, but the thermostat has not
    # reported it yet when a new timer starts.
    freezer.tick(timedelta(minutes=31))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert calls[-1].data["fan_mode"] == "Auto low"
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": SWITCH}, blocking=True
    )
    assert calls[-1].data["fan_mode"] == "Low"

    # An unrelated update while the fan still reports Low comes first.
    set_source(hass, fan_mode="Low", current_temperature=71)
    await hass.async_block_till_done()
    set_source(hass, fan_mode="Auto low", current_temperature=71)
    await hass.async_block_till_done()
    assert hass.states.get(SWITCH).state == "on"
    set_source(hass, fan_mode="Low", current_temperature=71)
    await hass.async_block_till_done()
    assert hass.states.get(SWITCH).state == "on"
    climate = hass.states.get(CLIMATE)
    assert climate.attributes["fan_timer_restore_fan_mode"] == "Auto low"


async def test_horizontal_swing_mirrored(hass: HomeAssistant, setup_entry) -> None:
    """Horizontal swing is mirrored and passed on when the source supports it."""
    set_source(
        hass,
        supported_features=1 | 8 | 128 | 256 | 512,
        swing_horizontal_modes=["off", "on"],
        swing_horizontal_mode="off",
    )
    await hass.async_block_till_done()
    state = hass.states.get(CLIMATE)
    assert state.attributes["swing_horizontal_modes"] == ["off", "on"]
    assert state.attributes["swing_horizontal_mode"] == "off"

    entity = hass.data["climate"].get_entity(CLIMATE)
    calls = async_mock_service(hass, "climate", "set_swing_horizontal_mode")
    await entity.async_set_swing_horizontal_mode("on")
    assert calls[-1].data == {"entity_id": SOURCE, "swing_horizontal_mode": "on"}


async def test_unreported_restore_is_forgotten(
    hass: HomeAssistant, setup_entry, freezer: FrozenDateTimeFactory
) -> None:
    """A restore never reported stops shielding fan mode changes after a while."""
    async_mock_service(hass, "climate", "set_fan_mode")
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": SWITCH}, blocking=True
    )
    set_source(hass, fan_mode="Low")
    await hass.async_block_till_done()
    # Stop sends Auto low, but the thermostat never reports it.
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": SWITCH}, blocking=True
    )

    freezer.tick(timedelta(minutes=5))
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": SWITCH}, blocking=True
    )
    # Someone sets Auto low at the thermostat: that cancels the timer.
    set_source(hass, fan_mode="Auto low")
    await hass.async_block_till_done()
    assert hass.states.get(SWITCH).state == "off"


async def test_remove_restores_fan(hass: HomeAssistant, setup_entry) -> None:
    """Deleting the helper while the timer runs puts the fan mode back."""
    calls = async_mock_service(hass, "climate", "set_fan_mode")
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": SWITCH}, blocking=True
    )
    set_source(hass, fan_mode="Low")
    await hass.async_block_till_done()

    assert await hass.config_entries.async_remove(setup_entry.entry_id)
    await hass.async_block_till_done()
    assert calls[-1].data == {"entity_id": SOURCE, "fan_mode": "Auto low"}


async def test_reload_keeps_unreported_restore(
    hass: HomeAssistant, setup_entry
) -> None:
    """A restore not yet reported still protects a new timer after a reload."""
    calls = async_mock_service(hass, "climate", "set_fan_mode")
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": SWITCH}, blocking=True
    )
    set_source(hass, fan_mode="Low")
    await hass.async_block_till_done()
    # Stop sends Auto low; the thermostat has not reported it yet.
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": SWITCH}, blocking=True
    )
    assert await hass.config_entries.async_reload(setup_entry.entry_id)
    await hass.async_block_till_done()

    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": SWITCH}, blocking=True
    )
    assert calls[-1].data["fan_mode"] == "Low"
    assert (
        hass.states.get(CLIMATE).attributes["fan_timer_restore_fan_mode"] == "Auto low"
    )
    set_source(hass, fan_mode="Auto low")
    await hass.async_block_till_done()
    assert hass.states.get(SWITCH).state == "on"


async def test_failed_restart_after_manual_change_stays_off(
    hass: HomeAssistant, setup_entry
) -> None:
    """A fan mode change during a failing restart is not undone by the rollback."""
    async_mock_service(hass, "climate", "set_fan_mode")
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": SWITCH}, blocking=True
    )
    set_source(hass, fan_mode="Low")
    await hass.async_block_till_done()

    async def _change_then_fail(call: ServiceCall) -> None:
        set_source(
            hass,
            fan_mode="Circulation",
            fan_modes=["Auto low", "Low", "Circulation"],
        )
        for _ in range(5):
            await asyncio.sleep(0)
        raise HomeAssistantError("thermostat did not respond")

    hass.services.async_register("climate", "set_fan_mode", _change_then_fail)
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "southern_thermostat_timer",
            "start_fan_timer",
            {"entity_id": CLIMATE, "fan_mode": "Auto low"},
            blocking=True,
        )
    await hass.async_block_till_done()
    assert hass.states.get(SWITCH).state == "off"


async def test_hourly_minimum_under_a_minute(
    hass: HomeAssistant, setup_entry, freezer: FrozenDateTimeFactory
) -> None:
    """A minimum under one minute still gets a make-up run."""
    calls = async_mock_service(hass, "climate", "set_fan_mode")
    hour = _top_of_next_hour()
    await _move_to(hass, freezer, hour + timedelta(minutes=1))
    await _set_min_runtime(hass, 0.5)

    await _move_to(hass, freezer, hour + timedelta(hours=1))
    assert calls[-1].data == {"entity_id": SOURCE, "fan_mode": "Low"}


async def test_failed_restart_keeps_heating_runtime(
    hass: HomeAssistant, setup_entry, freezer: FrozenDateTimeFactory
) -> None:
    """Heating during a failing restart of a make-up run still counts."""
    calls = async_mock_service(hass, "climate", "set_fan_mode")
    hour = _top_of_next_hour()
    await _move_to(hass, freezer, hour + timedelta(minutes=1))
    await _set_min_runtime(hass, 10)

    # A make-up run starts at the top of the hour and is not counted.
    await _move_to(hass, freezer, hour + timedelta(hours=1))
    assert calls[-1].data["fan_mode"] == "Low"
    set_source(hass, fan_mode="Low", hvac_action="fan")
    await hass.async_block_till_done()

    async def _heat_then_fail(call: ServiceCall) -> None:
        set_source(hass, fan_mode="Low", hvac_action="heating")
        for _ in range(5):
            await asyncio.sleep(0)
        freezer.tick(timedelta(minutes=2))
        raise HomeAssistantError("thermostat did not respond")

    hass.services.async_register("climate", "set_fan_mode", _heat_then_fail)
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "southern_thermostat_timer",
            "start_fan_timer",
            {"entity_id": CLIMATE, "fan_mode": "Auto low"},
            blocking=True,
        )
    await hass.async_block_till_done()
    assert hass.states.get(SWITCH).state == "on"

    await async_update_entity(hass, RUNTIME)
    assert float(hass.states.get(RUNTIME).state) == 2.0


async def test_remove_with_failed_restore_notifies(
    hass: HomeAssistant, setup_entry
) -> None:
    """If the fan mode cannot be put back on removal, the user is told."""
    async_mock_service(hass, "climate", "set_fan_mode")
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": SWITCH}, blocking=True
    )
    set_source(hass, fan_mode="Low")
    await hass.async_block_till_done()

    async def _fail(call: ServiceCall) -> None:
        raise HomeAssistantError("thermostat did not respond")

    hass.services.async_register("climate", "set_fan_mode", _fail)
    with patch(
        "custom_components.southern_thermostat_timer.persistent_notification.async_create"
    ) as create:
        assert await hass.config_entries.async_remove(setup_entry.entry_id)
        await hass.async_block_till_done()
    assert create.call_count == 1
    message = create.call_args.args[1]
    assert SOURCE in message
    assert "Auto low" in message


async def test_unload_during_failing_restart_arms_nothing(
    hass: HomeAssistant, setup_entry, freezer: FrozenDateTimeFactory
) -> None:
    """A restart that fails after the entry unloaded does not re-arm the timer."""
    async_mock_service(hass, "climate", "set_fan_mode")
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": SWITCH}, blocking=True
    )
    set_source(hass, fan_mode="Low")
    await hass.async_block_till_done()

    sent: list[str] = []

    async def _unload_then_fail(call: ServiceCall) -> None:
        sent.append(call.data["fan_mode"])
        if len(sent) == 1:
            await hass.config_entries.async_unload(setup_entry.entry_id)
            raise HomeAssistantError("thermostat did not respond")

    hass.services.async_register("climate", "set_fan_mode", _unload_then_fail)
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "southern_thermostat_timer",
            "start_fan_timer",
            {"entity_id": CLIMATE, "fan_mode": "Auto low", "duration": {"hours": 1}},
            blocking=True,
        )

    # The original timer would have ended after 30 minutes.
    freezer.tick(timedelta(minutes=31))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert sent == ["Auto low"]


async def test_hourly_check_does_not_replace_queued_user_timer(
    hass: HomeAssistant, setup_entry, freezer: FrozenDateTimeFactory
) -> None:
    """A timer started while the hourly check waits keeps its own duration."""
    calls = async_mock_service(hass, "climate", "set_fan_mode")
    hour = _top_of_next_hour()
    await _move_to(hass, freezer, hour - timedelta(minutes=1))
    await _set_min_runtime(hass, 10)

    timer = setup_entry.runtime_data
    # Hold the lock, as an expiry restore would, so both starts queue up.
    await timer._lock.acquire()
    user_start = hass.async_create_task(timer.async_start(timedelta(minutes=30)))
    await asyncio.sleep(0)
    freezer.move_to(hour)
    hourly = hass.async_create_task(timer._async_hourly_check(hour))
    await asyncio.sleep(0)
    timer._lock.release()
    await user_start
    await hourly
    await hass.async_block_till_done()

    assert timer.minimum_run is False
    # The user start runs once the lock is free, at the top of the hour.
    assert timer.ends_at == hour + timedelta(minutes=30)
    assert len(calls) == 1


async def test_timed_fan_mode_starts_timer(
    hass: HomeAssistant, setup_entry, freezer: FrozenDateTimeFactory
) -> None:
    """Picking a timed fan mode runs the fan, then restores the fan mode."""
    entity = hass.data["climate"].get_entity(CLIMATE)
    calls = async_mock_service(hass, "climate", "set_fan_mode")

    await entity.async_set_fan_mode("Low for 1 hour")
    assert calls[-1].data == {"entity_id": SOURCE, "fan_mode": "Low"}
    set_source(hass, fan_mode="Low")
    await hass.async_block_till_done()
    state = hass.states.get(CLIMATE)
    assert state.attributes["fan_mode"] == "Low for 1 hour"
    assert state.attributes["fan_timer_active"] is True
    assert hass.states.get(SWITCH).state == "on"

    freezer.tick(timedelta(hours=1, seconds=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert calls[-1].data["fan_mode"] == "Auto low"
    set_source(hass, fan_mode="Auto low")
    await hass.async_block_till_done()
    assert hass.states.get(CLIMATE).attributes["fan_mode"] == "Auto low"


async def test_plain_fan_mode_stops_timer(hass: HomeAssistant, setup_entry) -> None:
    """Picking a plain fan mode during the timer stops it and keeps that mode."""
    entity = hass.data["climate"].get_entity(CLIMATE)
    calls = async_mock_service(hass, "climate", "set_fan_mode")
    await entity.async_set_fan_mode("Low for 2 hours")
    set_source(hass, fan_mode="Low")
    await hass.async_block_till_done()

    await entity.async_set_fan_mode("Low")
    await hass.async_block_till_done()
    assert calls[-1].data == {"entity_id": SOURCE, "fan_mode": "Low"}
    assert hass.states.get(SWITCH).state == "off"
    assert hass.states.get(CLIMATE).attributes["fan_mode"] == "Low"


async def test_other_duration_shows_as_fan_mode(
    hass: HomeAssistant, setup_entry
) -> None:
    """A timer started for an unlisted duration still shows as a fan mode."""
    async_mock_service(hass, "climate", "set_fan_mode")
    await hass.services.async_call(
        "southern_thermostat_timer",
        "start_fan_timer",
        {"entity_id": CLIMATE, "duration": {"minutes": 45}},
        blocking=True,
    )
    state = hass.states.get(CLIMATE)
    assert state.attributes["fan_mode"] == "Low for 45 min"
    assert "Low for 45 min" in state.attributes["fan_modes"]


async def test_hvac_action_fan_during_timer(hass: HomeAssistant, setup_entry) -> None:
    """While a timer runs and nothing else does, the action shows the fan."""
    async_mock_service(hass, "climate", "set_fan_mode")
    assert hass.states.get(CLIMATE).attributes["hvac_action"] == "idle"
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": SWITCH}, blocking=True
    )
    assert hass.states.get(CLIMATE).attributes["hvac_action"] == "fan"
    set_source(hass, fan_mode="Low", hvac_action="heating")
    await hass.async_block_till_done()
    assert hass.states.get(CLIMATE).attributes["hvac_action"] == "heating"
