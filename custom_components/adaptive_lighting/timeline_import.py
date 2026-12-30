"""Turn the sun-based settings of a profile into the points of a timeline.

The points give the same result as `SunLightSettings`, except for a few combinations
of settings: see `differences`.
"""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING, Any

from .timeline import BRIGHTNESS, COLOR, DAY_MINUTES, LAST_MINUTE, SCENES, TRACKS

if TYPE_CHECKING:
    import datetime
    from collections.abc import Callable

    from .color_and_brightness import SunLightSettings
    from .timeline import SunTimes

# A limit that the sun stays this many minutes away from all year is left out.
_MARGIN = 5
_NO_LIMITS = {"earliest": None, "latest": None}


def _minutes(time: datetime.time | timedelta) -> float:
    if isinstance(time, timedelta):
        return _whole(time.total_seconds() / 60)
    return _whole(time.hour * 60 + time.minute + time.second / 60)


def _whole(value: float) -> float:
    return int(value) if value == int(value) else value


def _sun_event(
    settings: SunLightSettings,
    sun: SunTimes,
    year: int,
    event: str,
    extra: float = 0,
) -> dict[str, Any]:
    """Anchor some minutes from the sunrise or sunset that the profile uses."""
    fixed = getattr(settings, f"{event}_time")
    offset = _minutes(getattr(settings, f"{event}_offset"))
    earliest, latest = (
        None if limit is None else _minutes(limit)
        for limit in (
            getattr(settings, f"min_{event}_time"),
            getattr(settings, f"max_{event}_time"),
        )
    )
    if fixed is not None:
        minute = _minutes(fixed) + offset
        if earliest is not None:
            minute = max(minute, earliest)
        if latest is not None:
            minute = min(minute, latest)
        return _clock(minute + extra)
    low, high = (m + offset for m in sun.year_range(event, 0, year))
    if earliest is not None and earliest < low - _MARGIN:
        earliest = None
    if latest is not None and latest > high + _MARGIN:
        latest = None
    # A limit that is always in force is a time.
    for limit, always in (
        (latest, latest is not None and latest < low - _MARGIN),
        (earliest, earliest is not None and earliest > high + _MARGIN),
    ):
        if always:
            assert limit is not None
            return _clock(limit + extra)
    limits = (
        (
            None
            if limit is None or not 0 <= limit + extra < 2 * DAY_MINUTES
            else _whole(limit + extra)
        )
        for limit in (earliest, latest)
    )
    return _sun(event, offset + extra, **dict(zip(_NO_LIMITS, limits, strict=True)))


def _clock(minute: float) -> dict[str, Any]:
    return {"type": "clock", "minute": _whole(minute % DAY_MINUTES)}


def _sun(event: str, offset: float = 0, **limits: Any) -> dict[str, Any]:
    return {"type": "sun", "event": event, "offset": _whole(offset), **limits}


def _point(
    name: str,
    anchor: dict[str, Any],
    value: Any,
    shape: str = "linear",
    minutes: float | None = None,
    origin: str | None = None,
) -> dict[str, Any]:
    return {
        "id": name.lower(),
        "name": name,
        "anchor": anchor,
        "value": value,
        "line": {
            "shape": shape,
            "minutes": None if minutes is None else _whole(minutes),
            "from": origin,
        },
    }


def differences(settings: SunLightSettings, scene: str | None) -> list[str]:
    """Say in which parts of the day the points do not do exactly the same."""
    found = []
    if settings.brightness_mode == "default" and settings._evening_brightness:
        found.append("the brightness during the night")
    if settings.adapt_until_sleep and scene is None:
        if settings.color_temp_mode != "default":
            found.append("the color during the night")
        elif settings.transition_until_sleep_after_ramp:
            found.append("the color just after sunset")
    return found


def points_from_settings(
    settings: SunLightSettings,
    scene: str | None,
    scene_transition: float,
    sun: SunTimes,
    year: int,
) -> dict[str, Any]:
    """Get the points and scenes that do what a profile does without a timeline."""

    def at(event: str, extra: float = 0) -> dict[str, Any]:
        return _sun_event(settings, sun, year, event, extra)

    limited = any(
        getattr(settings, name) is not None
        for name in (
            "sunrise_time",
            "min_sunrise_time",
            "max_sunrise_time",
            "sunset_time",
            "min_sunset_time",
            "max_sunset_time",
        )
    )

    def halfway(event: str, first: str, last: str) -> dict[str, Any]:
        if not limited:
            return _sun(event)
        return {"type": "halfway", "points": [first, last]}

    duration = _minutes(settings.evening_duration)
    evening_at = _sun("sunset", _minutes(settings.evening_offset) + duration)

    def evening(value: Any) -> dict[str, Any]:
        return _point("Evening", evening_at, value, "linear", duration)

    def ramps(track: str, low: Any, high: Any, level: Any) -> list[dict[str, Any]]:
        """Points of the linear and tanh modes, around sunrise and sunset."""
        prefix = "brightness_mode" if track == BRIGHTNESS else "color_temp_mode"
        shape = "linear" if getattr(settings, prefix) == "linear" else "smooth"
        dark, light = (
            _minutes(getattr(settings, f"{prefix}_time_{part}"))
            for part in ("dark", "light")
        )
        length = max(0, dark + light)
        if not length:
            dark = light = 0
        steps = [] if level is None else [evening(level)]
        return [
            _point("Morning", at("sunrise", light), high, shape, length),
            *steps,
            _point(
                "Night",
                at("sunset", dark),
                low,
                shape,
                length,
                "morning" if steps else None,
            ),
        ]

    low, high = settings.min_brightness, settings.max_brightness
    level = settings._evening_brightness
    if settings.brightness_mode != "default":
        brightness = ramps(BRIGHTNESS, low, high, level)
    else:
        # Full by day, and through the night to the lowest level halfway.
        brightness = [
            _point(
                "Midnight",
                halfway("midnight", "sunset", "sunrise"),
                low,
                "ease_out",
            ),
            _point("Sunrise", at("sunrise"), high, "ease_in"),
            _point("Sunset", at("sunset"), high),
        ]
        if level is not None:
            brightness[2:] = [
                evening(level),
                _point("Sunset", at("sunset"), level),
            ]

    warm, cool = (
        {"kelvin": k} for k in (settings.min_color_temp, settings.max_color_temp)
    )
    level = settings._evening_color_temp
    if level is not None:
        level = {"kelvin": level}
    asleep = (
        {"rgb": list(settings.sleep_rgb_color)}
        if settings.sleep_rgb_or_color_temp == "rgb_color"
        else {"kelvin": settings.sleep_color_temp}
    )
    toward_sleep = settings.adapt_until_sleep and scene is None
    if settings.color_temp_mode != "default":
        color = ramps(COLOR, warm, cool, level)
        sunset = "night"
    else:
        color = [
            _point(
                "Sunrise",
                at("sunrise"),
                warm,
                "ease_in" if toward_sleep else "linear",
            ),
            _point("Midday", halfway("noon", "sunrise", "sunset"), cool, "ease_out"),
            *([] if level is None else [evening(level)]),
            _point(
                "Sunset",
                at("sunset"),
                warm,
                "ease_in",
                None,
                None if level is None else "midday",
            ),
        ]
        sunset = "sunset"
    if toward_sleep:
        first = color[0]["id"]
        middle = halfway("midnight", sunset, first)
        color.insert(0, _point("Midnight", middle, asleep, "ease_out"))

    scenes = []
    if settings.adapt_until_sleep and scene is not None:
        dark = (
            _minutes(settings.brightness_mode_time_dark)
            if settings.transition_until_sleep_after_ramp
            else 0
        )
        scenes.append(
            {
                "id": "night",
                "anchor": at("sunset", dark),
                "end": at("sunrise"),
                "entity_id": scene,
                "transition": _whole(min(100, scene_transition / 60)),
            },
        )
    return {BRIGHTNESS: brightness, COLOR: color, SCENES: scenes}


# --- Timelines of earlier versions
#
# These had keyframes: values, scenes or the whole sun curve of the profile, with
# changed options. The oldest ones had one list of keyframes for everything.

_OLD_SHAPES = {"tanh": "smooth"}
_OLD_BLEND_OUT = 30  # Minutes from a scene or the sun curve to a value.

type OldCurve = Callable[[dict[str, Any]], tuple[SunLightSettings, str | None, float]]


def _split_keyframes(timeline: dict[str, Any]) -> dict[str, Any]:
    """Give both tracks the keyframes of a timeline with one list of them."""
    if "keyframes" not in timeline:
        return timeline

    def look(keyframe: dict[str, Any], track: str) -> dict[str, Any]:
        old = keyframe["look"]
        if old["type"] == "sun":
            return old
        lights = {light: value[track] for light, value in old["lights"].items()}
        return {"type": "value", track: old[track], "lights": lights}

    own = [k for k in timeline["keyframes"] if k["look"]["type"] != "scene"]
    return {
        **{key: timeline[key] for key in ("id", "name", "days")},
        "sun": {},
        BRIGHTNESS: [{**k, "look": look(k, BRIGHTNESS)} for k in own],
        COLOR: [{**k, "look": look(k, COLOR), "auto_on": False} for k in own],
        SCENES: [k for k in timeline["keyframes"] if k["look"]["type"] == "scene"],
    }


def _typical_minute(anchor: dict[str, Any], sun: SunTimes, year: int) -> float:
    if anchor["type"] == "clock":
        return anchor["minute"]
    if anchor["type"] != "sun":
        return 12 * 60
    low, high = sun.year_range(anchor["event"], anchor.get("elevation", 0), year)
    minute = (low + high) / 2 + anchor.get("offset", 0)
    if anchor.get("earliest") is not None:
        minute = max(minute, anchor["earliest"])
    if anchor.get("latest") is not None:
        minute = min(minute, anchor["latest"])
    return minute


def _old_anchor(anchor: dict[str, Any], minute: float) -> dict[str, Any]:
    """Convert an anchor; what it was relative to may be gone."""
    if anchor["type"] == "point":
        return _clock(max(0, min(LAST_MINUTE, round(minute))))
    return anchor


def convert_timeline(
    old: dict[str, Any],
    curve: OldCurve,
    sun: SunTimes,
    year: int,
) -> dict[str, Any]:
    """Convert a timeline with keyframes to one with points.

    A timeline that is only the sun curve does the same. With keyframes for a part of
    the day, the points of the curve at other moments are kept.
    """
    old = _split_keyframes(old)
    new: dict[str, Any] = {key: old[key] for key in ("id", "name", "days")}
    new[SCENES] = []

    def minute_of(keyframe: dict[str, Any]) -> float:
        anchor, offset = keyframe["anchor"], 0.0
        for _ in range(48):
            if anchor["type"] != "point":
                break
            offset += anchor["offset"]
            anchor = next(
                k["anchor"] for k in old[anchor["track"]] if k["id"] == anchor["id"]
            )
        return _typical_minute(anchor, sun, year) + offset

    for track in TRACKS:
        items = sorted([*old[track], *old[SCENES]], key=minute_of)
        only_curve = len(items) == 1
        points: list[dict[str, Any]] = []
        for index, keyframe in enumerate(items):
            look, start = keyframe["look"], minute_of(keyframe)
            if look["type"] == "scene":
                continue
            if look["type"] == "sun":
                settings, scene, transition = curve({**old["sun"], **look["settings"]})
                own = points_from_settings(settings, scene, transition, sun, year)
                end = minute_of(items[(index + 1) % len(items)]) if items[1:] else 0
                points += [
                    point
                    for point in own[track]
                    if only_curve
                    or (_typical_minute(point["anchor"], sun, year) - start)
                    % DAY_MINUTES
                    < (end - start) % DAY_MINUTES
                ]
                if only_curve and track == BRIGHTNESS:
                    new[SCENES] = own[SCENES]
                continue
            transition = keyframe["transition"]
            minutes = transition["minutes"]
            if transition["type"] == "blend":
                before = items[index - 1]["look"]["type"]
                minutes = None if before == "value" else _OLD_BLEND_OUT
            easing = transition["easing"]
            points.append(
                {
                    "id": keyframe["id"],
                    "name": keyframe["name"],
                    "anchor": _old_anchor(keyframe["anchor"], start),
                    "value": look[track],
                    "lights": look["lights"],
                    "line": {
                        "shape": _OLD_SHAPES.get(easing, easing),
                        "minutes": minutes,
                        "from": None,
                    },
                    "auto_on": keyframe["auto_on"],
                },
            )
        # Points of the curve can refer to one that was replaced.
        ids = {point["id"] for point in points}
        new[track] = [
            point for point in points if set(point["anchor"].get("points", ())) <= ids
        ]
        for point in new[track]:
            if point["line"]["from"] not in ids:
                point["line"]["from"] = None
    for keyframe in old[SCENES]:
        minutes = keyframe["transition"]["minutes"]
        anchor = dict(_old_anchor(keyframe["anchor"], minute_of(keyframe)))
        # The scene was complete at this time; now it starts at its time.
        for key in ("minute", "offset", "earliest", "latest"):
            if anchor.get(key) is not None:
                anchor[key] -= minutes
        if anchor["type"] == "clock":
            anchor["minute"] %= DAY_MINUTES
        new[SCENES].append(
            {
                "id": keyframe["id"],
                "name": keyframe["name"],
                "anchor": anchor,
                "end": None,
                "entity_id": keyframe["look"]["entity_id"],
                "transition": minutes,
                "auto_on": keyframe["auto_on"],
            },
        )
    return new
