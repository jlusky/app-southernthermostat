"""Switch platform: turn the fan timer on and off."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import SouthernThermostatTimerConfigEntry
from .entity import SouthernThermostatTimerEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SouthernThermostatTimerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the fan timer switch."""
    async_add_entities([FanTimerSwitch(hass, entry)])


class FanTimerSwitch(SouthernThermostatTimerEntity, SwitchEntity):
    """On while the fan timer runs. Turning it on starts the timer."""

    _attr_has_entity_name = True
    _attr_translation_key = "fan_timer"

    def __init__(
        self, hass: HomeAssistant, entry: SouthernThermostatTimerConfigEntry
    ) -> None:
        """Initialize the switch."""
        super().__init__(hass, entry, entry.runtime_data, "fan_timer")

    @property
    def is_on(self) -> bool:
        """Return True while the timer runs."""
        return self._timer.active

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Start the timer for the set duration."""
        await self._timer.async_start()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Stop the timer and put the fan mode back now."""
        await self._timer.async_cancel(restore=True)
