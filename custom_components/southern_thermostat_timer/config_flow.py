"""Config flow for Southern Thermostat Timer."""

from __future__ import annotations

from typing import Any

from homeassistant.components.climate import (
    ATTR_FAN_MODES,
    DOMAIN as CLIMATE_DOMAIN,
    ClimateEntityFeature,
)
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import ATTR_SUPPORTED_FEATURES, CONF_NAME
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import (
    config_validation as cv,
    entity_registry as er,
    selector,
)
import voluptuous as vol

from .const import (
    CONF_DEFAULT_DURATION,
    CONF_HIDE_SOURCE,
    CONF_MIN_RUNTIME,
    CONF_REPLACE_SOURCE,
    CONF_RUN_FAN_MODE,
    CONF_RUN_WHEN_OFF,
    CONF_SOURCE,
    CONF_TIMER_DURATIONS,
    DEFAULT_DURATION_MINUTES,
    DEFAULT_TIMER_DURATIONS,
    DOMAIN,
    MAX_DURATION_MINUTES,
    MAX_MIN_RUNTIME_MINUTES,
    MIN_DURATION_MINUTES,
)
from .fan_timer import duration_label, guess_run_fan_mode

# Durations suggested for the timed fan modes; others can be typed in.
_SUGGESTED_DURATIONS = [15, 30, 60, 120, 240, 480]


def _parse_durations(values: list[str]) -> list[int] | None:
    """Return sorted whole minutes, or None if any value is not valid."""
    minutes: set[int] = set()
    for value in values:
        try:
            number = int(str(value).strip())
        except ValueError:
            return None
        if not MIN_DURATION_MINUTES <= number <= MAX_DURATION_MINUTES:
            return None
        minutes.add(number)
    return sorted(minutes)


def _fan_modes(hass: HomeAssistant, entity_id: str) -> list[str]:
    if (state := hass.states.get(entity_id)) is None:
        return []
    if (
        not state.attributes.get(ATTR_SUPPORTED_FEATURES, 0)
        & ClimateEntityFeature.FAN_MODE
    ):
        return []
    return list(state.attributes.get(ATTR_FAN_MODES) or [])


def _fan_mode_schema(
    fan_modes: list[str],
    run_fan_mode: str | None,
    hide_source: bool,
    run_when_off: bool,
    timer_durations: list[int],
    replace_source: bool,
) -> dict[vol.Marker, Any]:
    choices = sorted({*_SUGGESTED_DURATIONS, *timer_durations})
    return {
        vol.Required(CONF_RUN_FAN_MODE, default=run_fan_mode): selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=fan_modes, mode=selector.SelectSelectorMode.DROPDOWN
            )
        ),
        vol.Required(
            CONF_TIMER_DURATIONS, default=[str(m) for m in timer_durations]
        ): selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=[
                    selector.SelectOptionDict(value=str(m), label=duration_label(m))
                    for m in choices
                ],
                multiple=True,
                custom_value=True,
                mode=selector.SelectSelectorMode.DROPDOWN,
            )
        ),
        vol.Required(
            CONF_REPLACE_SOURCE, default=replace_source
        ): selector.BooleanSelector(),
        vol.Required(CONF_HIDE_SOURCE, default=hide_source): selector.BooleanSelector(),
        vol.Required(
            CONF_RUN_WHEN_OFF, default=run_when_off
        ): selector.BooleanSelector(),
    }


class SouthernThermostatTimerConfigFlow(ConfigFlow, domain=DOMAIN):
    """Wrap an existing thermostat."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize the flow."""
        self._source_entity_id: str | None = None
        self._name: str | None = None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the thermostat to wrap."""
        errors: dict[str, str] = {}
        if user_input is not None:
            entity_id = user_input[CONF_SOURCE]
            if not _fan_modes(self.hass, entity_id):
                errors[CONF_SOURCE] = "no_fan_modes"
            else:
                registry_entry = er.async_get(self.hass).async_get(entity_id)
                await self.async_set_unique_id(
                    registry_entry.id if registry_entry else entity_id
                )
                self._abort_if_unique_id_configured()
                self._source_entity_id = entity_id
                state = self.hass.states.get(entity_id)
                self._name = user_input.get(CONF_NAME) or (
                    state.name if state else entity_id
                )
                return await self.async_step_fan()

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_SOURCE): selector.EntitySelector(
                        selector.EntitySelectorConfig(domain=CLIMATE_DOMAIN)
                    ),
                    vol.Optional(CONF_NAME): selector.TextSelector(),
                }
            ),
            errors=errors,
        )

    async def async_step_fan(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the fan mode that runs the fan, and the default duration."""
        assert self._source_entity_id is not None
        fan_modes = _fan_modes(self.hass, self._source_entity_id)

        errors: dict[str, str] = {}
        if user_input is not None:
            minutes = (
                cv.time_period_dict(user_input[CONF_DEFAULT_DURATION]).total_seconds()
                / 60
            )
            if not MIN_DURATION_MINUTES <= minutes <= MAX_DURATION_MINUTES:
                errors[CONF_DEFAULT_DURATION] = "invalid_duration"
            durations = _parse_durations(user_input[CONF_TIMER_DURATIONS])
            if durations is None:
                errors[CONF_TIMER_DURATIONS] = "invalid_timer_durations"
        if user_input is not None and not errors:
            registry_entry = er.async_get(self.hass).async_get(self._source_entity_id)
            return self.async_create_entry(
                title=self._name or self._source_entity_id,
                data={
                    # The registry ID survives entity ID renames.
                    CONF_SOURCE: registry_entry.id
                    if registry_entry
                    else self._source_entity_id
                },
                options={
                    CONF_RUN_FAN_MODE: user_input[CONF_RUN_FAN_MODE],
                    CONF_HIDE_SOURCE: user_input[CONF_HIDE_SOURCE],
                    CONF_REPLACE_SOURCE: user_input[CONF_REPLACE_SOURCE],
                    CONF_RUN_WHEN_OFF: user_input[CONF_RUN_WHEN_OFF],
                    CONF_TIMER_DURATIONS: durations,
                    CONF_DEFAULT_DURATION: user_input[CONF_DEFAULT_DURATION],
                    CONF_MIN_RUNTIME: user_input.get(CONF_MIN_RUNTIME, 0),
                },
            )

        schema = _fan_mode_schema(
            fan_modes,
            guess_run_fan_mode(fan_modes),
            True,
            False,
            DEFAULT_TIMER_DURATIONS,
            True,
        )
        schema[
            vol.Required(
                CONF_DEFAULT_DURATION, default={"minutes": DEFAULT_DURATION_MINUTES}
            )
        ] = selector.DurationSelector()
        schema[vol.Required(CONF_MIN_RUNTIME, default=0)] = selector.NumberSelector(
            selector.NumberSelectorConfig(
                min=0,
                max=MAX_MIN_RUNTIME_MINUTES,
                step=1,
                unit_of_measurement="min",
                mode=selector.NumberSelectorMode.BOX,
            )
        )
        return self.async_show_form(
            step_id="fan",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(schema), user_input
            ),
            errors=errors,
            description_placeholders={
                "entity_id": self._source_entity_id,
                "min": str(MIN_DURATION_MINUTES),
                "max": str(MAX_DURATION_MINUTES),
            },
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: Any) -> OptionsFlow:
        """Return the options flow."""
        return SouthernThermostatTimerOptionsFlow()


class SouthernThermostatTimerOptionsFlow(OptionsFlow):
    """Change the timer's fan mode, source visibility and run-when-off."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manage the options."""
        errors: dict[str, str] = {}
        if user_input is not None:
            durations = _parse_durations(user_input[CONF_TIMER_DURATIONS])
            if durations is None:
                errors[CONF_TIMER_DURATIONS] = "invalid_timer_durations"
            else:
                return self.async_create_entry(
                    data={
                        **self.config_entry.options,
                        **user_input,
                        CONF_TIMER_DURATIONS: durations,
                    }
                )

        try:
            source_entity_id = er.async_validate_entity_id(
                er.async_get(self.hass), self.config_entry.data[CONF_SOURCE]
            )
        except vol.Invalid:
            return self.async_abort(reason="source_missing")
        fan_modes = _fan_modes(self.hass, source_entity_id)
        run_fan_mode = self.config_entry.options.get(CONF_RUN_FAN_MODE)
        if run_fan_mode not in fan_modes:
            fan_modes = [*fan_modes, run_fan_mode] if run_fan_mode else fan_modes
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                _fan_mode_schema(
                    fan_modes,
                    run_fan_mode,
                    self.config_entry.options.get(CONF_HIDE_SOURCE, True),
                    self.config_entry.options.get(CONF_RUN_WHEN_OFF, False),
                    self.config_entry.options.get(
                        CONF_TIMER_DURATIONS, DEFAULT_TIMER_DURATIONS
                    ),
                    self.config_entry.options.get(CONF_REPLACE_SOURCE, True),
                )
            ),
            errors=errors,
            description_placeholders={
                "min": str(MIN_DURATION_MINUTES),
                "max": str(MAX_DURATION_MINUTES),
            },
        )
