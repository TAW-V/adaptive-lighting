"""Keyframe timelines: the brightness and color of a profile through the day.

A timeline is an ordered list of keyframes. Each keyframe is anchored to the
clock or to the sun and says how the lights look from then on: a brightness and
color (optionally different per light), a Home Assistant scene/script, or the
sun curve: Adaptive Lighting's own calculation, which goes on until the next
keyframe. The keyframe also says how the lights get there: gradually from the previous
keyframe ("blend"), or in the last minutes before it ("fade").

This module only calculates. It has no knowledge of entities or service calls;
`switch.py` uses the result in place of the sun-based settings.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass
from datetime import timedelta
from functools import cached_property
from itertools import pairwise
from typing import TYPE_CHECKING, Any, NamedTuple

import astral.sun
from homeassistant.util.color import color_temperature_to_rgb

from .color_and_brightness import scaled_tanh

if TYPE_CHECKING:
    from collections.abc import Callable

    from astral import Observer

    from .color_and_brightness import SunLightSettings

SELECT_AUTOMATIC = "Automatic"
SELECT_SUN = "Sun curve"

SUN_EVENTS = ("dawn", "sunrise", "noon", "sunset", "dusk", "rising", "setting")
EASINGS = ("linear", "ease_in", "ease_out", "ease_in_out", "tanh")

DAY_MINUTES = 24 * 60
LAST_MINUTE = DAY_MINUTES - 1
# A scene or the sun curve can't be blended out of gradually from the moment it
# starts: it would never be shown. Such a blend takes at most this long.
MAX_BLEND_OUT = 30
_YEAR_SAMPLE_DAYS = 5
# Used where the sun event doesn't occur on any day of the year.
_FALLBACK_MINUTES = {
    "dawn": 6 * 60,
    "sunrise": 6 * 60 + 30,
    "rising": 6 * 60 + 30,
    "noon": 12 * 60,
    "sunset": 18 * 60,
    "setting": 18 * 60,
    "dusk": 18 * 60 + 30,
}

type RGB = tuple[int, int, int]


@dataclass(frozen=True, slots=True)
class LightValue:
    """What one light should show; `kelvin` is None for a color."""

    brightness: float
    kelvin: int | None
    rgb: RGB


class Curve(NamedTuple):
    """The sun curve with the settings of a keyframe."""

    settings: SunLightSettings
    scene: str | None  # Owns the lights in the `transition_until_sleep` phase.
    scene_transition: float


type SceneValues = Callable[[str, str | None], LightValue | None]
type Curves = Callable[[dict[str, Any]], Curve]


def kelvin_to_rgb(kelvin: float) -> RGB:
    """Convert a color temperature to a rounded RGB color."""
    r, g, b = color_temperature_to_rgb(kelvin)
    return round(r), round(g), round(b)


def light_value(data: dict[str, Any]) -> LightValue:
    """Create a `LightValue` from its stored form."""
    color = data["color"]
    if (kelvin := color.get("kelvin")) is not None:
        return LightValue(float(data["brightness"]), kelvin, kelvin_to_rgb(kelvin))
    return LightValue(float(data["brightness"]), None, tuple(color["rgb"]))


def ease(fraction: float, easing: str) -> float:
    """Shape a 0-1 progress."""
    x = max(0.0, min(1.0, fraction))
    if easing == "ease_in":
        return x * x
    if easing == "ease_out":
        return 1 - (1 - x) ** 2
    if easing == "ease_in_out":
        return x * x * (3 - 2 * x)
    if easing == "tanh":
        # The shape of `brightness_mode: tanh`, which goes from 5 % to 95 % of its
        # range in the ramp, stretched to start at 0 and end at 1.
        y = scaled_tanh(x, x1=0, x2=1, y1=0.05, y2=0.95, y_min=0, y_max=1)
        return round(max(0.0, min(1.0, (y - 0.05) / 0.9)), 9)
    return x


def _mix_rgb(start: RGB, end: RGB, x: float) -> RGB:
    """Mix two colors in linear light, at full value (brightness is separate)."""
    mixed = [
        (1 - x) * (a / 255) ** 2.2 + x * (b / 255) ** 2.2
        for a, b in zip(start, end, strict=True)
    ]
    peak = max(mixed) or 1.0
    r, g, b = (round(255 * (value / peak) ** (1 / 2.2)) for value in mixed)
    return r, g, b


def mix(start: LightValue, end: LightValue, x: float) -> LightValue:
    """Interpolate between two values; color temperatures in mired."""
    if x <= 0 or start == end:
        return start
    if x >= 1:
        return end
    brightness = start.brightness + (end.brightness - start.brightness) * x
    if start.kelvin is not None and end.kelvin is not None:
        mired = 1e6 / start.kelvin + (1e6 / end.kelvin - 1e6 / start.kelvin) * x
        kelvin = round(1e6 / mired)
        return LightValue(brightness, kelvin, kelvin_to_rgb(kelvin))
    return LightValue(brightness, None, _mix_rgb(start.rgb, end.rgb, x))


class SunTimes:
    """Local clock times of sun events, cached."""

    def __init__(self, observer: Observer, tz: datetime.tzinfo) -> None:
        """Initialize for a location."""
        self.observer = observer
        self.tz = tz
        self._minutes: dict[tuple[str, float, datetime.date], float | None] = {}
        self._ranges: dict[tuple[str, float, int], tuple[float, float]] = {}

    def _calculate(
        self,
        event: str,
        elevation: float,
        date: datetime.date,
    ) -> float | None:
        kwargs = {"date": date, "tzinfo": self.tz}
        try:
            if event in ("rising", "setting"):
                time = astral.sun.time_at_elevation(
                    self.observer,
                    elevation,
                    direction=(
                        astral.sun.SunDirection.RISING
                        if event == "rising"
                        else astral.sun.SunDirection.SETTING
                    ),
                    **kwargs,
                )
            else:
                time = getattr(astral.sun, event)(self.observer, **kwargs)
        except ValueError:
            return None  # E.g. no sunset on this day.
        time = time.astimezone(self.tz)
        return time.hour * 60 + time.minute + time.second / 60

    def _on_day(
        self,
        event: str,
        elevation: float,
        date: datetime.date,
    ) -> float | None:
        key = (event, elevation, date)
        if key not in self._minutes:
            if len(self._minutes) > 5000:
                self._minutes.clear()
            self._minutes[key] = self._calculate(event, elevation, date)
        return self._minutes[key]

    def minute(self, event: str, elevation: float, date: datetime.date) -> float:
        """Minute of the day of the event, or on the nearest day that has it."""
        for days in range(184):
            for sign in (-1, 1):
                other = date + timedelta(days=sign * days)
                if (minute := self._on_day(event, elevation, other)) is not None:
                    return minute
        return _FALLBACK_MINUTES[event]

    def year_range(
        self,
        event: str,
        elevation: float,
        year: int,
    ) -> tuple[float, float]:
        """Earliest and latest minute of the event in a year."""
        key = (event, elevation, year)
        if key not in self._ranges:
            start = datetime.date(year, 1, 1)
            minutes = [
                minute
                for day in range(0, 366, _YEAR_SAMPLE_DAYS)
                if (minute := self._on_day(event, elevation, start + timedelta(day)))
                is not None
            ]
            fallback = _FALLBACK_MINUTES[event]
            self._ranges[key] = (
                min(minutes, default=fallback),
                max(minutes, default=fallback),
            )
        return self._ranges[key]


@dataclass(frozen=True, slots=True)
class Occurrence:
    """A keyframe on a certain day; the lights start changing at `start`."""

    keyframe: dict[str, Any]
    timeline_name: str
    at: datetime.datetime

    @property
    def scene(self) -> str | None:
        """The scene or script of this keyframe, if it has one."""
        look = self.keyframe["look"]
        return look["entity_id"] if look["type"] == "scene" else None

    @property
    def curve(self) -> dict[str, Any] | None:
        """The settings of the sun curve, if this keyframe follows it."""
        look = self.keyframe["look"]
        return look["settings"] if look["type"] == "sun" else None

    @property
    def lights(self) -> dict[str, Any]:
        """The lights with their own setting."""
        return self.keyframe["look"].get("lights", {})

    def value(self, light: str | None) -> LightValue:
        """What the light (None: any light without its own setting) shows."""
        return light_value(self.lights.get(light) or self.keyframe["look"])

    def continues(self, previous: Occurrence) -> bool:
        """Whether this keyframe goes on with the same sun curve."""
        return self.curve is not None and self.curve == previous.curve


@dataclass(frozen=True)
class Position:
    """Where a timeline is at a certain moment."""

    previous: Occurrence
    next: Occurrence
    start: datetime.datetime  # When the change toward `next` starts.
    fraction: float  # Eased progress of that change, 0-1; -1 before it.
    moment: datetime.datetime
    scene_values: SceneValues | None = None
    curves: Curves | None = None

    def _on_curve(self, occurrence: Occurrence) -> tuple[str | None, LightValue] | None:
        """The scene that owns the lights and the values of a sun curve now."""
        if occurrence.curve is None:
            return None
        assert self.curves is not None
        curve = self.curves(occurrence.curve)
        values = curve.settings.brightness_and_color(self.moment, is_sleep=False)
        return (
            curve.scene if values["in_sleep_transition"] else None,
            LightValue(
                values["brightness_pct"],
                None if values["force_rgb_color"] else values["color_temp_kelvin"],
                values["rgb_color"],
            ),
        )

    @cached_property
    def _previous_curve(self) -> tuple[str | None, LightValue] | None:
        return self._on_curve(self.previous)

    @cached_property
    def _next_curve(self) -> tuple[str | None, LightValue] | None:
        return self._on_curve(self.next)

    @cached_property
    def changing(self) -> bool:
        """Whether the lights are changing toward the next keyframe.

        They can't change gradually toward a sun curve while its scene owns the
        lights: that scene starts, with its own transition, at the keyframe.
        """
        if self.fraction < 0:
            return False
        return self._next_curve is None or self._next_curve[0] is None

    @property
    def progress(self) -> float:
        """Progress of the change toward the next keyframe; -1 before it."""
        return self.fraction if self.changing else -1.0

    @property
    def current(self) -> Occurrence:
        """The keyframe that determines the look: the next one once it starts."""
        return self.next if self.changing and self.next.scene else self.previous

    @property
    def curve(self) -> dict[str, Any] | None:
        """The settings of the sun curve, while the lights just follow it."""
        return None if self.changing else self.previous.curve

    @property
    def scene(self) -> str | None:
        """The scene or script that owns the lights now."""
        if self.changing:
            return self.next.scene
        if self._previous_curve is not None:
            return self._previous_curve[0]
        return self.previous.scene

    @property
    def differs_per_light(self) -> bool:
        """Whether lights can get different values."""
        if self.curve is not None:
            return False
        return any(
            occurrence.scene is not None
            or occurrence.lights
            or (occurrence.curve is not None and self._on_curve(occurrence)[0])
            for occurrence in (self.previous, self.next)
        )

    def value(self, light: str | None = None) -> LightValue:
        """What the light shows; not to be used while a scene owns the lights."""
        if self._previous_curve is not None:
            scene, start = self._previous_curve
        else:
            scene = self.previous.scene
            start = None if scene else self.previous.value(light)
        if scene is not None and self.scene_values is not None:
            start = self.scene_values(scene, light) or start
        if not self.changing:
            assert start is not None
            return start
        end = self._next_curve[1] if self._next_curve else self.next.value(light)
        return end if start is None else mix(start, end, self.progress)


class TimelineEngine:
    """Evaluates the timelines of one profile."""

    def __init__(
        self,
        profile: dict[str, Any],
        sun: SunTimes,
        scene_values: SceneValues | None = None,
        curves: Curves | None = None,
    ) -> None:
        """Initialize with a validated profile."""
        self.sun = sun
        self.timelines: list[dict[str, Any]] = profile["timelines"]
        self.selection: str = profile["selection"]
        self._scene_values = scene_values
        self._curves = curves
        self._forced: dict[datetime.date, str] = {}
        self._days: dict[datetime.date, list[Occurrence]] = {}

    @property
    def enabled(self) -> bool:
        """Whether a timeline (and not the sun curve) is selected."""
        return bool(self.timelines) and self.selection != SELECT_SUN

    def show_on(self, date: datetime.date, timeline_id: str) -> None:
        """Use a timeline on a day, whatever its weekdays (for the editor)."""
        self._forced[date] = timeline_id
        self._days.clear()

    def timeline_on(self, date: datetime.date) -> dict[str, Any]:
        """Return the timeline of a day."""
        if (forced := self._forced.get(date)) is not None:
            return next(t for t in self.timelines if t["id"] == forced)
        for timeline in self.timelines:
            if timeline["name"] == self.selection:
                return timeline
        return next(
            (t for t in self.timelines if date.weekday() in t["days"]),
            self.timelines[0],
        )

    def _shift(
        self,
        anchor: dict[str, Any],
        minute: float,
        year: int,
    ) -> float:
        """Apply how closely the sun is followed, the offset and the limits."""
        low, high = self.sun.year_range(anchor["event"], anchor["elevation"], year)
        middle = (low + high) / 2
        minute = middle + (minute - middle) * anchor["follow"] / 100
        minute += anchor["offset"]
        if anchor["earliest"] is not None:
            minute = max(minute, anchor["earliest"])
        if anchor["latest"] is not None:
            minute = min(minute, anchor["latest"])
        return max(0.0, min(float(LAST_MINUTE), minute))

    def minute_on(self, keyframe: dict[str, Any], date: datetime.date) -> float:
        """Minute of the day of a keyframe, regardless of its neighbours."""
        anchor = keyframe["anchor"]
        if anchor["type"] == "clock":
            return float(anchor["minute"])
        minute = self.sun.minute(anchor["event"], anchor["elevation"], date)
        return self._shift(anchor, minute, date.year)

    def span(self, keyframe: dict[str, Any], year: int) -> tuple[float, float]:
        """Earliest and latest minute of a keyframe in a year."""
        anchor = keyframe["anchor"]
        if anchor["type"] == "clock":
            return float(anchor["minute"]), float(anchor["minute"])
        low, high = self.sun.year_range(anchor["event"], anchor["elevation"], year)
        return self._shift(anchor, low, year), self._shift(anchor, high, year)

    def ordered(self, timeline: dict[str, Any], year: int) -> list[dict[str, Any]]:
        """Keyframes in the order they have the whole year."""
        return sorted(
            timeline["keyframes"],
            key=lambda keyframe: sum(self.span(keyframe, year)),
        )

    def minutes(
        self,
        timeline: dict[str, Any],
        date: datetime.date,
    ) -> list[tuple[dict[str, Any], float]]:
        """Keyframes of a day with their time, always in the same order.

        A sun keyframe that would cross its neighbour on this day stays a minute
        away from it.
        """
        keyframes = self.ordered(timeline, date.year)
        minutes = [self.minute_on(keyframe, date) for keyframe in keyframes]
        for i in range(1, len(minutes)):
            minutes[i] = max(minutes[i], minutes[i - 1] + 1)
        limit = float(LAST_MINUTE)
        for i in reversed(range(len(minutes))):
            minutes[i] = min(minutes[i], limit)
            limit = minutes[i] - 1
        return list(zip(keyframes, minutes, strict=True))

    def moment(self, date: datetime.date, minute: float) -> datetime.datetime:
        """Convert a local minute of a day to UTC."""
        whole = int(minute)
        time = datetime.time(
            whole // 60,
            whole % 60,
            min(59, round((minute - whole) * 60)),
        )
        local = datetime.datetime.combine(date, time, tzinfo=self.sun.tz)
        return local.astimezone(datetime.UTC)

    def day(self, date: datetime.date) -> list[Occurrence]:
        """All keyframes of a day."""
        if date not in self._days:
            if len(self._days) > 40:
                self._days.clear()
            timeline = self.timeline_on(date)
            self._days[date] = [
                Occurrence(keyframe, timeline["name"], self.moment(date, minute))
                for keyframe, minute in self.minutes(timeline, date)
            ]
        return self._days[date]

    @staticmethod
    def _start(previous: Occurrence, following: Occurrence) -> datetime.datetime:
        """When the lights start changing toward `following`."""
        if following.continues(previous):
            return following.at
        transition = following.keyframe["transition"]
        if transition["type"] == "blend" and following.scene is None:
            if previous.scene is None and previous.curve is None:
                return previous.at
            minutes = MAX_BLEND_OUT
        else:
            minutes = transition["minutes"]
        return max(previous.at, following.at - timedelta(minutes=minutes))

    def _around(self, date: datetime.date) -> list[Occurrence]:
        return [
            occurrence
            for days in (-1, 0, 1)
            for occurrence in self.day(date + timedelta(days=days))
        ]

    def position(self, now: datetime.datetime) -> Position:
        """Return where the timeline is at a moment."""
        occurrences = self._around(now.astimezone(self.sun.tz).date())
        index = max(i for i, item in enumerate(occurrences) if item.at <= now)
        previous, following = occurrences[index], occurrences[index + 1]
        start = self._start(previous, following)
        if now < start:
            progress = -1.0
        else:
            length = (following.at - start).total_seconds()
            fraction = (now - start).total_seconds() / length if length else 1.0
            progress = ease(fraction, following.keyframe["transition"]["easing"])
        return Position(
            previous,
            following,
            start,
            progress,
            now,
            self._scene_values,
            self._curves,
        )

    def started_between(
        self,
        begin: datetime.datetime,
        end: datetime.datetime,
    ) -> list[Occurrence]:
        """Keyframes whose change starts after `begin` and not after `end`."""
        occurrences = self._around(end.astimezone(self.sun.tz).date())
        return [
            following
            for previous, following in pairwise(occurrences)
            if begin < self._start(previous, following) <= end
        ]

    def next_boundary(self, now: datetime.datetime) -> datetime.datetime | None:
        """Return when something starts or finishes changing.

        A keyframe that goes on with the same sun curve changes nothing. Returns
        None if nothing changes until the end of tomorrow's timeline.
        """
        occurrences = self._around(now.astimezone(self.sun.tz).date())
        for previous, following in pairwise(occurrences):
            if following.at <= now or (
                following.continues(previous) and not following.keyframe["auto_on"]
            ):
                continue
            start = self._start(previous, following)
            return start if now < start else following.at
        return None
