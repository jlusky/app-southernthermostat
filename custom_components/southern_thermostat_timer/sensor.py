"""Sensor platform: when the fan timer ends."""

from __future__ import annotations

from datetime import datetime, timedelta

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import SouthernThermostatTimerConfigEntry
from .entity import SouthernThermostatTimerEntity

PARALLEL_UPDATES = 0
# Refreshes the runtime sensor while the thermostat runs.
SCAN_INTERVAL = timedelta(minutes=1)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SouthernThermostatTimerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the fan timer sensors."""
    async_add_entities([FanTimerEnds(hass, entry), RuntimeThisHour(hass, entry)])


class FanTimerEnds(SouthernThermostatTimerEntity, SensorEntity):
    """When the running fan timer ends; unknown when no timer runs."""

    _attr_has_entity_name = True
    _attr_translation_key = "fan_timer_ends"
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(
        self, hass: HomeAssistant, entry: SouthernThermostatTimerConfigEntry
    ) -> None:
        """Initialize the sensor."""
        super().__init__(hass, entry, entry.runtime_data, "fan_timer_ends")

    @property
    def native_value(self) -> datetime | None:
        """Return the end time."""
        return self._timer.ends_at


class RuntimeThisHour(SouthernThermostatTimerEntity, SensorEntity):
    """Minutes the HVAC or fan has run since the start of the hour."""

    _attr_has_entity_name = True
    _attr_translation_key = "runtime_this_hour"
    _attr_device_class = SensorDeviceClass.DURATION
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES
    _attr_suggested_display_precision = 0
    _attr_should_poll = True

    def __init__(
        self, hass: HomeAssistant, entry: SouthernThermostatTimerConfigEntry
    ) -> None:
        """Initialize the sensor."""
        super().__init__(hass, entry, entry.runtime_data, "runtime_this_hour")

    @property
    def native_value(self) -> float:
        """Return the runtime in minutes."""
        return round(self._timer.runtime_this_hour.total_seconds() / 60, 1)
