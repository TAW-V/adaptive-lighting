"""Convert the timelines that earlier versions have stored.

The first version with points had lines that could start some minutes before their
point, or from an earlier point. Now a line goes from one point to the next.
Before that, timelines had keyframes: these are first converted to those points.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .timeline import BRIGHTNESS, COLOR, DAY_MINUTES, LAST_MINUTE, SCENES, TRACKS
from .timeline_import import (
    clock_anchor,
    minutes,
    points_from_settings,
    scenes_from_settings,
    sun_anchor,
    sun_event_anchor,
    whole,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from .color_and_brightness import SunLightSettings
    from .timeline import SunTimes


# --- Timelines with keyframes
#
# Their keyframes had values, scenes or the whole sun curve of the profile, with
# changed options. The oldest ones had one list of keyframes for everything.

_KEYFRAME_SHAPES = {"tanh": "smooth"}
_OLD_BLEND_OUT = 30  # Minutes from a scene or the sun curve to a value.

type OldCurve = Callable[[dict[str, Any]], tuple[SunLightSettings, str | None, float]]


# --- The first points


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
            "minutes": None if minutes is None else whole(minutes),
            "from": origin,
        },
    }


def _earlier_points(
    settings: SunLightSettings,
    scene: str | None,
    scene_transition: float,
    sun: SunTimes,
    year: int,
) -> dict[str, Any]:
    """Get the points that the first version with points made of a profile."""

    def at(event: str, extra: float = 0) -> dict[str, Any]:
        return sun_event_anchor(settings, sun, year, event, extra)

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
            return sun_anchor(event)
        return {"type": "halfway", "points": [first, last]}

    duration = minutes(settings.evening_duration)
    evening_at = sun_anchor("sunset", minutes(settings.evening_offset) + duration)

    def evening(value: Any) -> dict[str, Any]:
        return _point("Evening", evening_at, value, "linear", duration)

    def ramps(track: str, low: Any, high: Any, level: Any) -> list[dict[str, Any]]:
        """Points of the linear and tanh modes, around sunrise and sunset."""
        prefix = "brightness_mode" if track == BRIGHTNESS else "color_temp_mode"
        shape = "linear" if getattr(settings, prefix) == "linear" else "smooth"
        dark, light = (
            minutes(getattr(settings, f"{prefix}_time_{part}"))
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

    return {
        BRIGHTNESS: brightness,
        COLOR: color,
        SCENES: scenes_from_settings(settings, scene, scene_transition, sun, year),
    }


# --- Keyframes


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
        return clock_anchor(max(0, min(LAST_MINUTE, round(minute))))
    return anchor


def _keyframes_to_points(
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
                own = _earlier_points(settings, scene, transition, sun, year)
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
                        "shape": _KEYFRAME_SHAPES.get(easing, easing),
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


# --- Points with lines that had their own start

_ANCHOR_DEFAULTS = {
    "clock": {},
    "sun": {"elevation": 0, "follow": 100},
    "point": {},
    "halfway": {},
}


def _complete(point: dict[str, Any]) -> dict[str, Any]:
    """Fill in what is optional, to compare points."""
    anchor = point["anchor"]
    if anchor["type"] != "clock":
        anchor = {
            **_ANCHOR_DEFAULTS[anchor["type"]],
            "offset": 0,
            "earliest": None,
            "latest": None,
            **anchor,
        }
    return {"name": "", "lights": {}, "auto_on": False, **point, "anchor": anchor}


def _shift(anchor: dict[str, Any], by: float) -> dict[str, Any]:
    if anchor["type"] == "clock":
        return clock_anchor(anchor["minute"] + by)
    moved = {**anchor, "offset": whole(anchor.get("offset", 0) + by)}
    for key in ("earliest", "latest"):
        if (limit := anchor.get(key)) is not None:
            moved[key] = whole(max(0, min(2 * DAY_MINUTES, limit + by)))
    return moved


def _new_anchor(anchor: dict[str, Any]) -> dict[str, Any]:
    if anchor["type"] == "halfway":
        return {**anchor, "type": "between", "percent": 50}
    return anchor


def _points_to_lines(
    timeline: dict[str, Any],
    track: str,
    sun: SunTimes,
    year: int,
) -> list[dict[str, Any]]:
    """Give a line that starts between two points a point for its start."""

    def typical(anchor: dict[str, Any]) -> float:
        offset = 0.0
        while anchor["type"] == "point":
            offset += anchor.get("offset", 0)
            anchor = next(
                p["anchor"]
                for p in timeline[anchor["track"]]
                if p["id"] == anchor["id"]
            )
        return _typical_minute(anchor, sun, year) + offset

    old = timeline[track]
    points: list[dict[str, Any]] = []
    for index, point in enumerate(old):
        line = point["line"]
        length, shape = line["minutes"], line["shape"]
        anchor = point["anchor"]
        gap = (typical(anchor) - typical(old[index - 1]["anchor"])) % DAY_MINUTES
        new = {
            **point,
            "anchor": _new_anchor(anchor),
            "line": {"shape": shape, "plain": shape},
        }
        if length is not None and (length < gap or len(old) == 1):
            # The smooth line was at 5 % and 95 % at its ends.
            tail = length / 2 if shape == "smooth" and 1.5 * length < gap else 0
            start = {
                "id": f"{point['id'][:57]}_starts",
                "name": f"{point.get('name', '')[:57]} starts".strip().capitalize(),
                "anchor": _shift(new["anchor"], -length - tail),
                "value": None,
                "line": {"shape": "linear", "plain": "linear"},
                "auto_on": point.get("auto_on", False),
            }
            new["auto_on"] = False
            new["anchor"] = _shift(new["anchor"], tail)
            points.append(start)
        points.append(new)
    return points


def convert_timeline(
    old: dict[str, Any],
    curve: OldCurve,
    sun: SunTimes,
    year: int,
) -> dict[str, Any]:
    """Convert a timeline of an earlier version.

    A track that still has the points that were made of the profile gets the points
    that are made of it now, which do exactly the same.
    """
    if "keyframes" in old or "sun" in old:
        old = _keyframes_to_points(old, curve, sun, year)
    settings, scene, transition = curve({})
    earlier = _earlier_points(settings, scene, transition, sun, year)
    now = points_from_settings(settings, scene, transition, sun, year)
    new = {key: old[key] for key in ("id", "name", "days")}
    for track in TRACKS:
        if [_complete(p) for p in old[track]] == [_complete(p) for p in earlier[track]]:
            new[track] = now[track]
        else:
            new[track] = _points_to_lines(old, track, sun, year)
    new[SCENES] = [
        {
            **scene,
            "anchor": _new_anchor(scene["anchor"]),
            "end": scene["end"] and _new_anchor(scene["end"]),
        }
        for scene in old[SCENES]
    ]
    return new
