"""Sensor platform: when the fan timer ends."""

from __future__ import annotations

from datetime import datetime

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import SouthernThermostatConfigEntry
from .entity import SouthernThermostatEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SouthernThermostatConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the fan timer end sensor."""
    async_add_entities([FanTimerEnds(hass, entry)])


class FanTimerEnds(SouthernThermostatEntity, SensorEntity):
    """When the running fan timer ends; unknown when no timer runs."""

    _attr_has_entity_name = True
    _attr_translation_key = "fan_timer_ends"
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(
        self, hass: HomeAssistant, entry: SouthernThermostatConfigEntry
    ) -> None:
        """Initialize the sensor."""
        super().__init__(hass, entry, entry.runtime_data, "fan_timer_ends")

    @property
    def native_value(self) -> datetime | None:
        """Return the end time."""
        return self._timer.ends_at
