"""Southern Thermostat Timer: a thermostat wrapper with a built-in fan run timer."""

from __future__ import annotations

import asyncio
from datetime import timedelta
import logging
from pathlib import Path
from typing import Any

from homeassistant.components import persistent_notification
from homeassistant.components.climate import (
    ATTR_FAN_MODE,
    DOMAIN as CLIMATE_DOMAIN,
    SERVICE_SET_FAN_MODE,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_ENTITY_ID, ATTR_RESTORED, Platform
from homeassistant.core import Event, HomeAssistant, callback, split_entity_id
from homeassistant.exceptions import ConfigEntryError, HomeAssistantError
from homeassistant.helpers import config_validation as cv, entity_registry as er
from homeassistant.helpers.event import async_track_entity_registry_updated_event
from homeassistant.helpers.storage import Store
from homeassistant.helpers.typing import ConfigType
from homeassistant.loader import async_get_integration
import voluptuous as vol

from .const import (
    CONF_DEFAULT_DURATION,
    CONF_HIDE_SOURCE,
    CONF_MIN_RUNTIME,
    CONF_REPLACE_SOURCE,
    CONF_REPLACED_ENTITY_ID,
    CONF_RUN_FAN_MODE,
    CONF_RUN_WHEN_OFF,
    CONF_SOURCE,
    CONF_TIMER_DURATIONS,
    DEFAULT_TIMER_DURATIONS,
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

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

# The thermostat card feature, served from the integration's frontend folder.
FRONTEND_URL = f"/{DOMAIN}"
FRONTEND_FILE = "southern-thermostat-timer-feature.js"


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Serve the card feature and load it into the frontend."""
    if hass.http is None or "frontend" not in hass.config.components:
        # Not running with a frontend, for example in tests.
        return True
    from homeassistant.components.frontend import add_extra_js_url  # noqa: PLC0415
    from homeassistant.components.http import StaticPathConfig  # noqa: PLC0415

    await hass.http.async_register_static_paths(
        [StaticPathConfig(FRONTEND_URL, str(Path(__file__).parent / "frontend"), True)]
    )
    version = (await async_get_integration(hass, DOMAIN)).version
    # The version in the URL makes browsers load the new file after an update.
    add_extra_js_url(hass, f"{FRONTEND_URL}/{FRONTEND_FILE}?v={version}")
    return True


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

    if entry.options.get(CONF_REPLACE_SOURCE, True):
        source_entity_id = await _async_take_over_entity_id(
            hass, entry, source_entity_id
        )
    elif entry.data.get(CONF_REPLACED_ENTITY_ID):
        source_entity_id = await _async_give_back_entity_id(
            hass, entry, source_entity_id
        )

    timer = FanTimer(
        hass,
        entry.entry_id,
        source_entity_id,
        entry.options.get(CONF_RUN_FAN_MODE),
        _duration_from_options(entry),
        entry.options.get(CONF_MIN_RUNTIME, 0),
        run_when_off=entry.options.get(CONF_RUN_WHEN_OFF, False),
        timed_durations=entry.options.get(
            CONF_TIMER_DURATIONS, DEFAULT_TIMER_DURATIONS
        ),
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


def _climate_unique_id(entry: ConfigEntry) -> str:
    """Return the unique ID of the entry's thermostat entity."""
    return f"{entry.entry_id}_climate"


async def _async_wait_until_free(hass: HomeAssistant, entity_id: str) -> bool:
    """Wait for an entity ID to be free in the state machine.

    After a rename in the entity registry, the renamed entity moves its state
    to the new entity ID a moment later.
    """
    for _ in range(200):
        state = hass.states.get(entity_id)
        if state is None:
            return True
        if state.attributes.get(ATTR_RESTORED):
            # A placeholder for an entity that is not loaded yet.
            hass.states.async_remove(entity_id)
            return True
        await asyncio.sleep(0.05)
    return False


async def _async_take_over_entity_id(
    hass: HomeAssistant, entry: ConfigEntry, source_entity_id: str
) -> str:
    """Give the new thermostat the original thermostat's entity ID.

    The original is renamed to <name>_original, so every card, automation and
    script that used the original now uses the new thermostat. Returns the
    original thermostat's entity ID after the change.
    """
    registry = er.async_get(hass)
    if registry.async_get(source_entity_id) is None:
        # Without a registry entry the original cannot be renamed.
        return source_entity_id

    target = entry.data.get(CONF_REPLACED_ENTITY_ID)
    if target is None or source_entity_id == target:
        target = target or source_entity_id
        domain, object_id = split_entity_id(target)
        new_source_id = registry.async_generate_entity_id(
            domain, f"{object_id}_original"
        )
        registry.async_update_entity(source_entity_id, new_entity_id=new_source_id)
        source_entity_id = new_source_id
        if entry.data.get(CONF_REPLACED_ENTITY_ID) != target:
            hass.config_entries.async_update_entry(
                entry, data={**entry.data, CONF_REPLACED_ENTITY_ID: target}
            )

    climate_entry = registry.async_get_or_create(
        CLIMATE_DOMAIN,
        DOMAIN,
        _climate_unique_id(entry),
        config_entry=entry,
        suggested_object_id=f"{split_entity_id(target)[1]}_timer",
    )
    if climate_entry.entity_id != target:
        if await _async_wait_until_free(hass, target):
            registry.async_update_entity(climate_entry.entity_id, new_entity_id=target)
        else:
            _LOGGER.warning(
                "%s is still in use, so the new thermostat could not take it "
                "over yet; it will try again the next time it loads",
                target,
            )
    return source_entity_id


async def _async_give_back_entity_id(
    hass: HomeAssistant, entry: ConfigEntry, source_entity_id: str
) -> str:
    """Give the original thermostat its entity ID back.

    Returns the original thermostat's entity ID after the change.
    """
    registry = er.async_get(hass)
    original = entry.data[CONF_REPLACED_ENTITY_ID]
    climate_entity_id = registry.async_get_entity_id(
        CLIMATE_DOMAIN, DOMAIN, _climate_unique_id(entry)
    )
    if climate_entity_id == original:
        registry.async_update_entity(
            climate_entity_id,
            new_entity_id=registry.async_generate_entity_id(
                CLIMATE_DOMAIN, f"{split_entity_id(original)[1]}_timer"
            ),
        )
    if source_entity_id != original and await _async_wait_until_free(hass, original):
        registry.async_update_entity(source_entity_id, new_entity_id=original)
        source_entity_id = original
    data = {k: v for k, v in entry.data.items() if k != CONF_REPLACED_ENTITY_ID}
    hass.config_entries.async_update_entry(entry, data=data)
    return source_entity_id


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
    """Put the fan back, restore the original thermostat and delete saved state."""
    registry = er.async_get(hass)
    try:
        source_entity_id = er.async_validate_entity_id(
            registry, entry.data[CONF_SOURCE]
        )
    except vol.Invalid:
        source_entity_id = None
    store: Store[dict[str, Any]] = Store(
        hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}"
    )
    if source_entity_id is not None:
        # Put the fan back first, while the original's entity ID is settled.
        await _async_restore_on_remove(hass, source_entity_id, await store.async_load())
        if original := entry.data.get(CONF_REPLACED_ENTITY_ID):
            # Give the original thermostat its entity ID back.
            if climate_entity_id := registry.async_get_entity_id(
                CLIMATE_DOMAIN, DOMAIN, _climate_unique_id(entry)
            ):
                registry.async_remove(climate_entity_id)
            if source_entity_id != original and await _async_wait_until_free(
                hass, original
            ):
                registry.async_update_entity(source_entity_id, new_entity_id=original)
                source_entity_id = original
        _async_set_source_hidden(hass, source_entity_id, False)
    await store.async_remove()


async def _async_restore_on_remove(
    hass: HomeAssistant, source_entity_id: str, data: dict[str, Any] | None
) -> None:
    """If a fan timer was running, put the fan mode back before it is forgotten."""
    if not data:
        return
    if data.get("ends_at") is not None:
        fan_mode = data.get("restore_fan_mode")
    else:
        fan_mode = data.get("pending_restore")
    if fan_mode is None:
        return
    try:
        await hass.services.async_call(
            CLIMATE_DOMAIN,
            SERVICE_SET_FAN_MODE,
            {ATTR_ENTITY_ID: source_entity_id, ATTR_FAN_MODE: fan_mode},
            blocking=True,
        )
    except HomeAssistantError as err:
        _LOGGER.warning(
            "Could not put the fan mode of %s back to %s: %s",
            source_entity_id,
            fan_mode,
            err,
        )
        # Nothing will retry once the saved state is gone, so tell the user.
        persistent_notification.async_create(
            hass,
            f"A fan timer was running on {source_entity_id} when its Southern "
            f"Thermostat Timer was deleted, and its fan mode could not be put "
            f"back to {fan_mode}. Set the fan mode to {fan_mode} on the "
            f"thermostat yourself.",
            title="Southern Thermostat Timer: set the fan mode back",
            notification_id=f"{DOMAIN}_restore_{source_entity_id}",
        )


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
