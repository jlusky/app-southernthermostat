"""Fan run timer shared by the entities of one Southern Thermostat."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
import logging
from typing import Any

from homeassistant.components.climate import (
    ATTR_FAN_MODE,
    ATTR_FAN_MODES,
    DOMAIN as CLIMATE_DOMAIN,
    SERVICE_SET_FAN_MODE,
)
from homeassistant.const import ATTR_ENTITY_ID, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import (
    CALLBACK_TYPE,
    Event,
    EventStateChangedData,
    HomeAssistant,
    State,
    callback,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.event import (
    async_track_point_in_utc_time,
    async_track_state_change_event,
)
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    DEFAULT_DURATION_MINUTES,
    DOMAIN,
    MAX_DURATION_MINUTES,
    MIN_DURATION_MINUTES,
    STORAGE_VERSION,
)

_LOGGER = logging.getLogger(__name__)


def guess_run_fan_mode(fan_modes: list[str]) -> str | None:
    """Pick the fan mode that most likely means "fan on" for a thermostat."""
    lowered = [mode.lower() for mode in fan_modes]
    for candidate in ("on", "on low", "on_low", "low", "on high", "on_high"):
        if candidate in lowered:
            return fan_modes[lowered.index(candidate)]
    for mode in fan_modes:
        if mode.lower().startswith("on"):
            return mode
    for mode in fan_modes:
        if "auto" not in mode.lower() and mode.lower() != "off":
            return mode
    return fan_modes[0] if fan_modes else None


class FanTimer:
    """Run a thermostat's fan for a while, then put its fan mode back."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry_id: str,
        source_entity_id: str,
        run_fan_mode: str | None,
        default_duration: timedelta,
    ) -> None:
        """Initialize the timer."""
        self.hass = hass
        self.source_entity_id = source_entity_id
        self.run_fan_mode = run_fan_mode
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.{entry_id}"
        )
        self.duration = default_duration
        self.ends_at: datetime | None = None
        self.restore_fan_mode: str | None = None
        self.active_fan_mode: str | None = None
        self._pending_restore: str | None = None
        self._unsub_expire: CALLBACK_TYPE | None = None
        self._unsub_source: CALLBACK_TYPE | None = None
        self._listeners: list[Callable[[], None]] = []

    @property
    def active(self) -> bool:
        """Return True while the timer is running."""
        return self.ends_at is not None

    @property
    def source_state(self) -> State | None:
        """Return the wrapped thermostat's current state."""
        return self.hass.states.get(self.source_entity_id)

    # Listeners -----------------------------------------------------------

    @callback
    def async_add_listener(self, update_callback: Callable[[], None]) -> CALLBACK_TYPE:
        """Call update_callback whenever the timer changes."""
        self._listeners.append(update_callback)

        @callback
        def remove_listener() -> None:
            self._listeners.remove(update_callback)

        return remove_listener

    @callback
    def _async_notify(self) -> None:
        for update_callback in list(self._listeners):
            update_callback()

    # Lifecycle -----------------------------------------------------------

    async def async_setup(self) -> None:
        """Load saved timer state and resume it."""
        if (data := await self._store.async_load()) is not None:
            if (minutes := data.get("duration_minutes")) is not None:
                self.duration = timedelta(minutes=minutes)
            self.restore_fan_mode = data.get("restore_fan_mode")
            self.active_fan_mode = data.get("active_fan_mode")
            self._pending_restore = data.get("pending_restore")
            if (ends_at := data.get("ends_at")) is not None:
                self.ends_at = dt_util.parse_datetime(ends_at)

        self._unsub_source = async_track_state_change_event(
            self.hass, self.source_entity_id, self._async_source_changed
        )

        if self.ends_at is not None:
            if self.ends_at <= dt_util.utcnow():
                # The timer ran out while Home Assistant was stopped.
                await self._async_expire(dt_util.utcnow())
            else:
                self._schedule_expire()
        elif self._pending_restore is not None:
            await self._async_try_pending_restore()

    @callback
    def async_shutdown(self) -> None:
        """Stop listening; saved state lets the timer resume on the next start."""
        if self._unsub_expire is not None:
            self._unsub_expire()
            self._unsub_expire = None
        if self._unsub_source is not None:
            self._unsub_source()
            self._unsub_source = None

    async def async_remove_storage(self) -> None:
        """Delete saved timer state when the config entry is removed."""
        await self._store.async_remove()

    # Public actions ------------------------------------------------------

    async def async_set_duration(self, duration: timedelta) -> None:
        """Set the duration used when no duration is given to start."""
        self.duration = duration
        self._async_save()
        self._async_notify()

    async def async_start(
        self, duration: timedelta | None = None, fan_mode: str | None = None
    ) -> None:
        """Start, or restart, the fan timer."""
        duration = duration or self.duration
        minutes = duration.total_seconds() / 60
        if not MIN_DURATION_MINUTES <= minutes <= MAX_DURATION_MINUTES:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_duration",
                translation_placeholders={
                    "min": str(MIN_DURATION_MINUTES),
                    "max": str(MAX_DURATION_MINUTES),
                },
            )

        state = self._require_source_state()
        fan_modes: list[str] = state.attributes.get(ATTR_FAN_MODES) or []
        run_mode = fan_mode or self.run_fan_mode or guess_run_fan_mode(fan_modes)
        if run_mode is None or (fan_modes and run_mode not in fan_modes):
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_fan_mode",
                translation_placeholders={
                    "fan_mode": str(run_mode),
                    "fan_modes": ", ".join(fan_modes),
                },
            )

        if not self.active:
            # Only remember the mode from before the first start, so that
            # extending a running timer still goes back to the original mode.
            self.restore_fan_mode = state.attributes.get(ATTR_FAN_MODE)
            if self.restore_fan_mode is None:
                self.restore_fan_mode = next(
                    (mode for mode in fan_modes if "auto" in mode.lower()), None
                )

        self._pending_restore = None
        self.active_fan_mode = run_mode
        self.ends_at = dt_util.utcnow() + duration
        self._schedule_expire()
        self._async_save()
        self._async_notify()

        if state.attributes.get(ATTR_FAN_MODE) != run_mode:
            try:
                await self._async_set_source_fan_mode(run_mode)
            except HomeAssistantError:
                self._clear()
                raise

    async def async_cancel(self, restore: bool = True) -> None:
        """Stop the timer, and put the fan mode back unless restore is False."""
        if not self.active:
            return
        restore_mode = self.restore_fan_mode
        self._clear()
        if restore and restore_mode is not None:
            await self._async_restore(restore_mode)

    # Internals -----------------------------------------------------------

    def _require_source_state(self) -> State:
        state = self.source_state
        if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="source_unavailable",
                translation_placeholders={"entity_id": self.source_entity_id},
            )
        return state

    @callback
    def _schedule_expire(self) -> None:
        if self._unsub_expire is not None:
            self._unsub_expire()
        assert self.ends_at is not None
        self._unsub_expire = async_track_point_in_utc_time(
            self.hass, self._async_expire, self.ends_at
        )

    @callback
    def _clear(self) -> None:
        if self._unsub_expire is not None:
            self._unsub_expire()
            self._unsub_expire = None
        self.ends_at = None
        self.active_fan_mode = None
        self.restore_fan_mode = None
        self._async_save()
        self._async_notify()

    async def _async_expire(self, _now: datetime) -> None:
        self._unsub_expire = None
        restore_mode = self.restore_fan_mode
        _LOGGER.debug(
            "Fan timer for %s ended, restoring fan mode %s",
            self.source_entity_id,
            restore_mode,
        )
        self._clear()
        if restore_mode is not None:
            await self._async_restore(restore_mode)

    async def _async_restore(self, fan_mode: str) -> None:
        state = self.source_state
        if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            _LOGGER.warning(
                "%s is unavailable; fan mode %s will be restored when it is back",
                self.source_entity_id,
                fan_mode,
            )
            self._pending_restore = fan_mode
            self._async_save()
            return
        if state.attributes.get(ATTR_FAN_MODE) == fan_mode:
            return
        try:
            await self._async_set_source_fan_mode(fan_mode)
        except HomeAssistantError as err:
            _LOGGER.warning(
                "Could not restore fan mode %s on %s, will retry: %s",
                fan_mode,
                self.source_entity_id,
                err,
            )
            self._pending_restore = fan_mode
            self._async_save()

    async def _async_try_pending_restore(self) -> None:
        if (fan_mode := self._pending_restore) is None:
            return
        state = self.source_state
        if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return
        self._pending_restore = None
        self._async_save()
        await self._async_restore(fan_mode)

    async def _async_set_source_fan_mode(self, fan_mode: str) -> None:
        await self.hass.services.async_call(
            CLIMATE_DOMAIN,
            SERVICE_SET_FAN_MODE,
            {ATTR_ENTITY_ID: self.source_entity_id, ATTR_FAN_MODE: fan_mode},
            blocking=True,
        )

    async def _async_source_changed(self, event: Event[EventStateChangedData]) -> None:
        new_state = event.data["new_state"]
        old_state = event.data["old_state"]
        if new_state is None:
            return

        if self._pending_restore is not None and not self.active:
            await self._async_try_pending_restore()
            return

        if not self.active or old_state is None:
            return
        old_mode = old_state.attributes.get(ATTR_FAN_MODE)
        new_mode = new_state.attributes.get(ATTR_FAN_MODE)
        if (
            new_mode is not None
            and old_mode is not None
            and new_mode != old_mode
            and new_mode != self.active_fan_mode
        ):
            # Someone changed the fan mode at the thermostat or elsewhere while
            # the timer ran: their choice wins, so stop without restoring.
            _LOGGER.debug(
                "Fan mode of %s changed to %s during the fan timer; cancelling it",
                self.source_entity_id,
                new_mode,
            )
            self._clear()

    @callback
    def _async_save(self) -> None:
        self._store.async_delay_save(self._data_to_save, 1)

    @callback
    def _data_to_save(self) -> dict[str, Any]:
        return {
            "duration_minutes": self.duration.total_seconds() / 60,
            "ends_at": self.ends_at.isoformat() if self.ends_at else None,
            "restore_fan_mode": self.restore_fan_mode,
            "active_fan_mode": self.active_fan_mode,
            "pending_restore": self._pending_restore,
        }


def default_duration() -> timedelta:
    """Return the built-in default timer duration."""
    return timedelta(minutes=DEFAULT_DURATION_MINUTES)
