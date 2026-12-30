"""Websocket commands and sidebar panel of the timeline editor (admins only)."""

from __future__ import annotations

import asyncio
import datetime
import hashlib
import logging
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

import astral.sun
import homeassistant.util.dt as dt_util
import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.components.light import ATTR_TRANSITION
from homeassistant.components.light import DOMAIN as LIGHT_DOMAIN
from homeassistant.const import (
    ATTR_ENTITY_ID,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
)
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, State, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.state import async_reproduce_state

from .const import (
    CONF_BRIGHTNESS_MODE_TIME_DARK,
    CONF_BRIGHTNESS_MODE_TIME_LIGHT,
    CONF_EVENING_DURATION,
    CONF_EVENING_OFFSET,
    DOMAIN,
)
from .switch import AdaptiveSwitch, _loaded_switches
from .timeline import LAST_MINUTE, SELECT_AUTOMATIC, Curve, TimelineEngine
from .timeline_store import PROFILE_SCHEMA, async_get_timeline_store

if TYPE_CHECKING:
    from .timeline import Position

_LOGGER = logging.getLogger(__name__)

PANEL_URL = "light-timelines"
_STATIC_URL = f"/{DOMAIN}_static"
_PREVIEWS = f"{DOMAIN}_timeline_previews"
# Give the lights back when an editor is left open.
_PREVIEW_TIMEOUT = timedelta(minutes=15)


async def async_register_panel(hass: HomeAssistant) -> None:
    """Add the timeline editor to the sidebar, if there is a frontend."""
    if "frontend" not in hass.config.components:
        return
    from homeassistant.components.http import StaticPathConfig
    from homeassistant.components.panel_custom import (
        async_register_panel as register,
    )

    path = Path(__file__).parent / "frontend"
    panel = path / "timeline-panel.js"
    content = await hass.async_add_executor_job(panel.read_bytes)
    version = hashlib.sha256(content).hexdigest()[:10]
    await hass.http.async_register_static_paths(
        [StaticPathConfig(_STATIC_URL, str(path), cache_headers=True)],
    )
    await register(
        hass,
        frontend_url_path=PANEL_URL,
        webcomponent_name="adaptive-lighting-timelines",
        sidebar_title="Light timelines",
        sidebar_icon="mdi:chart-timeline-variant",
        module_url=f"{_STATIC_URL}/{panel.name}?v={version}",
        require_admin=True,
    )


@callback
def async_register_commands(hass: HomeAssistant) -> None:
    """Register the websocket commands."""
    for command in (
        ws_list,
        ws_save,
        ws_evaluate,
        ws_year,
        ws_import,
        ws_preview,
        ws_preview_show,
    ):
        websocket_api.async_register_command(hass, command)


def _find_switch(hass: HomeAssistant, entry_id: str) -> AdaptiveSwitch:
    for switch in _loaded_switches(hass):
        if switch._config_entry.entry_id == entry_id:
            return switch
    msg = "this Adaptive Lighting profile is not loaded"
    raise vol.Invalid(msg)


def _check_curves(
    switch: AdaptiveSwitch,
    profile: dict[str, Any],
    dates: list[datetime.date],
) -> None:
    """Reject settings of a sun curve that can't be calculated on these dates."""
    looks = [
        keyframe["look"]["settings"]
        for timeline in profile["timelines"]
        for keyframe in timeline["keyframes"]
        if keyframe["look"]["type"] == "sun" and keyframe["look"]["settings"]
    ]
    for options in looks:
        settings = switch._curve(options).settings
        if (
            settings.min_brightness > settings.max_brightness
            or settings.min_color_temp > settings.max_color_temp
        ):
            msg = "the lowest value of the sun curve is above the highest"
            raise vol.Invalid(msg)
        for date in dates:
            noon = datetime.datetime.combine(
                date,
                datetime.time(12),
                tzinfo=settings.timezone,
            )
            try:
                settings.sun.sun_events(noon)
            except ValueError as err:
                msg = "with these times, sunrise and sunset are not in order"
                raise vol.Invalid(msg) from err


def _draft_engine(
    hass: HomeAssistant,
    msg: dict[str, Any],
) -> tuple[AdaptiveSwitch, TimelineEngine, dict[str, Any], datetime.date]:
    """Create an engine that shows one timeline of a draft on a date."""
    switch = _find_switch(hass, msg["entry_id"])
    profile = PROFILE_SCHEMA(msg["profile"])
    engine = switch.create_timeline_engine(profile)
    timeline = next(
        (t for t in profile["timelines"] if t["id"] == msg["timeline_id"]),
        None,
    )
    if timeline is None:
        error = "unknown timeline"
        raise vol.Invalid(error)
    date = dt_util.parse_date(msg["date"])
    if date is None:
        error = "invalid date"
        raise vol.Invalid(error)
    _check_curves(
        switch,
        profile,
        [date + timedelta(days=days) for days in range(-2, 3)],
    )
    engine.show_on(date, timeline["id"])
    return switch, engine, timeline, date


@websocket_api.websocket_command(
    {vol.Required("type"): "adaptive_lighting/timeline/list"},
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_list(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """List the profiles with their timelines."""
    store = await async_get_timeline_store(hass)
    registry = er.async_get(hass)
    profiles = [
        {
            "entry_id": switch._config_entry.entry_id,
            "name": switch._name,
            "switch": switch.entity_id,
            "sleep_switch": switch.sleep_mode_switch.entity_id,
            "select": registry.async_get_entity_id(
                "select",
                DOMAIN,
                f"{switch._name}_timeline",
            ),
            "intensity": registry.async_get_entity_id(
                "number",
                DOMAIN,
                f"{switch._name}_intensity",
            ),
            "lights": switch._resolve_lights(),
            "profile": store.get(switch._config_entry.entry_id),
            "curve": switch.curve_options(),
        }
        for switch in _loaded_switches(hass)
    ]
    profiles.sort(key=lambda profile: profile["name"].casefold())
    connection.send_result(
        msg["id"],
        {
            "profiles": profiles,
            "today": dt_util.now().date().isoformat(),
            "time_zone": hass.config.time_zone,
        },
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): "adaptive_lighting/timeline/save",
        vol.Required("entry_id"): str,
        vol.Required("profile"): vol.Any(None, dict),
    },
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_save(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Save the timelines of a profile."""
    store = await async_get_timeline_store(hass)
    try:
        switch = _find_switch(hass, msg["entry_id"])
        profile = msg["profile"] and PROFILE_SCHEMA(msg["profile"])
        if profile:
            start = dt_util.now().date()
            _check_curves(
                switch,
                profile,
                [start + timedelta(days=days) for days in range(0, 367, 3)],
            )
        await store.async_set(msg["entry_id"], profile)
    except vol.Invalid as err:
        connection.send_error(msg["id"], websocket_api.ERR_INVALID_FORMAT, str(err))
        return
    connection.send_result(msg["id"], store.get(msg["entry_id"]))


_DRAFT = {
    vol.Required("entry_id"): str,
    vol.Required("profile"): dict,
    vol.Required("timeline_id"): str,
    vol.Required("date"): str,
}


def _overlaps(
    engine: TimelineEngine,
    timeline: dict[str, Any],
    year: int,
) -> list[str]:
    """Return keyframes that meet their neighbour somewhere in the year."""
    ordered = engine.ordered(timeline, year)
    start = datetime.date(year, 1, 1)
    overlaps = set()
    for day in range(0, 365, 5):
        date = start + timedelta(days=day)
        minutes = [engine.minute_on(keyframe, date) for keyframe in ordered]
        for keyframe, minute, following in zip(
            ordered,
            minutes,
            minutes[1:],
            strict=False,
        ):
            if minute >= following:
                overlaps.add(keyframe["id"])
    return [keyframe["id"] for keyframe in ordered if keyframe["id"] in overlaps]


def _sample(
    switch: AdaptiveSwitch,
    position: Position,
    light: str | None,
) -> dict[str, Any]:
    if position.scene is not None:
        lights = [light] if light else switch._resolve_lights()
        values = (switch._scene_light_value(position.scene, item) for item in lights)
        value = next((value for value in values if value is not None), None)
    else:
        value = position.value(light)
    return {
        "scene": position.scene,
        "brightness": round(value.brightness, 1) if value else None,
        "kelvin": value.kelvin if value else None,
        "rgb": value.rgb if value else None,
    }


def _curve_moments(curve: Curve, date: datetime.date) -> list[dict[str, Any]]:
    """Describe the moments of the sun curve on a date.

    `option` is the setting that decides when the moment is: moving the moment by
    a minute changes that setting by `step` seconds.
    """
    settings, tz = curve.settings, curve.settings.timezone
    sun = {}
    moments: list[dict[str, Any]] = []

    def add(
        kind: str,
        at: datetime.datetime,
        option: str,
        value: Any,
        step: int = 60,
    ) -> None:
        local = at.astimezone(tz)
        if local.date() != date:
            return
        if isinstance(value, timedelta):
            value = value.total_seconds()
        elif isinstance(value, datetime.time):
            value = str(value)
        minute = local.hour * 60 + local.minute + local.second / 60
        moments.append(
            {
                "kind": kind,
                "minute": round(minute, 1),
                "option": option,
                "value": value,
                "step": step,
            },
        )

    for event in ("sunrise", "sunset"):
        at = sun[event] = getattr(settings.sun, event)(date)
        for option in (f"{event}_time", f"min_{event}_time", f"max_{event}_time"):
            time = getattr(settings, option)
            if time is not None and at == settings.sun._replace_time(date, time):
                add(event, at, option, time)
                break
        else:
            option = f"{event}_offset"
            add(event, at, option, getattr(settings, option))
    dark = settings.brightness_mode_time_dark
    light = settings.brightness_mode_time_light
    has_scene = settings.adapt_until_sleep and curve.scene is not None
    scene_at_sunset = has_scene and not settings.transition_until_sleep_after_ramp
    if settings.brightness_mode != "default":
        option = CONF_BRIGHTNESS_MODE_TIME_LIGHT
        add("bright", sun["sunrise"] + light, option, light)
        add("dimming", sun["sunset"] - light, option, light, -60)
        if not has_scene:
            add(
                "dimmed",
                sun["sunset"] + dark,
                CONF_BRIGHTNESS_MODE_TIME_DARK,
                dark,
            )
    if has_scene and not scene_at_sunset:
        add("scene", sun["sunset"] + dark, CONF_BRIGHTNESS_MODE_TIME_DARK, dark)
    elif has_scene:
        next(m for m in moments if m["kind"] == "sunset")["kind"] = "scene"
    if (
        settings._evening_brightness is not None
        or settings._evening_color_temp is not None
    ):
        try:
            real = astral.sun.sunset(settings.astral_observer, date, tzinfo=tz)
        except ValueError:  # No sunset on this day.
            pass
        else:
            start = max(real + settings.evening_offset, sun["sunrise"])
            duration = settings.evening_duration
            add("evening", start, CONF_EVENING_OFFSET, settings.evening_offset)
            if duration > timedelta(0):
                add("evening_full", start + duration, CONF_EVENING_DURATION, duration)
    return sorted(moments, key=lambda moment: moment["minute"])


@websocket_api.websocket_command(
    {
        vol.Required("type"): "adaptive_lighting/timeline/evaluate",
        **_DRAFT,
        vol.Optional("light"): vol.Any(None, str),
    },
)
@websocket_api.require_admin
@callback
def ws_evaluate(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Calculate a day of a (draft) timeline."""
    try:
        switch, engine, timeline, date = _draft_engine(hass, msg)
    except vol.Invalid as err:
        connection.send_error(msg["id"], websocket_api.ERR_INVALID_FORMAT, str(err))
        return
    midnight = engine.moment(date, 0)
    keyframes = []
    minutes = {*range(0, LAST_MINUTE, 10), LAST_MINUTE}
    previous = engine.day(date - timedelta(days=1))[-1]
    for (keyframe, minute), occurrence in zip(
        engine.minutes(timeline, date),
        engine.day(date),
        strict=True,
    ):
        change = (occurrence.at - engine._start(previous, occurrence)).total_seconds()
        start = minute - change / 60
        keyframes.append(
            {
                "id": keyframe["id"],
                "minute": round(minute, 1),
                "start": round(start, 1),
                "span": [round(m, 1) for m in engine.span(keyframe, date.year)],
            },
        )
        minutes |= {m for m in (int(minute), int(minute) + 1, int(start)) if m >= 0}
        previous = occurrence
    moments = []
    for keyframe in timeline["keyframes"]:
        if keyframe["look"]["type"] != "sun":
            continue
        for moment in _curve_moments(switch._curve(keyframe["look"]["settings"]), date):
            # Only while the lights follow this curve.
            position = engine.position(engine.moment(date, moment["minute"] + 0.1))
            if (
                position.curve == keyframe["look"]["settings"]
                and position.previous.keyframe["id"] == keyframe["id"]
            ):
                moments.append({"keyframe": keyframe["id"], **moment})
                minutes |= {int(moment["minute"]), int(moment["minute"]) + 1}
    # The brightness changes quickly between these.
    times = {moment["kind"]: int(moment["minute"]) for moment in moments}
    for first, last in (
        ("sunrise", "bright"),
        ("dimming", "scene"),
        ("dimming", "dimmed"),
    ):
        if first in times and last in times:
            minutes |= {*range(times[first], times[last], 3), times[last] - 1}
    samples = [
        {
            "minute": minute,
            **_sample(
                switch,
                engine.position(max(midnight, engine.moment(date, minute))),
                msg.get("light"),
            ),
        }
        for minute in sorted(minutes)
        if 0 <= minute <= LAST_MINUTE
    ]
    connection.send_result(
        msg["id"],
        {
            "keyframes": keyframes,
            "moments": moments,
            "samples": samples,
            "overlaps": _overlaps(engine, timeline, date.year),
            "sunrise": round(engine.sun.minute("sunrise", 0, date)),
            "sunset": round(engine.sun.minute("sunset", 0, date)),
        },
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): "adaptive_lighting/timeline/year",
        **_DRAFT,
        vol.Required("keyframe_id"): str,
    },
)
@websocket_api.require_admin
@callback
def ws_year(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Calculate the time of one keyframe through the year."""
    try:
        _, engine, timeline, date = _draft_engine(hass, msg)
        keyframe = next(
            (k for k in timeline["keyframes"] if k["id"] == msg["keyframe_id"]),
            None,
        )
        if keyframe is None:
            error = "unknown keyframe"
            raise vol.Invalid(error)  # noqa: TRY301
    except vol.Invalid as err:
        connection.send_error(msg["id"], websocket_api.ERR_INVALID_FORMAT, str(err))
        return
    start = datetime.date(date.year, 1, 1)
    connection.send_result(
        msg["id"],
        [
            [day, round(engine.minute_on(keyframe, start + timedelta(days=day)), 1)]
            for day in range(0, 365, 5)
        ],
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): "adaptive_lighting/timeline/import",
        vol.Required("entry_id"): str,
    },
)
@websocket_api.require_admin
@callback
def ws_import(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Return a draft that does exactly what the profile does now.

    One keyframe follows the sun curve all day. It has no settings of its own, so
    it uses those of the profile.
    """
    try:
        _find_switch(hass, msg["entry_id"])
    except vol.Invalid as err:
        connection.send_error(msg["id"], websocket_api.ERR_INVALID_FORMAT, str(err))
        return
    connection.send_result(
        msg["id"],
        PROFILE_SCHEMA(
            {
                "selection": SELECT_AUTOMATIC,
                "timelines": [
                    {
                        "id": "daily",
                        "name": "Every day",
                        "days": list(range(7)),
                        "keyframes": [
                            {
                                "id": "curve",
                                "anchor": {"type": "clock", "minute": 0},
                                "transition": {"type": "fade"},
                                "look": {"type": "sun"},
                            },
                        ],
                    },
                ],
            },
        ),
    )


class TimelinePreview:
    """Shows moments of a draft on the real lights and restores them after."""

    def __init__(self, hass: HomeAssistant, switch: AdaptiveSwitch) -> None:
        """Remember the lights as they are."""
        self.hass = hass
        self.switch = switch
        self._lock = asyncio.Lock()
        self._stopped = False
        self._lights = switch._resolve_lights()
        self._before: dict[str, State] = {
            light: state
            for light in self._lights
            if (state := hass.states.get(light)) is not None
            and state.state in (STATE_ON, STATE_OFF)
        }
        self._manual = {
            light: switch.manager.get_manual_control_attributes(light)
            for light in self._before
        }
        self._touched: set[str] = set()
        switch._cancel_scene_verify()
        switch._timeline_preview = True

    async def show(self, engine: TimelineEngine, moment: datetime.datetime) -> str:
        """Show a moment; returns what is shown: 'light', 'scene' or 'script'."""
        async with self._lock:
            if self._stopped:
                return "stopped"
            position = engine.position(moment)
            if position.scene is None:
                calls = [
                    self.switch.timeline_service_data(light, position, 0.5)
                    for light in self._before
                ]
                self._touched |= {data[ATTR_ENTITY_ID] for data in calls}
                await asyncio.gather(
                    *(
                        self.hass.services.async_call(
                            LIGHT_DOMAIN,
                            SERVICE_TURN_ON,
                            data,
                            blocking=True,
                            context=self.switch.create_context("adapt_lights"),
                        )
                        for data in calls
                    ),
                )
                return "light"
            states = self.switch._scene_states(position.scene)
            if not states:
                return "script"  # A script can do anything; don't run it.
            targets = self.switch._scene_targets(states, list(self._before))
            self._touched |= set(targets)
            await async_reproduce_state(
                self.hass,
                [state for light in targets.values() for state in light],
                context=self.switch.create_context("scene"),
                reproduce_options={ATTR_TRANSITION: 0.5},
            )
            return "scene"

    async def stop(self) -> None:
        """Restore the lights and let Adaptive Lighting continue."""
        self._stopped = True
        async with self._lock:
            switch = self.switch
            try:
                off = [
                    light
                    for light in self._touched
                    if self._before[light].state == STATE_OFF
                ]
                await async_reproduce_state(
                    self.hass,
                    [self._before[light] for light in self._touched - set(off)],
                    context=switch.create_context("scene"),
                    reproduce_options={ATTR_TRANSITION: 0.5},
                )
                if off:
                    await self.hass.services.async_call(
                        LIGHT_DOMAIN,
                        SERVICE_TURN_OFF,
                        {ATTR_ENTITY_ID: off},
                        blocking=True,
                        context=switch.create_context("adapt_lights"),
                    )
            finally:
                switch._timeline_preview = False
            # Our own commands are not something to compare the lights with.
            switch.manager.reset(*self._touched, reset_manual_control=False)
            for light in self._touched:
                before = self._manual[light]
                if switch.manager.get_manual_control_attributes(light) != before:
                    switch.manager.set_manual_control_attributes(light, before)
            if switch.is_on and not switch._removed:
                await switch._update_attrs_and_maybe_adapt_lights(
                    context=switch.create_context("timeline"),
                    transition=switch.initial_transition,
                    force=True,
                )


@websocket_api.websocket_command(
    {
        vol.Required("type"): "adaptive_lighting/timeline/preview",
        vol.Required("entry_id"): str,
    },
)
@websocket_api.require_admin
@callback
def ws_preview(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Start using the real lights, until unsubscribed or disconnected."""
    previews: dict[str, TimelinePreview] = hass.data.setdefault(_PREVIEWS, {})
    entry_id = msg["entry_id"]
    try:
        switch = _find_switch(hass, entry_id)
        if entry_id in previews:
            error = "these lights are already showing a timeline"
            raise vol.Invalid(error)  # noqa: TRY301
    except vol.Invalid as err:
        connection.send_error(msg["id"], websocket_api.ERR_INVALID_FORMAT, str(err))
        return
    preview = previews[entry_id] = TimelinePreview(hass, switch)
    cancel_timeout: CALLBACK_TYPE | None = None

    @callback
    def stop(_now: datetime.datetime | None = None) -> None:
        nonlocal cancel_timeout
        if previews.get(entry_id) is not preview:
            return
        del previews[entry_id]
        if _now is None and cancel_timeout is not None:
            cancel_timeout()
        else:
            connection.send_event(msg["id"], {"stopped": True})
        cancel_timeout = None
        hass.async_create_task(preview.stop())

    cancel_timeout = async_call_later(hass, _PREVIEW_TIMEOUT, stop)
    connection.subscriptions[msg["id"]] = stop
    connection.send_result(msg["id"])


@websocket_api.websocket_command(
    {
        vol.Required("type"): "adaptive_lighting/timeline/preview_show",
        **_DRAFT,
        vol.Required("minute"): vol.All(
            vol.Any(int, float),
            vol.Range(min=0, max=LAST_MINUTE),
        ),
    },
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_preview_show(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Show a moment of a draft on the real lights."""
    preview = hass.data.get(_PREVIEWS, {}).get(msg["entry_id"])
    try:
        if preview is None:
            error = "the preview has stopped"
            raise vol.Invalid(error)  # noqa: TRY301
        _, engine, _, date = _draft_engine(hass, msg)
    except vol.Invalid as err:
        connection.send_error(msg["id"], websocket_api.ERR_INVALID_FORMAT, str(err))
        return
    shown = await preview.show(engine, engine.moment(date, msg["minute"]))
    connection.send_result(msg["id"], {"shown": shown})
