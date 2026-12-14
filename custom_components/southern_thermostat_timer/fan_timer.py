"""Fan run timer shared by the entities of one Southern Thermostat Timer."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import datetime, timedelta
import logging
from typing import Any

from homeassistant.components.climate import (
    ATTR_FAN_MODE,
    ATTR_FAN_MODES,
    ATTR_HVAC_ACTION,
    DOMAIN as CLIMATE_DOMAIN,
    SERVICE_SET_FAN_MODE,
    HVACAction,
    HVACMode,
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
    async_track_time_change,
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

# How long to wait for the thermostat to report a restore we sent.
RESTORE_REPORT_WINDOW = timedelta(minutes=2)

# hvac_action values that mean the system is not moving air.
_NOT_RUNNING_ACTIONS = {HVACAction.IDLE, HVACAction.OFF}


def _hour_start(moment: datetime) -> datetime:
    """Return the start of the local hour that moment falls in."""
    return dt_util.as_local(moment).replace(minute=0, second=0, microsecond=0)


_LOGGER = logging.getLogger(__name__)


def duration_label(minutes: float) -> str:
    """Return a short label for a duration, such as 15 min or 2 hours."""
    if minutes >= 60 and minutes % 60 == 0:
        hours = int(minutes // 60)
        return "1 hour" if hours == 1 else f"{hours} hours"
    return f"{minutes:g} min"


def timed_fan_mode(run_fan_mode: str, minutes: float) -> str:
    """Return the fan mode name that runs the fan for a while, like Low for 1 hour."""
    return f"{run_fan_mode} for {duration_label(minutes)}"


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
        min_runtime_minutes: float = 0,
        *,
        run_when_off: bool = False,
        timed_durations: list[int] | None = None,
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
        # Hourly minimum runtime: seconds the HVAC or fan ran this hour, up
        # to _runtime_checked_at, and whether it is running now.
        self.min_runtime_minutes = min_runtime_minutes
        self.run_when_off = run_when_off
        # Minutes offered as timed fan modes, such as Low for 1 hour.
        self.timed_durations = list(timed_durations or [])
        # How long the running timer was started for.
        self.run_duration: timedelta | None = None
        self._runtime_seconds = 0.0
        self._runtime_checked_at = dt_util.utcnow()
        self._running = False
        # True while the timer runs only to make up an hour's minimum runtime.
        self.minimum_run = False
        # Whether runtime is counted as during a make-up run. It follows
        # minimum_run, but a start that may still fail only changes it once
        # it succeeds, so a failed start leaves the counting as it was.
        self._count_as_minimum_run = False
        self._unsub_hourly: CALLBACK_TYPE | None = None
        # Start, cancel and expiry run one at a time.
        self._lock = asyncio.Lock()
        # The fan mode of a restore we sent and the thermostat has not yet
        # reported. Its report must not count as someone else's change.
        self._restore_sent: str | None = None
        self._restore_sent_at: datetime | None = None
        # Changes whenever the timer is started or cleared, so a failed start
        # can tell whether something else changed the timer meanwhile.
        self._generation = 0
        # Set by async_shutdown. A stopped instance must not schedule an
        # expiry or send fan mode commands: the next setup takes over.
        self._shut_down = False

    @property
    def _unreported_restore(self) -> str | None:
        """Return a restore we sent that the thermostat has not reported yet.

        After RESTORE_REPORT_WINDOW it is forgotten, in case the thermostat
        never reports it (for example because a newer mode replaced it).
        """
        if (
            self._restore_sent is not None
            and self._restore_sent_at is not None
            and dt_util.utcnow() - self._restore_sent_at > RESTORE_REPORT_WINDOW
        ):
            self._restore_sent = None
        return self._restore_sent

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
            self.minimum_run = data.get("minimum_run", False) and self.active
            if self.active and (run_minutes := data.get("run_duration_minutes")):
                self.run_duration = timedelta(minutes=run_minutes)
            self._count_as_minimum_run = self.minimum_run
            self._restore_sent = data.get("restore_sent")
            if (sent_at := data.get("restore_sent_at")) is not None:
                self._restore_sent_at = dt_util.parse_datetime(sent_at)
            if (min_runtime := data.get("min_runtime_minutes")) is not None:
                self.min_runtime_minutes = min_runtime
            self._async_resume_runtime(data)

        self._running = self._is_running(self.source_state)
        # Save the runtime baseline so a restart this hour keeps it.
        self._async_save()
        self._unsub_hourly = async_track_time_change(
            self.hass, self._async_hourly_check, minute=0, second=0
        )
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

    async def async_shutdown(self) -> None:
        """Stop listening and save now, so a reload or restart resumes the timer."""
        self._shut_down = True
        # A start still waiting for the thermostat must not roll back and
        # re-arm an expiry on this stopped instance.
        self._generation += 1
        if self._unsub_expire is not None:
            self._unsub_expire()
            self._unsub_expire = None
        if self._unsub_source is not None:
            self._unsub_source()
            self._unsub_source = None
        if self._unsub_hourly is not None:
            self._unsub_hourly()
            self._unsub_hourly = None
        # Writing now also cancels the pending delayed save, so it cannot
        # overwrite what the next setup reads.
        await self._store.async_save(self._data_to_save())

    async def async_remove_storage(self) -> None:
        """Delete saved timer state when the config entry is removed."""
        await self._store.async_remove()

    # Public actions ------------------------------------------------------

    async def async_set_duration(self, duration: timedelta) -> None:
        """Set the duration used when no duration is given to start."""
        self.duration = duration
        self._async_save()
        self._async_notify()

    async def async_set_min_runtime(self, minutes: float) -> None:
        """Set the minimum minutes per hour the fan should run (0 turns it off)."""
        self.min_runtime_minutes = minutes
        self._async_save()
        self._async_notify()

    @property
    def runtime_this_hour(self) -> timedelta:
        """Return how long the HVAC or fan has run since the hour began."""
        seconds = self._runtime_seconds
        if self._running:
            seconds += (dt_util.utcnow() - self._runtime_checked_at).total_seconds()
        return timedelta(seconds=seconds)

    async def async_start(
        self,
        duration: timedelta | None = None,
        fan_mode: str | None = None,
        *,
        minimum_run: bool = False,
    ) -> None:
        """Start, or restart, the fan timer."""
        async with self._lock:
            await self._async_start(duration, fan_mode, minimum_run)

    async def _async_start(
        self, duration: timedelta | None, fan_mode: str | None, minimum_run: bool
    ) -> None:
        if self._shut_down:
            return
        duration = duration or self.duration
        minutes = duration.total_seconds() / 60
        # A make-up run lasts the hourly minimum, which may be under a minute.
        too_short = minutes < MIN_DURATION_MINUTES and not (minimum_run and minutes > 0)
        if too_short or minutes > MAX_DURATION_MINUTES:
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

        previous = (
            self.ends_at,
            self.active_fan_mode,
            self.minimum_run,
            self.run_duration,
        )
        was_active = self.active
        if not was_active:
            # Only remember the mode from before the first start, so that
            # extending a running timer still goes back to the original mode.
            # A restore we sent but the thermostat has not reported yet is
            # its real fan mode.
            self.restore_fan_mode = self._unreported_restore or state.attributes.get(
                ATTR_FAN_MODE
            )
            if self.restore_fan_mode is None:
                self.restore_fan_mode = next(
                    (mode for mode in fan_modes if "auto" in mode.lower()), None
                )

        self._pending_restore = None
        self.active_fan_mode = run_mode
        self.minimum_run = minimum_run
        if minimum_run:
            # Not counting a make-up run is safe even if starting it fails.
            self._count_as_minimum_run = True
        self.ends_at = dt_util.utcnow() + duration
        self.run_duration = duration
        self._generation += 1
        generation = self._generation
        self._schedule_expire()
        self._async_update_running(self._is_running(state))
        self._async_save()
        self._async_notify()

        # After a restore we sent, the reported fan mode may be stale, so send
        # the run mode even if the thermostat seems to be in it already.
        if (
            state.attributes.get(ATTR_FAN_MODE) != run_mode
            or self._unreported_restore is not None
        ):
            try:
                await self._async_set_source_fan_mode(run_mode)
            except HomeAssistantError:
                if self._generation != generation:
                    # Something else, such as a fan mode change at the
                    # thermostat, already stopped or replaced this timer.
                    raise
                if was_active:
                    # Keep the timer that was already running, and the fan
                    # mode it returns to. Runtime counting never switched to
                    # the failed start, so what was counted meanwhile stands.
                    (
                        self.ends_at,
                        self.active_fan_mode,
                        self.minimum_run,
                        self.run_duration,
                    ) = previous
                    self._count_as_minimum_run = self.minimum_run
                    self._schedule_expire()
                    self._async_update_running(self._is_running(self.source_state))
                    self._async_save()
                    self._async_notify()
                else:
                    self._clear()
                raise

        if self._generation == generation:
            self._count_as_minimum_run = minimum_run
            self._async_update_running(self._is_running(self.source_state))

    async def async_cancel(self, restore: bool = True) -> None:
        """Stop the timer, and put the fan mode back unless restore is False."""
        async with self._lock:
            await self._async_cancel(restore)

    async def _async_cancel(self, restore: bool) -> None:
        if self._shut_down or not self.active:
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
        self.run_duration = None
        self.minimum_run = False
        self._count_as_minimum_run = False
        self._generation += 1
        self._async_update_running(self._is_running(self.source_state))
        self._async_save()
        self._async_notify()

    async def _async_expire(self, _now: datetime) -> None:
        async with self._lock:
            if self._shut_down:
                return
            if self.ends_at is None or self.ends_at > dt_util.utcnow():
                # Cancelled or restarted while waiting for the lock.
                return
            await self._async_end()

    async def _async_end(self) -> None:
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
        # Send it even if the thermostat seems to be in this mode already:
        # its report can lag behind a fan mode we just set.
        self._restore_sent = fan_mode
        self._restore_sent_at = dt_util.utcnow()
        self._async_save()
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
        self._async_update_running(self._is_running(new_state))
        if new_state is None:
            return

        if self._pending_restore is not None and not self.active:
            await self._async_try_pending_restore()
            return

        new_mode = new_state.attributes.get(ATTR_FAN_MODE)
        old_mode = old_state.attributes.get(ATTR_FAN_MODE) if old_state else None
        if (restore_sent := self._unreported_restore) is not None:
            if new_mode == restore_sent:
                # The thermostat reported the restore we sent: not a change
                # made by someone else.
                self._restore_sent = None
                return
            if new_mode != old_mode and new_mode == self.active_fan_mode:
                # It moved on to a newer timer's run mode, so the restore
                # will not be reported any more. An update that leaves the
                # fan mode as it was proves nothing, so it keeps waiting.
                self._restore_sent = None
                return

        if not self.active or old_state is None:
            return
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

    # Hourly minimum runtime ----------------------------------------------

    def _is_running(self, state: State | None) -> bool:
        """Return True if the thermostat is moving air: HVAC running or fan on."""
        if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return False
        action = state.attributes.get(ATTR_HVAC_ACTION)
        if action is not None and action not in _NOT_RUNNING_ACTIONS:
            # Fan-only during a make-up run is the make-up run itself.
            return not (self._count_as_minimum_run and action == HVACAction.FAN)
        if self._count_as_minimum_run:
            # A make-up run belongs to the hour that fell short, so it does
            # not count toward the hour it runs in.
            return False
        fan_mode = state.attributes.get(ATTR_FAN_MODE)
        return fan_mode is not None and fan_mode in (
            self.active_fan_mode,
            self.run_fan_mode,
        )

    @callback
    def _async_update_running(self, running: bool) -> None:
        now = dt_util.utcnow()
        if self._running:
            self._runtime_seconds += (now - self._runtime_checked_at).total_seconds()
        self._runtime_checked_at = now
        if running != self._running:
            self._running = running
            self._async_save()
            self._async_notify()

    @callback
    def _async_resume_runtime(self, data: dict[str, Any]) -> None:
        """Carry this hour's runtime across a restart.

        The time Home Assistant was stopped counts as running if the
        thermostat was running when it stopped.
        """
        if (checked_at := data.get("runtime_checked_at")) is None:
            return
        saved_at = dt_util.parse_datetime(checked_at)
        now = dt_util.utcnow()
        if saved_at is None or _hour_start(saved_at) != _hour_start(now):
            return
        seconds = data.get("runtime_seconds", 0.0)
        if data.get("running"):
            seconds += (now - saved_at).total_seconds()
        self._runtime_seconds = seconds
        self._runtime_checked_at = now

    async def _async_hourly_check(self, now: datetime) -> None:
        """At the top of the hour, run the fan if it ran too little last hour."""
        self._async_update_running(self._running)
        ran = timedelta(seconds=self._runtime_seconds)
        self._runtime_seconds = 0.0
        self._async_save()
        self._async_notify()

        minimum = timedelta(minutes=self.min_runtime_minutes)
        if not minimum or ran >= minimum:
            return
        try:
            async with self._lock:
                # Check under the lock: a timer someone started while this
                # waited for it must not be replaced by the make-up run.
                if self.active and not self.minimum_run:
                    return
                state = self.source_state
                if (
                    not self.run_when_off
                    and state is not None
                    and state.state == HVACMode.OFF
                ):
                    return
                _LOGGER.debug(
                    "%s ran %s last hour, less than the minimum %s; running the fan",
                    self.source_entity_id,
                    ran,
                    minimum,
                )
                await self._async_start(minimum, None, True)
        except HomeAssistantError as err:
            _LOGGER.warning(
                "Could not run the fan of %s for its hourly minimum: %s",
                self.source_entity_id,
                err,
            )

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
            "min_runtime_minutes": self.min_runtime_minutes,
            "runtime_seconds": self.runtime_this_hour.total_seconds(),
            "runtime_checked_at": dt_util.utcnow().isoformat(),
            "running": self._running,
            "minimum_run": self.minimum_run,
            "run_duration_minutes": self.run_duration.total_seconds() / 60
            if self.run_duration
            else None,
            "restore_sent": self._restore_sent,
            "restore_sent_at": self._restore_sent_at.isoformat()
            if self._restore_sent_at
            else None,
        }


def default_duration() -> timedelta:
    """Return the built-in default timer duration."""
    return timedelta(minutes=DEFAULT_DURATION_MINUTES)
