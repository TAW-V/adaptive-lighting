"""Turn the sun-based settings of a profile into the points of a timeline.

Lines with the shape "adaptive" are what `SunLightSettings` calculates, so the points are
only at the moments where that changes direction. The value that a point has is what
the profile does at that moment.
"""

from __future__ import annotations

import datetime
import math
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from .timeline import ADAPTIVE, BRIGHTNESS, COLOR, DAY_MINUTES, SCENES

if TYPE_CHECKING:

    from .color_and_brightness import SunLightSettings
    from .timeline import SunTimes

# A limit that the sun stays this many minutes away from all year is left out.
_MARGIN = 5
_NO_LIMITS = {"earliest": None, "latest": None}


def minutes(time: datetime.time | timedelta) -> float:
    """Convert a time of the day or a duration to minutes."""
    if isinstance(time, timedelta):
        return whole(time.total_seconds() / 60)
    return whole(time.hour * 60 + time.minute + time.second / 60)


def whole(value: float) -> float:
    """Store whole numbers without decimals."""
    return int(value) if value == int(value) else value


def sun_event_anchor(
    settings: SunLightSettings,
    sun: SunTimes,
    year: int,
    event: str,
    extra: float = 0,
) -> dict[str, Any]:
    """Anchor some minutes from the sunrise or sunset that the profile uses."""
    fixed = getattr(settings, f"{event}_time")
    offset = minutes(getattr(settings, f"{event}_offset"))
    earliest, latest = (
        None if limit is None else minutes(limit)
        for limit in (
            getattr(settings, f"min_{event}_time"),
            getattr(settings, f"max_{event}_time"),
        )
    )
    if fixed is not None:
        minute = minutes(fixed) + offset
        if earliest is not None:
            minute = max(minute, earliest)
        if latest is not None:
            minute = min(minute, latest)
        return clock_anchor(minute + extra)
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
            return clock_anchor(limit + extra)
    limits = (
        (
            None
            if limit is None or not 0 <= limit + extra < 2 * DAY_MINUTES
            else whole(limit + extra)
        )
        for limit in (earliest, latest)
    )
    return sun_anchor(
        event,
        offset + extra,
        **dict(zip(_NO_LIMITS, limits, strict=True)),
    )


def clock_anchor(minute: float) -> dict[str, Any]:
    """Get an anchor at a minute of the day."""
    return {"type": "clock", "minute": whole(minute % DAY_MINUTES)}


def sun_anchor(event: str, offset: float = 0, **limits: Any) -> dict[str, Any]:
    """Get an anchor some minutes from a sun event."""
    return {"type": "sun", "event": event, "offset": whole(offset), **limits}


def _point(
    name: str,
    anchor: dict[str, Any],
    value: Any,
    plain: str = "linear",
    point_id: str | None = None,
) -> dict[str, Any]:
    """Get a point; without a value, it goes on from the point before it."""
    return {
        "id": point_id or name.lower().replace(" ", "_"),
        "name": name,
        "anchor": anchor,
        "value": value,
        "line": {"shape": ADAPTIVE, "plain": plain},
    }


def _between(first: str, last: str, percent: float = 50) -> dict[str, Any]:
    return {"type": "between", "points": [first, last], "percent": percent}


class _Curve:
    """Makes the points of one profile."""

    def __init__(
        self,
        settings: SunLightSettings,
        scene: str | None,
        sun: SunTimes,
        year: int,
    ) -> None:
        self.settings = settings
        self.sun = sun
        self.year = year
        self.toward_sleep = settings.adapt_until_sleep and scene is None
        self.limited = any(
            getattr(settings, f"{prefix}{event}_time") is not None
            for prefix in ("", "min_", "max_")
            for event in ("sunrise", "sunset")
        )

    def at(self, event: str, extra: float = 0) -> dict[str, Any]:
        """Some minutes from the sunrise or sunset that the profile uses."""
        return sun_event_anchor(self.settings, self.sun, self.year, event, extra)

    def middle(self, event: str, first: str, last: str) -> dict[str, Any]:
        """The solar noon or midnight that the profile uses."""
        return _between(first, last) if self.limited else sun_anchor(event)

    def evening(self, level: Any, *, sets_level: bool = True) -> list[dict[str, Any]]:
        """From the real sunset toward the evening level."""
        start = minutes(self.settings.evening_offset)
        end = start + max(0, minutes(self.settings.evening_duration))
        points = [
            _point("Evening starts", sun_anchor("sunset", start), None),
            _point("Evening", sun_anchor("sunset", end), level),
        ]
        return points if sets_level else points[:1]

    def before_evening(self, extra: float) -> bool:
        """Whether some minutes from the sunset of the profile can be before it.

        The evening starts at the real sunset. On the days on which the ramp for the
        night has begun by then, that is where the lights start to change.
        """
        start = minutes(self.settings.evening_offset)
        for day in range(0, 365, 10):
            date = datetime.date(self.year, 1, 1) + timedelta(days=day)
            anchor = {"earliest": None, "latest": None, **self.at("sunset", extra)}
            real = self.sun.minute("sunset", 0, date)
            if anchor["type"] == "clock":
                at = anchor["minute"]
            else:
                at = real + anchor["offset"]
                if anchor["earliest"] is not None:
                    at = max(at, anchor["earliest"])
                if anchor["latest"] is not None:
                    at = min(at, anchor["latest"])
            if at < real + start - 1:
                return True
        return False

    def ramps(
        self,
        track: str,
        low: Any,
        high: Any,
        level: Any,
        share: float,
    ) -> list[dict[str, Any]]:
        """Points of the linear and tanh modes, around sunrise and sunset.

        `share` is where the evening level is between the lowest and highest value.
        """
        settings = self.settings
        prefix = "brightness_mode" if track == BRIGHTNESS else "color_temp_mode"
        linear = getattr(settings, prefix) == "linear"
        plain = "linear" if linear else "smooth"
        dark, light = (
            minutes(getattr(settings, f"{prefix}_time_{part}"))
            for part in ("dark", "light")
        )
        length = max(0, dark + light)
        if not length:
            dark = light = 0
        # The tanh modes are at 5 % and 95 % at the ends of their ramp: it looks
        # finished another half of its length further.
        tail = 0 if linear else length / 2
        dimming, warming = ("Dimming", "Night"), ("Warming", "Warmest")
        starts, ends = dimming if track == BRIGHTNESS else warming
        points = [
            _point("Morning starts", self.at("sunrise", -dark - tail), None),
            _point(
                "Day" if track == BRIGHTNESS else "Coolest",
                self.at("sunrise", light + tail),
                high,
                plain,
                "morning",
            ),
        ]
        begin = -light - tail
        if level is not None:
            if self.before_evening(begin):
                anchor = self.at("sunset", begin)
                points.append(_point(f"Early {starts.lower()}", anchor, None))
            points += self.evening(level)
            if share <= 0:
                return points  # It is as low as it gets.
            # Where the line for the night drops below the evening level.
            if linear:
                begin = dark - share * length
            else:
                steepness = 2 * math.atanh(0.9) / length if length else math.inf
                middle = (dark - light) / 2
                begin = middle + math.atanh(1 - 2 * share) / steepness
            if not linear:
                plain = "fast_start"  # It is on its way already.
        points += [
            _point(f"{starts} starts", self.at("sunset", math.floor(begin)), None),
            _point(ends, self.at("sunset", dark + tail), low, plain, "night"),
        ]
        if not length and level is None:
            # Both at the same time: what it was until then can't be calculated.
            for index, value in ((0, low), (2, high)):
                points[index]["value"] = value
                points[index]["line"]["shape"] = "linear"
        return points

    def brightness(self) -> list[dict[str, Any]]:
        settings = self.settings
        low, high = settings.min_brightness, settings.max_brightness
        level = settings._evening_brightness
        share = 0.0 if level is None or high == low else (level - low) / (high - low)
        if settings.brightness_mode != "default":
            return self.ramps(BRIGHTNESS, low, high, level, share)
        # Full by day, and through the night to the lowest level in the middle.
        points = [
            _point(
                "Midnight",
                self.middle("midnight", "sunset", "sunrise"),
                low,
                "ease_out",
            ),
            _point("Sunrise", self.at("sunrise"), high, "ease_in"),
            _point("Sunset", self.at("sunset"), None),
        ]
        if level is not None:
            points += self.evening(level)
            if share > 0:
                percent = math.floor(1000 * (1 - math.sqrt(share))) / 10
                anchor = _between("sunset", "midnight", percent)
                points.append(_point("Dimming starts", anchor, None))
        return points

    def color(self) -> list[dict[str, Any]]:
        settings = self.settings
        low, high = settings.min_color_temp, settings.max_color_temp
        warm, cool = {"kelvin": low}, {"kelvin": high}
        kelvin = settings._evening_color_temp
        level = None if kelvin is None or kelvin >= high else {"kelvin": round(kelvin)}
        share = 0.0 if level is None else (kelvin - low) / (high - low)  # type: ignore[operator]
        ramp = settings.color_temp_mode != "default"
        if ramp:
            points = self.ramps(COLOR, warm, cool, level, share)
            sunrise, sunset = "morning_starts", points[-1]["id"]
        else:
            sunrise, sunset = "sunrise", "sunset"
            points = [
                _point(
                    "Sunrise",
                    self.at("sunrise"),
                    warm,
                    "ease_in" if self.toward_sleep else "linear",
                ),
                _point(
                    "Coolest",
                    self.middle("noon", "sunrise", "sunset"),
                    cool,
                    "ease_out",
                    "midday",
                ),
            ]
            if level is not None:
                points += self.evening(level)
                if share > 0:
                    # The line toward the sunset is a parabola from the coolest point.
                    percent = math.floor(1000 * math.sqrt(1 - share)) / 10
                    anchor = _between("midday", "sunset", percent)
                    points.append(_point("Warming starts", anchor, None))
            plain = "ease_in" if points[-1]["id"] == "midday" else "linear"
            points.append(_point("Warmest", self.at("sunset"), warm, plain, "sunset"))
        if self.toward_sleep:
            points = self._toward_sleep(points, sunrise, sunset, ramp=ramp)
        return points

    def _toward_sleep(
        self,
        points: list[dict[str, Any]],
        sunrise: str,
        sunset: str,
        *,
        ramp: bool,
    ) -> list[dict[str, Any]]:
        """Go on to the sleep color in the middle of the night, and back."""
        settings = self.settings
        asleep = (
            {"rgb": list(settings.sleep_rgb_color)}
            if settings.sleep_rgb_or_color_temp == "rgb_color"
            else {"kelvin": settings.sleep_color_temp}
        )
        dark = None
        if ramp:
            dark = max(0, minutes(settings.color_temp_mode_time_dark))
            points[0]["anchor"] = self.at("sunrise", -dark)
        elif settings.transition_until_sleep_after_ramp:
            dark = minutes(settings.brightness_mode_time_dark)
        if dark is not None and dark >= 0:
            start = _point("Toward sleep starts", self.at("sunset", dark), None)
            if ramp and sunset == "night":
                points[-1] = start  # The end of the ramp comes after it.
                sunset = start["id"]
            else:
                points.append(start)
        middle = _between(sunset, sunrise) if self.limited else sun_anchor("midnight")
        return [_point("Midnight", middle, asleep, "ease_out"), *points]


def points_from_settings(
    settings: SunLightSettings,
    scene: str | None,
    scene_transition: float,
    sun: SunTimes,
    year: int,
) -> dict[str, Any]:
    """Get the points and scenes that do what a profile does without a timeline."""
    curve = _Curve(settings, scene, sun, year)
    return {
        BRIGHTNESS: curve.brightness(),
        COLOR: curve.color(),
        SCENES: scenes_from_settings(settings, scene, scene_transition, sun, year),
    }


def scenes_from_settings(
    settings: SunLightSettings,
    scene: str | None,
    scene_transition: float,
    sun: SunTimes,
    year: int,
) -> list[dict[str, Any]]:
    """Get the scene that a profile uses in the night, if any."""
    if not settings.adapt_until_sleep or scene is None:
        return []
    dark = (
        minutes(settings.brightness_mode_time_dark)
        if settings.transition_until_sleep_after_ramp
        else 0
    )
    return [
        {
            "id": "night",
            "anchor": sun_event_anchor(settings, sun, year, "sunset", dark),
            "end": sun_event_anchor(settings, sun, year, "sunrise"),
            "entity_id": scene,
            "transition": whole(min(100, scene_transition / 60)),
        },
    ]
