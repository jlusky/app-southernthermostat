"""Climate platform: the wrapped thermostat, with fan timer actions."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from homeassistant.components.climate import (
    ATTR_CURRENT_HUMIDITY,
    ATTR_CURRENT_TEMPERATURE,
    ATTR_FAN_MODE,
    ATTR_FAN_MODES,
    ATTR_HUMIDITY,
    ATTR_HVAC_ACTION,
    ATTR_HVAC_MODE,
    ATTR_HVAC_MODES,
    ATTR_MAX_HUMIDITY,
    ATTR_MAX_TEMP,
    ATTR_MIN_HUMIDITY,
    ATTR_MIN_TEMP,
    ATTR_PRESET_MODE,
    ATTR_PRESET_MODES,
    ATTR_SWING_HORIZONTAL_MODE,
    ATTR_SWING_HORIZONTAL_MODES,
    ATTR_SWING_MODE,
    ATTR_SWING_MODES,
    ATTR_TARGET_TEMP_HIGH,
    ATTR_TARGET_TEMP_LOW,
    ATTR_TARGET_TEMP_STEP,
    DOMAIN as CLIMATE_DOMAIN,
    SERVICE_SET_FAN_MODE,
    SERVICE_SET_HUMIDITY,
    SERVICE_SET_HVAC_MODE,
    SERVICE_SET_PRESET_MODE,
    SERVICE_SET_SWING_HORIZONTAL_MODE,
    SERVICE_SET_SWING_MODE,
    SERVICE_SET_TEMPERATURE,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_SUPPORTED_FEATURES,
    ATTR_TEMPERATURE,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.helpers import config_validation as cv, entity_platform
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_track_state_change_event
import voluptuous as vol

from . import SouthernThermostatTimerConfigEntry
from .const import (
    ATTR_DURATION,
    ATTR_FAN_TIMER_ACTIVE,
    ATTR_FAN_TIMER_DURATIONS,
    ATTR_FAN_TIMER_ENDS_AT,
    ATTR_FAN_TIMER_RESTORE_MODE,
    ATTR_RESTORE,
    SERVICE_CANCEL_FAN_TIMER,
    SERVICE_START_FAN_TIMER,
)
from .entity import SouthernThermostatTimerEntity
from .fan_timer import guess_run_fan_mode, timed_fan_mode

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SouthernThermostatTimerConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the thermostat entity."""
    async_add_entities([SouthernThermostatTimerClimate(hass, entry)])

    platform = entity_platform.async_get_current_platform()
    platform.async_register_entity_service(
        SERVICE_START_FAN_TIMER,
        {
            vol.Optional(ATTR_DURATION): cv.positive_time_period,
            vol.Optional(ATTR_FAN_MODE): cv.string,
        },
        "async_start_fan_timer",
    )
    platform.async_register_entity_service(
        SERVICE_CANCEL_FAN_TIMER,
        {vol.Optional(ATTR_RESTORE, default=True): cv.boolean},
        "async_cancel_fan_timer",
    )


def _enum_or_none[EnumT](enum: type[EnumT], value: Any) -> EnumT | None:
    try:
        return enum(value)  # type: ignore[call-arg]
    except ValueError:
        return None


class SouthernThermostatTimerClimate(SouthernThermostatTimerEntity, ClimateEntity):
    """A thermostat that mirrors another one and adds a fan run timer."""

    _attr_has_entity_name = False
    _attr_translation_key = "thermostat"
    # Home Assistant reads these while adding the entity, before
    # async_added_to_hass copies the real values from the source.
    _attr_hvac_mode = None
    _attr_hvac_modes: list[HVACMode] = []
    _attr_supported_features = ClimateEntityFeature(0)

    def __init__(
        self, hass: HomeAssistant, entry: SouthernThermostatTimerConfigEntry
    ) -> None:
        """Initialize the thermostat."""
        super().__init__(hass, entry, entry.runtime_data, "climate")
        self._attr_name = entry.title
        self._attr_temperature_unit = hass.config.units.temperature_unit
        self._source = entry.runtime_data.source_entity_id
        self._source_fan_mode: str | None = None
        self._source_fan_modes: list[str] | None = None

    async def async_added_to_hass(self) -> None:
        """Follow the wrapped thermostat."""
        await super().async_added_to_hass()

        @callback
        def _async_source_changed(_event: Event[EventStateChangedData]) -> None:
            self._async_update_from_source()
            self.async_write_ha_state()

        self.async_on_remove(
            async_track_state_change_event(
                self.hass, self._source, _async_source_changed
            )
        )
        self._async_update_from_source()

    @callback
    def _async_update_from_source(self) -> None:
        state = self.hass.states.get(self._source)
        if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            self._attr_available = False
            return
        self._attr_available = True
        attrs = state.attributes

        self._attr_hvac_mode = _enum_or_none(HVACMode, state.state)
        self._attr_hvac_modes = [
            mode
            for value in attrs.get(ATTR_HVAC_MODES, [])
            if (mode := _enum_or_none(HVACMode, value)) is not None
        ]
        self._attr_hvac_action = _enum_or_none(HVACAction, attrs.get(ATTR_HVAC_ACTION))

        self._attr_current_temperature = attrs.get(ATTR_CURRENT_TEMPERATURE)
        self._attr_target_temperature = attrs.get(ATTR_TEMPERATURE)
        self._attr_target_temperature_high = attrs.get(ATTR_TARGET_TEMP_HIGH)
        self._attr_target_temperature_low = attrs.get(ATTR_TARGET_TEMP_LOW)
        self._attr_target_temperature_step = attrs.get(ATTR_TARGET_TEMP_STEP)
        if (min_temp := attrs.get(ATTR_MIN_TEMP)) is not None:
            self._attr_min_temp = min_temp
        if (max_temp := attrs.get(ATTR_MAX_TEMP)) is not None:
            self._attr_max_temp = max_temp

        self._attr_current_humidity = attrs.get(ATTR_CURRENT_HUMIDITY)
        self._attr_target_humidity = attrs.get(ATTR_HUMIDITY)
        if (min_humidity := attrs.get(ATTR_MIN_HUMIDITY)) is not None:
            self._attr_min_humidity = min_humidity
        if (max_humidity := attrs.get(ATTR_MAX_HUMIDITY)) is not None:
            self._attr_max_humidity = max_humidity

        self._source_fan_mode = attrs.get(ATTR_FAN_MODE)
        self._source_fan_modes = attrs.get(ATTR_FAN_MODES)
        self._attr_preset_mode = attrs.get(ATTR_PRESET_MODE)
        self._attr_preset_modes = attrs.get(ATTR_PRESET_MODES)
        self._attr_swing_mode = attrs.get(ATTR_SWING_MODE)
        self._attr_swing_modes = attrs.get(ATTR_SWING_MODES)
        self._attr_swing_horizontal_mode = attrs.get(ATTR_SWING_HORIZONTAL_MODE)
        self._attr_swing_horizontal_modes = attrs.get(ATTR_SWING_HORIZONTAL_MODES)

        self._attr_supported_features = ClimateEntityFeature(
            attrs.get(ATTR_SUPPORTED_FEATURES, 0)
        )

    # Timed fan modes ------------------------------------------------------

    def _timed_fan_modes(self) -> dict[str, timedelta]:
        """Return the timed fan modes, like Low for 1 hour, and their durations."""
        timer = self._timer
        run_mode = (
            timer.active_fan_mode
            or timer.run_fan_mode
            or guess_run_fan_mode(self._source_fan_modes or [])
        )
        if run_mode is None:
            return {}
        modes = {
            timed_fan_mode(run_mode, minutes): timedelta(minutes=minutes)
            for minutes in timer.timed_durations
        }
        if (active := self._active_timed_fan_mode()) is not None:
            # A timer started for another duration, for example by an
            # action or the hourly minimum, still shows as a fan mode.
            assert timer.run_duration is not None
            modes.setdefault(active, timer.run_duration)
        return modes

    def _active_timed_fan_mode(self) -> str | None:
        timer = self._timer
        if not timer.active or timer.active_fan_mode is None or not timer.run_duration:
            return None
        return timed_fan_mode(
            timer.active_fan_mode, timer.run_duration.total_seconds() / 60
        )

    @property
    def hvac_action(self) -> HVACAction | None:
        """Report the fan running while a fan timer runs and nothing else does.

        Cards that show the action, such as Mushroom cards, then show it.
        """
        action = self._attr_hvac_action
        if self._timer.active and action in (None, HVACAction.IDLE, HVACAction.OFF):
            return HVACAction.FAN
        return action

    @property
    def fan_mode(self) -> str | None:
        """Return the timed fan mode while the timer runs, else the source's."""
        return self._active_timed_fan_mode() or self._source_fan_mode

    @property
    def fan_modes(self) -> list[str] | None:
        """Return the source's fan modes followed by the timed fan modes."""
        if self._source_fan_modes is None:
            return None
        return [
            *self._source_fan_modes,
            *(m for m in self._timed_fan_modes() if m not in self._source_fan_modes),
        ]

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose the fan timer on the thermostat itself."""
        timer = self._timer
        return {
            ATTR_FAN_TIMER_ACTIVE: timer.active,
            ATTR_FAN_TIMER_ENDS_AT: timer.ends_at.isoformat()
            if timer.ends_at
            else None,
            ATTR_FAN_TIMER_RESTORE_MODE: timer.restore_fan_mode,
            ATTR_FAN_TIMER_DURATIONS: timer.timed_durations,
        }

    async def _async_call_source(self, service: str, data: dict[str, Any]) -> None:
        await self.hass.services.async_call(
            CLIMATE_DOMAIN,
            service,
            {ATTR_ENTITY_ID: self._source, **data},
            blocking=True,
            context=self._context,
        )

    # Thermostat actions, passed on to the wrapped thermostat -------------

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Set the HVAC mode."""
        await self._async_call_source(
            SERVICE_SET_HVAC_MODE, {ATTR_HVAC_MODE: hvac_mode}
        )

    async def async_set_temperature(self, **kwargs: Any) -> None:
        """Set the target temperature(s)."""
        await self._async_call_source(SERVICE_SET_TEMPERATURE, kwargs)

    async def async_set_fan_mode(self, fan_mode: str) -> None:
        """Set the fan mode.

        A timed fan mode, like Low for 1 hour, starts the fan timer. Any other
        fan mode stops a running timer and is passed on to the thermostat.
        """
        if (duration := self._timed_fan_modes().get(fan_mode)) is not None:
            await self._timer.async_start(duration)
            return
        if self._timer.active:
            await self._timer.async_cancel(restore=False)
        await self._async_call_source(SERVICE_SET_FAN_MODE, {ATTR_FAN_MODE: fan_mode})

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        """Set the preset mode."""
        await self._async_call_source(
            SERVICE_SET_PRESET_MODE, {ATTR_PRESET_MODE: preset_mode}
        )

    async def async_set_swing_mode(self, swing_mode: str) -> None:
        """Set the swing mode."""
        await self._async_call_source(
            SERVICE_SET_SWING_MODE, {ATTR_SWING_MODE: swing_mode}
        )

    async def async_set_swing_horizontal_mode(self, swing_horizontal_mode: str) -> None:
        """Set the horizontal swing mode."""
        await self._async_call_source(
            SERVICE_SET_SWING_HORIZONTAL_MODE,
            {ATTR_SWING_HORIZONTAL_MODE: swing_horizontal_mode},
        )

    async def async_set_humidity(self, humidity: int) -> None:
        """Set the target humidity."""
        await self._async_call_source(SERVICE_SET_HUMIDITY, {ATTR_HUMIDITY: humidity})

    async def async_turn_on(self) -> None:
        """Turn the thermostat on."""
        await self._async_call_source(SERVICE_TURN_ON, {})

    async def async_turn_off(self) -> None:
        """Turn the thermostat off."""
        await self._async_call_source(SERVICE_TURN_OFF, {})

    # Fan timer actions ---------------------------------------------------

    async def async_start_fan_timer(self, **kwargs: Any) -> None:
        """Run the fan for a while, then put the fan mode back."""
        await self._timer.async_start(
            kwargs.get(ATTR_DURATION), kwargs.get(ATTR_FAN_MODE)
        )

    async def async_cancel_fan_timer(self, restore: bool = True) -> None:
        """Stop the fan timer."""
        await self._timer.async_cancel(restore)
