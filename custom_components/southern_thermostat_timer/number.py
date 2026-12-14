"""Number platform: how long the fan timer runs."""

from __future__ import annotations

from datetime import timedelta

from homeassistant.components.number import NumberDeviceClass, NumberEntity, NumberMode
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import SouthernThermostatTimerConfigEntry
from .const import MAX_DURATION_MINUTES, MAX_MIN_RUNTIME_MINUTES, MIN_DURATION_MINUTES
from .entity import SouthernThermostatTimerEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SouthernThermostatTimerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the fan timer duration and hourly minimum runtime."""
    async_add_entities([FanTimerDuration(hass, entry), MinimumRuntime(hass, entry)])


class FanTimerDuration(SouthernThermostatTimerEntity, NumberEntity):
    """Minutes the fan runs when the timer is started without a duration."""

    _attr_has_entity_name = True
    _attr_translation_key = "fan_timer_duration"
    _attr_device_class = NumberDeviceClass.DURATION
    _attr_entity_category = EntityCategory.CONFIG
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES
    _attr_native_min_value = MIN_DURATION_MINUTES
    _attr_native_max_value = MAX_DURATION_MINUTES
    _attr_native_step = 1
    _attr_mode = NumberMode.BOX

    def __init__(
        self, hass: HomeAssistant, entry: SouthernThermostatTimerConfigEntry
    ) -> None:
        """Initialize the duration."""
        super().__init__(hass, entry, entry.runtime_data, "fan_timer_duration")

    @property
    def native_value(self) -> float:
        """Return the duration in minutes."""
        return round(self._timer.duration.total_seconds() / 60, 2)

    async def async_set_native_value(self, value: float) -> None:
        """Set the duration in minutes."""
        await self._timer.async_set_duration(timedelta(minutes=value))


class MinimumRuntime(SouthernThermostatTimerEntity, NumberEntity):
    """Minimum minutes per hour the HVAC or fan should run; 0 turns it off."""

    _attr_has_entity_name = True
    _attr_translation_key = "min_runtime"
    _attr_device_class = NumberDeviceClass.DURATION
    _attr_entity_category = EntityCategory.CONFIG
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES
    _attr_native_min_value = 0
    _attr_native_max_value = MAX_MIN_RUNTIME_MINUTES
    _attr_native_step = 1
    _attr_mode = NumberMode.BOX

    def __init__(
        self, hass: HomeAssistant, entry: SouthernThermostatTimerConfigEntry
    ) -> None:
        """Initialize the minimum runtime."""
        super().__init__(hass, entry, entry.runtime_data, "min_runtime")

    @property
    def native_value(self) -> float:
        """Return the minimum in minutes."""
        return self._timer.min_runtime_minutes

    async def async_set_native_value(self, value: float) -> None:
        """Set the minimum in minutes."""
        await self._timer.async_set_min_runtime(value)
