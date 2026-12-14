"""Constants for the Southern Thermostat Timer integration."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "southern_thermostat_timer"

CONF_SOURCE: Final = "source"
CONF_RUN_FAN_MODE: Final = "run_fan_mode"
CONF_DEFAULT_DURATION: Final = "default_duration"
CONF_HIDE_SOURCE: Final = "hide_source"
CONF_REPLACE_SOURCE: Final = "replace_source"
# Entry data: the entity ID the new thermostat took over from the original.
CONF_REPLACED_ENTITY_ID: Final = "replaced_entity_id"
CONF_MIN_RUNTIME: Final = "min_runtime"
CONF_RUN_WHEN_OFF: Final = "run_when_off"
CONF_TIMER_DURATIONS: Final = "timer_durations"

ATTR_DURATION: Final = "duration"
ATTR_FAN_MODE: Final = "fan_mode"
ATTR_RESTORE: Final = "restore"

ATTR_FAN_TIMER_ACTIVE: Final = "fan_timer_active"
ATTR_FAN_TIMER_ENDS_AT: Final = "fan_timer_ends_at"
ATTR_FAN_TIMER_RESTORE_MODE: Final = "fan_timer_restore_fan_mode"
ATTR_FAN_TIMER_DURATIONS: Final = "fan_timer_durations"

SERVICE_START_FAN_TIMER: Final = "start_fan_timer"
SERVICE_CANCEL_FAN_TIMER: Final = "cancel_fan_timer"

DEFAULT_DURATION_MINUTES: Final = 30
# Durations offered as timed fan modes, in minutes.
DEFAULT_TIMER_DURATIONS: Final = [15, 60, 120, 240]
MIN_DURATION_MINUTES: Final = 1
MAX_DURATION_MINUTES: Final = 24 * 60
MAX_MIN_RUNTIME_MINUTES: Final = 60

STORAGE_VERSION: Final = 1
