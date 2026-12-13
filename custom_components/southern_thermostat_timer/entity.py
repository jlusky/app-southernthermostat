"""Base entity for Southern Thermostat Timer."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DOMAIN
from .fan_timer import FanTimer


class SouthernThermostatTimerEntity(Entity):
    """An entity that belongs to one Southern Thermostat Timer."""

    _attr_should_poll = False

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, timer: FanTimer, key: str
    ) -> None:
        """Attach the entity to the wrapped thermostat's device, if it has one."""
        self._timer = timer
        self._attr_unique_id = f"{entry.entry_id}_{key}"

        source = er.async_get(hass).async_get(timer.source_entity_id)
        device = (
            dr.async_get(hass).async_get(source.device_id)
            if source is not None and source.device_id is not None
            else None
        )
        if device is not None:
            # Show these entities on the thermostat's own device page without
            # adding this config entry to that device.
            self.device_entry = device
        else:
            self._attr_device_info = DeviceInfo(
                identifiers={(DOMAIN, entry.entry_id)},
                name=entry.title,
                entry_type=dr.DeviceEntryType.SERVICE,
            )

    async def async_added_to_hass(self) -> None:
        """Update when the fan timer changes."""
        await super().async_added_to_hass()
        self.async_on_remove(self._timer.async_add_listener(self.async_write_ha_state))
