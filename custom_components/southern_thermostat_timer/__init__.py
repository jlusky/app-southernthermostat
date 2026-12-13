"""Southern Thermostat Timer: a thermostat wrapper with a built-in fan run timer."""

from __future__ import annotations

from datetime import timedelta
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryError
from homeassistant.helpers import config_validation as cv, entity_registry as er
from homeassistant.helpers.event import async_track_entity_registry_updated_event
from homeassistant.helpers.storage import Store
import voluptuous as vol

from .const import (
    CONF_DEFAULT_DURATION,
    CONF_HIDE_SOURCE,
    CONF_MIN_RUNTIME,
    CONF_RUN_FAN_MODE,
    CONF_RUN_WHEN_OFF,
    CONF_SOURCE,
    DOMAIN,
    STORAGE_VERSION,
)
from .fan_timer import FanTimer, default_duration

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.CLIMATE,
    Platform.NUMBER,
    Platform.SENSOR,
    Platform.SWITCH,
]

type SouthernThermostatTimerConfigEntry = ConfigEntry[FanTimer]


def _duration_from_options(entry: ConfigEntry) -> timedelta:
    if (value := entry.options.get(CONF_DEFAULT_DURATION)) is None:
        return default_duration()
    return cv.time_period_dict(value)


async def async_setup_entry(
    hass: HomeAssistant, entry: SouthernThermostatTimerConfigEntry
) -> bool:
    """Set up a Southern Thermostat Timer from a config entry."""
    registry = er.async_get(hass)
    try:
        source_entity_id = er.async_validate_entity_id(
            registry, entry.data[CONF_SOURCE]
        )
    except vol.Invalid as err:
        raise ConfigEntryError(
            translation_domain=DOMAIN,
            translation_key="source_missing",
            translation_placeholders={"source": entry.data[CONF_SOURCE]},
        ) from err

    timer = FanTimer(
        hass,
        entry.entry_id,
        source_entity_id,
        entry.options.get(CONF_RUN_FAN_MODE),
        _duration_from_options(entry),
        entry.options.get(CONF_MIN_RUNTIME, 0),
        run_when_off=entry.options.get(CONF_RUN_WHEN_OFF, False),
    )
    await timer.async_setup()
    entry.runtime_data = timer
    entry.async_on_unload(timer.async_shutdown)

    _async_set_source_hidden(
        hass, source_entity_id, entry.options.get(CONF_HIDE_SOURCE, True)
    )

    @callback
    def _async_source_registry_updated(
        event: Event[er.EventEntityRegistryUpdatedData],
    ) -> None:
        # Follow the wrapped thermostat when its entity ID is renamed.
        if event.data["action"] == "update" and "entity_id" in event.data["changes"]:
            hass.config_entries.async_schedule_reload(entry.entry_id)

    entry.async_on_unload(
        async_track_entity_registry_updated_event(
            hass, source_entity_id, _async_source_registry_updated
        )
    )
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _async_update_listener(
    hass: HomeAssistant, entry: SouthernThermostatTimerConfigEntry
) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(
    hass: HomeAssistant, entry: SouthernThermostatTimerConfigEntry
) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(
    hass: HomeAssistant, entry: SouthernThermostatTimerConfigEntry
) -> None:
    """Unhide the wrapped thermostat and delete saved timer state."""
    registry = er.async_get(hass)
    try:
        source_entity_id = er.async_validate_entity_id(
            registry, entry.data[CONF_SOURCE]
        )
    except vol.Invalid:
        source_entity_id = None
    if source_entity_id is not None:
        _async_set_source_hidden(hass, source_entity_id, False)
    await Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}").async_remove()


@callback
def _async_set_source_hidden(
    hass: HomeAssistant, source_entity_id: str, hidden: bool
) -> None:
    """Hide the wrapped thermostat, or unhide it if this integration hid it."""
    registry = er.async_get(hass)
    if (source := registry.async_get(source_entity_id)) is None:
        return
    if hidden and source.hidden_by is None:
        registry.async_update_entity(
            source_entity_id, hidden_by=er.RegistryEntryHider.INTEGRATION
        )
    elif not hidden and source.hidden_by is er.RegistryEntryHider.INTEGRATION:
        registry.async_update_entity(source_entity_id, hidden_by=None)
