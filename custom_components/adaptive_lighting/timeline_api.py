"""Websocket commands and sidebar panel of the timeline editor (admins only)."""

from __future__ import annotations

import asyncio
import datetime
import hashlib
import itertools
import logging
import math
from dataclasses import asdict
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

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

from .const import DOMAIN
from .switch import AdaptiveSwitch, _loaded_switches
from .timeline import (
    BRIGHTNESS,
    COLOR,
    LAST_MINUTE,
    SCENES,
    SELECT_AUTOMATIC,
    TRACKS,
    Curve,
    TimelineEngine,
    curve_moments,
)
from .timeline_store import PROFILE_SCHEMA, async_get_timeline_store

if TYPE_CHECKING:
    from .color_and_brightness import SunLightSettings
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
        ws_points,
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
    engine: TimelineEngine,
    dates: list[datetime.date],
) -> None:
    """Reject sun curves that can't be calculated, or lack a moment that is used."""
    for timeline in engine.timelines:
        used = {
            (anchor["track"], anchor["id"], anchor["moment"]): keyframe
            for track in (*TRACKS, SCENES)
            for keyframe in timeline[track]
            if (anchor := keyframe["anchor"])["type"] == "point" and anchor["moment"]
        }
        for track in TRACKS:
            for keyframe in timeline[track]:
                options = engine.curve_options(timeline, track, keyframe)
                if options is None:
                    continue
                curve = switch._curve(options)
                if options:
                    _check_curve(curve, dates)
                kinds = {
                    kind for t, i, kind in used if (t, i) == (track, keyframe["id"])
                }
                if kinds:
                    found = {
                        moment.kind
                        for date in dates[:: max(1, len(dates) // 12)]
                        for moment in curve_moments(curve, track, date)
                    }
                    if not kinds <= found:
                        msg = "a point depends on a moment that the sun curve no longer has"
                        raise vol.Invalid(msg)


def _check_curve(curve: Curve, dates: list[datetime.date]) -> None:
    settings = curve.settings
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
        engine,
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
                switch.create_timeline_engine(profile),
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
    track: str,
    year: int,
) -> list[str]:
    """Return keyframes that meet their neighbour somewhere in the year."""
    ordered = engine.ordered(timeline, track, year)
    start = datetime.date(year, 1, 1)
    overlaps = set()
    for day in range(0, 365, 5):
        date = start + timedelta(days=day)
        minutes = [engine.minute_on(timeline, keyframe, date) for keyframe in ordered]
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
    """Get what the lights show, and which tracks are in a scene."""
    scenes = {track.scene for track in position.tracks} - {None}
    known = True
    if scenes:
        # Scenes only say what each light shows; take the first that is in it.
        lights = [light] if light else switch._resolve_lights()
        found = (
            item
            for item in lights
            for scene in scenes
            if switch._scene_light_value(scene, item) is not None
        )
        light = next(found, light)
        known = position.scene is None or light is not None
    value = position.value(light) if known else None
    if value is not None and position.scene is not None:
        value = switch._scene_light_value(position.scene, light)
    return {
        "scene": position.scene,
        "scenes": [track.scene for track in position.tracks],
        "brightness": round(value.brightness, 1) if value else None,
        "kelvin": value.kelvin if value else None,
        "rgb": value.rgb if value else None,
    }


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
    minutes = {*range(0, LAST_MINUTE, 10), LAST_MINUTE}
    tracks = {
        track: _track_day(switch, engine, timeline, track, date, minutes)
        for track in TRACKS
    }
    midnight = engine.moment(date, 0)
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
            "tracks": tracks,
            "samples": samples,
            "sunrise": round(engine.sun.minute("sunrise", 0, date)),
            "sunset": round(engine.sun.minute("sunset", 0, date)),
        },
    )


def _track_day(
    switch: AdaptiveSwitch,
    engine: TimelineEngine,
    timeline: dict[str, Any],
    track: str,
    date: datetime.date,
    minutes: set[int],
) -> dict[str, Any]:
    """Describe a day of one track; adds the minutes to calculate it on."""
    keyframes = []
    previous = engine.day(track, date - timedelta(days=1))[-1]
    for (keyframe, minute), occurrence in zip(
        engine.minutes(timeline, track, date),
        engine.day(track, date),
        strict=True,
    ):
        change = (occurrence.at - engine._start(previous, occurrence)).total_seconds()
        start = minute - change / 60
        keyframes.append(
            {
                "id": keyframe["id"],
                "scene": keyframe["look"]["type"] == "scene",
                "minute": round(minute, 1),
                "start": round(start, 1),
                "span": [
                    round(m, 1) for m in engine.span(timeline, keyframe, date.year)
                ],
            },
        )
        minutes |= {m for m in (int(minute), int(minute) + 1, int(start)) if m >= 0}
        previous = occurrence
    moments = []
    for keyframe in timeline[track]:
        options = engine.curve_options(timeline, track, keyframe)
        if options is None:
            continue
        for moment in curve_moments(switch._curve(options), track, date):
            # Only while the lights follow this curve.
            position = engine.position(engine.moment(date, moment.minute + 0.1))
            following = getattr(position, track)
            if (
                following.curve is not None
                and following.previous.keyframe["id"] == keyframe["id"]
            ):
                moments.append({"keyframe": keyframe["id"], **asdict(moment)})
                minutes |= {int(moment.minute), int(moment.minute) + 1}
    # The value changes quickly between these.
    times = {moment["kind"]: int(moment["minute"]) for moment in moments}
    for first, last in (
        ("sunrise", "bright"),
        ("dimming", "scene"),
        ("dimming", "dimmed"),
    ):
        if first in times and last in times:
            minutes |= {*range(times[first], times[last], 3), times[last] - 1}
    return {
        "keyframes": keyframes,
        "moments": moments,
        "overlaps": _overlaps(engine, timeline, track, date.year),
    }


@websocket_api.websocket_command(
    {
        vol.Required("type"): "adaptive_lighting/timeline/year",
        **_DRAFT,
        vol.Required("track"): vol.In((*TRACKS, SCENES)),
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
            (k for k in timeline[msg["track"]] if k["id"] == msg["keyframe_id"]),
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
            [
                day,
                round(engine.minute_on(timeline, keyframe, start + timedelta(day)), 1),
            ]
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

    Both tracks follow the sun curve all day. They have no settings of their own,
    so they use those of the profile.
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
                        **{
                            track: [
                                {
                                    "id": "curve",
                                    "anchor": {"type": "clock", "minute": 0},
                                    "transition": {"type": "fade"},
                                    "look": {"type": "sun"},
                                },
                            ]
                            for track in TRACKS
                        },
                    },
                ],
            },
        ),
    )


# How far own points may be from the sun curve they replace, on the shown day:
# in percent and in mired, because that is how color temperatures blend.
_CLOSE = {BRIGHTNESS: 1.5, COLOR: 3.0}
_MOST_POINTS = 16


def _sun_minutes(settings: SunLightSettings, date: datetime.date) -> tuple[int, int]:
    """Minute of the sunrise and sunset of a sun curve."""
    sunrise, sunset = (
        at.astimezone(settings.timezone)
        for at in (settings.sun.sunrise(date), settings.sun.sunset(date))
    )
    return sunrise.hour * 60 + sunrise.minute, sunset.hour * 60 + sunset.minute


def _corners(curve: list[float], first: int, last: int, close: float) -> list[int]:
    """Minutes in between where straight lines that stay close to a curve can meet."""
    corners = []
    start = first
    while start < last:
        end, low, high = start + 1, -math.inf, math.inf
        begin = curve[start % 1440]
        for minute in range(start + 1, last + 1):
            rise, length = curve[minute % 1440] - begin, minute - start
            if low <= rise / length <= high:
                end = minute
            # A line from the start has to pass this minute between these slopes.
            low = max(low, (rise - close) / length)
            high = min(high, (rise + close) / length)
            if low > high:
                break
        if end < last:
            corners.append(end)
        start = end
    return corners


def _fit(
    curve: list[float],
    points: list[int],
    close: float,
    *,
    wraps: bool,
) -> list[int]:
    """Add minutes to these points, so that lines between them resemble a curve."""
    pairs = list(itertools.pairwise(points))
    if wraps:
        pairs.append((points[-1], points[0] + 1440))
    while True:
        extra = {
            minute % 1440
            for first, last in pairs
            for minute in _corners(curve, first, last, close)
        }
        if len(points) + len(extra) <= _MOST_POINTS:
            return sorted({*points, *extra})
        close *= 1.25


def _own_points(  # noqa: PLR0915
    switch: AdaptiveSwitch,
    curve: Curve,
    track: str,
    date: datetime.date,
) -> list[dict[str, Any]]:
    """Replace a sun curve by keyframes that resemble it on a date.

    The points at sunrise, sunset and the evening follow the sun like the curve
    does, and the others keep their distance to one of these.
    """
    settings, tz = curve.settings, curve.settings.timezone
    midnight = datetime.datetime.combine(date, datetime.time(), tzinfo=tz)

    def level(minute: float) -> float:
        whole = int(minute)
        time = datetime.time(whole // 60, whole % 60)
        local = datetime.datetime.combine(midnight.date(), time, tzinfo=tz)
        values = settings.brightness_and_color(local, is_sleep=False)
        if track == COLOR:
            return 1e6 / values["color_temp_kelvin"]
        return float(values["brightness_pct"])

    curve_at = [level(minute) for minute in range(LAST_MINUTE + 1)]
    moments = {m.kind: round(m.minute) for m in curve_moments(curve, track, date)}
    sunrise, sunset = _sun_minutes(settings, date)
    # The scene of the night, if there is one, has the lights until sunrise.
    until = moments.get("scene", LAST_MINUTE + 1)
    used = range(sunrise if "scene" in moments else 0, min(until, LAST_MINUTE + 1))
    # The evening follows the real sunset, so it needs points of its own.
    evening = {moments[k] for k in ("evening", "evening_full") if k in moments}
    evening = {m for m in evening if min(abs(m - sunrise), abs(m - sunset)) > 1}
    points = sorted({sunrise, sunset, *evening} & {*used, sunset})
    if "scene" in moments:
        points = sorted({*points, used[-1]})
    # Without that scene, the last line goes on past midnight.
    points = _fit(curve_at, points, _CLOSE[track], wraps="scene" not in moments)

    keyframes = []
    ids = {sunrise: "sunrise", sunset: "sunset"}
    fixed = sorted({sunrise, sunset, *evening} & {*points})
    stretches = track == COLOR and settings.color_temp_mode == "default"
    limited = (
        settings.sunset_time or settings.min_sunset_time or settings.max_sunset_time
    )
    sun = switch.create_timeline_engine({"timelines": [], "selection": ""}).sun

    def follow(event: str, minute: int, share: int) -> dict[str, Any]:
        """At this minute today, and moving with a share of the sun's changes."""
        middle = sum(sun.year_range(event, 0, date.year)) / 2
        at = middle + (sun.minute(event, 0, date) - middle) * share / 100
        return {
            "type": "sun",
            "event": event,
            "offset": minute - round(at),
            "follow": share,
        }

    for minute in points:
        if minute in ids:
            event = ids[minute]
            time = getattr(settings, f"{event}_time")
            offset = getattr(settings, f"{event}_offset").total_seconds() / 60
            limits = (
                getattr(settings, f"{end}_{event}_time") for end in ("min", "max")
            )
            earliest, latest = (t and t.hour * 60 + t.minute for t in limits)
            anchor = (
                {"type": "clock", "minute": minute}
                if time
                else {
                    "type": "sun",
                    "event": event,
                    "offset": offset,
                    "earliest": earliest,
                    "latest": latest,
                }
            )
        else:
            # Between the same two as today, to keep the order on other days.
            earlier = [p for p in fixed if p < minute][-1:]
            later = [p for p in fixed if p > minute][:1]
            if minute in evening:
                anchor = follow("sunset", minute, 100)
            elif stretches and earlier == [sunrise] and later:
                # This curve gets longer and shorter with the day, so its points
                # move less the closer they are to the middle.
                part = (minute - sunrise) / (later[0] - sunrise)
                moves = later[0] in evening or not limited
                share = round(100 * (1 - part - (part if moves else 0)))
                anchor = follow(
                    "sunrise" if share > 0 else "sunset",
                    minute,
                    abs(share),
                )
            else:
                near = min(earlier + later, key=lambda p: abs(p - minute))
                anchor = {
                    "type": "point",
                    "track": track,
                    "id": ids.get(near, f"p{near}"),
                    "offset": minute - near,
                }
        value = curve_at[minute]
        keyframes.append(
            {
                "id": ids.get(minute, f"p{minute}"),
                "anchor": anchor,
                "transition": {
                    "type": "fade" if minute == used.start > 0 else "blend",
                },
                "look": {
                    "type": "value",
                    track: (
                        {"kelvin": round(1e6 / value)}
                        if track == COLOR
                        else max(1.0, round(value, 1))
                    ),
                },
            },
        )
    return keyframes


@websocket_api.websocket_command(
    {
        vol.Required("type"): "adaptive_lighting/timeline/points",
        **_DRAFT,
        vol.Required("track"): vol.In(TRACKS),
    },
)
@websocket_api.require_admin
@callback
def ws_points(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Turn a track that follows one sun curve all day into own points.

    Also tells how far they are from the curve, on this day and in the year.
    """
    track = msg["track"]
    try:
        switch, engine, timeline, date = _draft_engine(hass, msg)
        options = [engine.curve_options(timeline, track, k) for k in timeline[track]]
        if len(options) != 1 or options[0] is None:
            error = "this track is not just a sun curve"
            raise vol.Invalid(error)  # noqa: TRY301
        curve = switch._curve(options[0])
        night = next(
            (m for m in curve_moments(curve, track, date) if m.kind == "scene"),
            None,
        )
        scenes = timeline[SCENES]
        changed = {**timeline, track: _own_points(switch, curve, track, date)}
        if night is not None and not scenes and curve.scene is not None:
            # The night stays a scene for both, a point of its own.
            minutes = min(100, round(curve.scene_transition / 60))
            sunset = _sun_minutes(curve.settings, date)[1]
            scenes = [
                {
                    "id": "night",
                    "name": "Night",
                    "anchor": {
                        "type": "point",
                        "track": track,
                        "id": "sunset",
                        "offset": round(night.minute) - sunset + minutes,
                    },
                    "transition": {"type": "fade", "minutes": minutes},
                    "look": {"type": "scene", "entity_id": curve.scene},
                },
            ]
        changed[SCENES] = scenes
        profile = PROFILE_SCHEMA({"timelines": [{**changed, "days": list(range(7))}]})
    except vol.Invalid as err:
        connection.send_error(msg["id"], websocket_api.ERR_INVALID_FORMAT, str(err))
        return
    own = switch.create_timeline_engine(profile)

    def difference(day: datetime.date, step: int = 10) -> float:
        worst = 0.0
        for minute in range(0, LAST_MINUTE, step):
            moment = engine.moment(day, minute)
            before, after = engine.position(moment), own.position(moment)
            if before.scene is not None or after.scene is not None:
                continue
            a, b = before.value(), after.value()
            if track == BRIGHTNESS:
                worst = max(worst, abs(a.brightness - b.brightness))
            elif a.kelvin and b.kelvin:
                worst = max(worst, abs(a.kelvin - b.kelvin))
        return round(worst, 1)

    connection.send_result(
        msg["id"],
        {
            "keyframes": profile["timelines"][0][track],
            "scenes": profile["timelines"][0][SCENES],
            "difference": (today := difference(date)),
            "difference_year": max(
                today,
                *(
                    difference(datetime.date(date.year, month, 21), 30)
                    for month in range(1, 13)
                ),
            ),
        },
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
