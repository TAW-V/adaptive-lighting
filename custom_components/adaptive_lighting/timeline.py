"""Keyframe timelines: the brightness and color of a profile through the day.

A timeline has two tracks: one for the brightness and one for the color. Each is
an ordered list of keyframes. A keyframe is anchored to the clock, to the sun or to
another point (a keyframe, or a moment of a sun curve) of the same day. It says what the lights show from then on: a value (optionally different per light) or
the sun curve, Adaptive Lighting's own calculation, which goes on until the next
keyframe. It also says how the lights get there: gradually from the previous
keyframe ("blend"), or in the last minutes before it ("fade").

A scene or script sets both, so it is a keyframe in both tracks. The lights are in
the scene until one of the tracks has its next keyframe; the other track then keeps
what the scene showed until its own next keyframe.

This module only calculates. It has no knowledge of entities or service calls;
`switch.py` uses the result in place of the sun-based settings.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass, field, replace
from datetime import timedelta
from functools import cached_property
from itertools import pairwise
from typing import TYPE_CHECKING, Any, NamedTuple

import astral.sun
from homeassistant.util.color import color_temperature_to_rgb

from .color_and_brightness import scaled_tanh
from .const import (
    CONF_BRIGHTNESS_MODE_TIME_DARK,
    CONF_EVENING_DURATION,
    CONF_EVENING_OFFSET,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from astral import Observer

    from .color_and_brightness import SunLightSettings

BRIGHTNESS = "brightness"
COLOR = "color"
TRACKS = (BRIGHTNESS, COLOR)
SCENES = "scenes"  # The keyframes that are in both tracks.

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
CURVE_MOMENTS = (
    "sunrise",
    "bright",
    "noon",
    "evening",
    "evening_full",
    "dimming",
    "sunset",
    "dimmed",
    "scene",
)

type RGB = tuple[int, int, int]


@dataclass(frozen=True, slots=True)
class LightValue:
    """What one light should show; `kelvin` is None for a color."""

    brightness: float
    kelvin: int | None
    rgb: RGB


class Curve(NamedTuple):
    """The sun curve with the options of a keyframe."""

    settings: SunLightSettings
    scene: str | None  # Owns the lights in the `transition_until_sleep` phase.
    scene_transition: float


type SceneValues = Callable[[str, str | None], LightValue | None]
type Options = dict[str, Any]
type Curves = Callable[[Options], Curve]


def kelvin_to_rgb(kelvin: float) -> RGB:
    """Convert a color temperature to a rounded RGB color."""
    r, g, b = color_temperature_to_rgb(kelvin)
    return round(r), round(g), round(b)


# What a keyframe of one track leaves to the other one.
_BLANK = LightValue(100.0, 2700, kelvin_to_rgb(2700))


def track_value(track: str, value: Any) -> LightValue:
    """Create a `LightValue` from the stored value of one track."""
    if track == BRIGHTNESS:
        return replace(_BLANK, brightness=float(value))
    if (kelvin := value.get("kelvin")) is not None:
        return replace(_BLANK, kelvin=kelvin, rgb=kelvin_to_rgb(kelvin))
    return replace(_BLANK, kelvin=None, rgb=tuple(value["rgb"]))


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


@dataclass(frozen=True, slots=True)
class CurveMoment:
    """A moment of a sun curve, and the options that a change of it changes."""

    kind: str
    minute: float  # Of the day.
    # Moving it by a minute changes `option` by `step` seconds; None: impossible.
    option: str | None = None
    value: float | str | None = None
    step: int = 60
    # The option that sets the level at this moment, if there is one.
    level: str | None = None


def curve_moments(  # noqa: PLR0912, PLR0915
    curve: Curve,
    track: str,
    date: datetime.date,
) -> list[CurveMoment]:
    """Describe the moments of the sun curve of a track on a date."""
    settings, tz = curve.settings, curve.settings.timezone
    is_color = track == COLOR
    prefix = "color_temp_mode" if is_color else "brightness_mode"
    lowest = "min_color_temp" if is_color else "min_brightness"
    highest = "max_color_temp" if is_color else "max_brightness"
    evening = "evening_color_temp" if is_color else "evening_brightness"
    evening_value = getattr(settings, f"_{evening}")
    moments: list[CurveMoment] = []

    def add(
        kind: str,
        at: datetime.datetime,
        option: str | None = None,
        step: int = 60,
        level: str | None = None,
    ) -> None:
        local = at.astimezone(tz)
        if local.date() != date:
            return
        value = getattr(settings, option) if option else None
        if isinstance(value, timedelta):
            value = value.total_seconds()
        elif isinstance(value, datetime.time):
            value = str(value)
        minute = round(local.hour * 60 + local.minute + local.second / 60, 1)
        moments.append(CurveMoment(kind, minute, option, value, step, level))

    def option_of(event: str, at: datetime.datetime) -> str:
        for option in (f"{event}_time", f"min_{event}_time", f"max_{event}_time"):
            time = getattr(settings, option)
            if time is not None and at == settings.sun._replace_time(date, time):
                return option
        return f"{event}_offset"

    sunrise, sunset = settings.sun.sunrise(date), settings.sun.sunset(date)
    mode = getattr(settings, prefix)
    dark = getattr(settings, f"{prefix}_time_dark")
    light = getattr(settings, f"{prefix}_time_light")
    # When the evening is in force, it decides the level instead of the highest.
    evening_start = evening_end = None
    if evening_value is not None:
        try:
            real = astral.sun.sunset(settings.astral_observer, date, tzinfo=tz)
        except ValueError:  # No sunset on this day.
            pass
        else:
            evening_start = max(real + settings.evening_offset, sunrise)
            evening_end = evening_start + settings.evening_duration

    def level_at(at: datetime.datetime, usual: str | None) -> str | None:
        if evening_end is not None and evening_end <= at:
            return evening
        return usual

    night = settings.adapt_until_sleep and curve.scene is not None
    night_at = sunset
    if settings.transition_until_sleep_after_ramp:
        night_at += settings.brightness_mode_time_dark
    if mode == "default":
        # By day the brightness is at its highest, the color at its lowest.
        sun_level = lowest if is_color else highest
        add("sunrise", sunrise, option_of("sunrise", sunrise), level=sun_level)
        if is_color:
            add("noon", sunrise + (sunset - sunrise) / 2, level=highest)
    else:
        sun_level = None
        add("sunrise", sunrise, option_of("sunrise", sunrise))
        option = f"{prefix}_time_light"
        add("bright", sunrise + light, option, level=highest)
        add("dimming", sunset - light, option, -60, level_at(sunset - light, highest))
        if not night or night_at > sunset + dark:
            add("dimmed", sunset + dark, f"{prefix}_time_dark", level=lowest)
    if not (night and night_at == sunset):
        add(
            "sunset",
            sunset,
            option_of("sunset", sunset),
            level=None if sun_level is None else level_at(sunset, sun_level),
        )
    if night:
        option = option_of("sunset", sunset)
        if settings.transition_until_sleep_after_ramp:
            # The dimming of the brightness decides this, also for the color.
            option = None if is_color else CONF_BRIGHTNESS_MODE_TIME_DARK
        add("scene", night_at, option)
    if evening_start is not None and evening_end is not None:
        if evening_end > evening_start:
            level = None if is_color else highest
            add("evening", evening_start, CONF_EVENING_OFFSET, level=level)
            add("evening_full", evening_end, CONF_EVENING_DURATION, level=evening)
        else:
            add("evening", evening_start, CONF_EVENING_OFFSET, level=evening)
    return sorted(moments, key=lambda moment: moment.minute)


def find_keyframe(
    timeline: dict[str, Any],
    anchor: dict[str, Any],
) -> dict[str, Any] | None:
    """Find the keyframe that a keyframe with this anchor depends on."""
    return next(
        (k for k in timeline[anchor["track"]] if k["id"] == anchor["id"]),
        None,
    )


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
    """A keyframe of a track on a certain day."""

    track: str
    keyframe: dict[str, Any]
    timeline_name: str
    at: datetime.datetime
    curve: Options | None = None  # The options of the sun curve, if it follows it.

    @property
    def scene(self) -> str | None:
        """The scene or script of this keyframe, if it has one."""
        look = self.keyframe["look"]
        return look["entity_id"] if look["type"] == "scene" else None

    @property
    def lights(self) -> dict[str, Any]:
        """The lights with their own value."""
        return self.keyframe["look"].get("lights", {})

    def value(self, light: str | None) -> LightValue:
        """What the light (None: any light without its own value) shows."""
        value = self.lights.get(light, self.keyframe["look"][self.track])
        return track_value(self.track, value)

    def continues(self, previous: Occurrence) -> bool:
        """Whether this keyframe goes on with the same sun curve."""
        return self.curve is not None and self.curve == previous.curve


@dataclass(frozen=True)
class TrackPosition:
    """Where one track is at a certain moment."""

    previous: Occurrence
    next: Occurrence
    start: datetime.datetime  # When the change toward `next` starts.
    fraction: float  # Eased progress of that change, 0-1; -1 before it.
    moment: datetime.datetime
    before_scene: Occurrence | None  # The last keyframe that isn't a scene.
    scene_values: SceneValues | None = None
    curves: Curves | None = None
    # The calculated curves at this moment, which are often the same for both tracks.
    calculated: dict[Any, tuple[str | None, LightValue]] = field(default_factory=dict)

    def _on_curve(self, options: Options) -> tuple[str | None, LightValue]:
        """The scene that owns the lights and the values of a sun curve now."""
        key = tuple(sorted(options.items()))
        if key in self.calculated:
            return self.calculated[key]
        assert self.curves is not None
        curve = self.curves(options)
        values = curve.settings.brightness_and_color(self.moment, is_sleep=False)
        self.calculated[key] = (
            curve.scene if values["in_sleep_transition"] else None,
            LightValue(
                values["brightness_pct"],
                None if values["force_rgb_color"] else values["color_temp_kelvin"],
                values["rgb_color"],
            ),
        )
        return self.calculated[key]

    @cached_property
    def _previous_curve(self) -> tuple[str | None, LightValue] | None:
        curve = self.previous.curve
        return None if curve is None else self._on_curve(curve)

    @cached_property
    def _next_curve(self) -> tuple[str | None, LightValue] | None:
        curve = self.next.curve
        return None if curve is None else self._on_curve(curve)

    @cached_property
    def changing(self) -> bool:
        """Whether the track is changing toward the next keyframe.

        It can't change gradually toward a sun curve while its scene owns the
        lights: that scene starts, with its own transition, at the keyframe.
        """
        if self.fraction < 0:
            return False
        return self._next_curve is None or self._next_curve[0] is None

    @property
    def gradual(self) -> bool:
        """Whether the value is changing toward the value of the next keyframe."""
        return self.changing and self.next.scene is None

    @property
    def curve(self) -> Options | None:
        """The options of the sun curve, while the track just follows it."""
        return None if self.changing else self.previous.curve

    @property
    def scene(self) -> str | None:
        """The scene or script that this track is in."""
        if self.changing:
            return self.next.scene
        if self._previous_curve is not None:
            return self._previous_curve[0]
        return self.previous.scene

    @property
    def differs_per_light(self) -> bool:
        """Whether lights can get different values."""
        return any(
            occurrence.scene is not None
            or occurrence.lights
            or (occurrence.curve is not None and self._on_curve(occurrence.curve)[0])
            for occurrence in (self.previous, self.next)
        )

    def _start_value(self, light: str | None) -> LightValue | None:
        """What the light showed before the change; None if that is unknown."""
        value = None
        if self._previous_curve is not None:
            scene, value = self._previous_curve
        elif (scene := self.previous.scene) is None:
            return self.previous.value(light)
        if scene is not None and self.scene_values is not None:
            return self.scene_values(scene, light) or value
        return value

    def value(self, light: str | None = None) -> LightValue:
        """What the light shows, of which only the part of this track counts."""
        start = self._start_value(light)
        if self.gradual:
            end = self._next_curve[1] if self._next_curve else self.next.value(light)
            return end if start is None else mix(start, end, self.fraction)
        if start is not None:
            return start
        # The other track has left the scene, which doesn't say what it shows.
        if (before := self.before_scene) is not None and before.curve is None:
            return before.value(light)
        if self.curves is None:
            return _BLANK
        return self._on_curve({} if before is None else before.curve or {})[1]


@dataclass(frozen=True)
class Position:
    """Where a timeline is at a certain moment."""

    brightness: TrackPosition
    color: TrackPosition

    @property
    def tracks(self) -> tuple[TrackPosition, TrackPosition]:
        """Both tracks."""
        return self.brightness, self.color

    @property
    def moment(self) -> datetime.datetime:
        """The moment itself."""
        return self.brightness.moment

    @property
    def timeline_name(self) -> str:
        """The timeline that determines the look: the next one once it starts."""
        track = self.brightness
        current = track.next if track.changing and track.next.scene else track.previous
        return current.timeline_name

    @cached_property
    def scene(self) -> str | None:
        """The scene or script that owns the lights now: both tracks are in it."""
        scene = self.brightness.scene
        return scene if scene is not None and scene == self.color.scene else None

    @cached_property
    def curve(self) -> tuple[Options, Options] | None:
        """The options of the sun curves, while both tracks just follow one."""
        brightness, color = self.brightness.curve, self.color.curve
        if (
            brightness is None
            or color is None
            or self.brightness.scene != self.color.scene
        ):
            return None
        return brightness, color

    @property
    def scene_at(self) -> datetime.datetime | None:
        """When the scene that is starting has to be complete."""
        return max((t.next.at for t in self.tracks if t.changing), default=None)

    @property
    def differs_per_light(self) -> bool:
        """Whether lights can get different values."""
        return self.curve is None and any(t.differs_per_light for t in self.tracks)

    def value(self, light: str | None = None) -> LightValue:
        """What the light shows; not to be used while a scene owns the lights."""
        return replace(
            self.color.value(light),
            brightness=self.brightness.value(light).brightness,
        )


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
        self._days: dict[tuple[str, datetime.date], list[Occurrence]] = {}
        self._moments: dict[tuple[str, str, str, str, datetime.date], float] = {}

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

    def _moment_minute(
        self,
        timeline: dict[str, Any],
        track: str,
        keyframe: dict[str, Any],
        kind: str,
        date: datetime.date,
    ) -> float:
        """Minute of a moment of a sun curve, or on the nearest day that has it."""
        key = (timeline["id"], track, keyframe["id"], kind, date)
        if key not in self._moments:
            options = self.curve_options(timeline, track, keyframe)
            assert options is not None
            assert self._curves is not None
            curve = self._curves(options)
            found = (
                moment.minute
                for days in range(10)
                for sign in (-1, 1)
                for moment in curve_moments(
                    curve,
                    track,
                    date + timedelta(days=sign * days),
                )
                if moment.kind == kind
            )
            if len(self._moments) > 5000:
                self._moments.clear()
            self._moments[key] = next(found, 12 * 60)
        return self._moments[key]

    def minute_on(
        self,
        timeline: dict[str, Any],
        keyframe: dict[str, Any],
        date: datetime.date,
    ) -> float:
        """Minute of the day of a keyframe, regardless of its neighbours."""
        anchor = keyframe["anchor"]
        if anchor["type"] == "clock":
            return float(anchor["minute"])
        if anchor["type"] == "sun":
            minute = self.sun.minute(anchor["event"], anchor["elevation"], date)
            return self._shift(anchor, minute, date.year)
        track, other = anchor["track"], find_keyframe(timeline, anchor)
        assert other is not None
        if anchor["moment"] is None:
            minute = self.minute_on(timeline, other, date)
        else:
            minute = self._moment_minute(
                timeline,
                track,
                other,
                anchor["moment"],
                date,
            )
        # A point stays on the day of the point that it depends on.
        return max(0.0, min(float(LAST_MINUTE), minute + anchor["offset"]))

    def span(
        self,
        timeline: dict[str, Any],
        keyframe: dict[str, Any],
        year: int,
    ) -> tuple[float, float]:
        """Earliest and latest minute of a keyframe in a year."""
        anchor = keyframe["anchor"]
        if anchor["type"] == "clock":
            return float(anchor["minute"]), float(anchor["minute"])
        if anchor["type"] == "sun":
            low, high = self.sun.year_range(anchor["event"], anchor["elevation"], year)
            return self._shift(anchor, low, year), self._shift(anchor, high, year)
        minutes = [
            self.minute_on(timeline, keyframe, datetime.date(year, month, 21))
            for month in range(1, 13)
        ]
        return min(minutes), max(minutes)

    def ordered(
        self,
        timeline: dict[str, Any],
        track: str,
        year: int,
    ) -> list[dict[str, Any]]:
        """Keyframes and scenes of a track in the order they have the whole year."""
        return sorted(
            [*timeline[track], *timeline[SCENES]],
            key=lambda keyframe: sum(self.span(timeline, keyframe, year)),
        )

    def minutes(
        self,
        timeline: dict[str, Any],
        track: str,
        date: datetime.date,
    ) -> list[tuple[dict[str, Any], float]]:
        """Keyframes of a track with their time on a day, always in the same order.

        A sun keyframe that would cross its neighbour on this day stays a minute
        away from it.
        """
        keyframes = self.ordered(timeline, track, date.year)
        minutes = [self.minute_on(timeline, keyframe, date) for keyframe in keyframes]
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

    @staticmethod
    def curve_options(
        timeline: dict[str, Any],
        track: str,
        keyframe: dict[str, Any],
    ) -> Options | None:
        """Get all options of the sun curve of a keyframe, if it follows it."""
        look = keyframe["look"]
        if look["type"] != "sun":
            return None
        options = {**timeline["sun"], **look["settings"]}
        if track == COLOR:
            # The night can start when the brightness has finished dimming.
            curves = [k for k in timeline[BRIGHTNESS] if k["look"]["type"] == "sun"]
            curves.sort(key=lambda k: k["id"] != keyframe["id"])
            for curve in curves[:1]:
                settings = curve["look"]["settings"]
                if CONF_BRIGHTNESS_MODE_TIME_DARK in settings:
                    options[CONF_BRIGHTNESS_MODE_TIME_DARK] = settings[
                        CONF_BRIGHTNESS_MODE_TIME_DARK
                    ]
        return options

    def day(self, track: str, date: datetime.date) -> list[Occurrence]:
        """All keyframes of a track on a day."""
        if (track, date) not in self._days:
            if len(self._days) > 80:
                self._days.clear()
            timeline = self.timeline_on(date)
            self._days[track, date] = [
                Occurrence(
                    track,
                    keyframe,
                    timeline["name"],
                    self.moment(date, minute),
                    self.curve_options(timeline, track, keyframe),
                )
                for keyframe, minute in self.minutes(timeline, track, date)
            ]
        return self._days[track, date]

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

    def _around(self, track: str, now: datetime.datetime) -> list[Occurrence]:
        date = now.astimezone(self.sun.tz).date()
        return [
            occurrence
            for days in (-1, 0, 1)
            for occurrence in self.day(track, date + timedelta(days=days))
        ]

    def _track_position(
        self,
        track: str,
        now: datetime.datetime,
        calculated: dict[Any, tuple[str | None, LightValue]],
    ) -> TrackPosition:
        occurrences = self._around(track, now)
        index = max(i for i, item in enumerate(occurrences) if item.at <= now)
        previous, following = occurrences[index], occurrences[index + 1]
        start = self._start(previous, following)
        if now < start:
            progress = -1.0
        else:
            length = (following.at - start).total_seconds()
            fraction = (now - start).total_seconds() / length if length else 1.0
            progress = ease(fraction, following.keyframe["transition"]["easing"])
        own = [item for item in occurrences[: index + 1] if item.scene is None]
        return TrackPosition(
            previous,
            following,
            start,
            progress,
            now,
            own[-1] if own else None,
            self._scene_values,
            self._curves,
            calculated,
        )

    def position(self, now: datetime.datetime) -> Position:
        """Return where the timeline is at a moment."""
        calculated: dict[Any, tuple[str | None, LightValue]] = {}
        return Position(
            *(self._track_position(track, now, calculated) for track in TRACKS),
        )

    def started_between(
        self,
        begin: datetime.datetime,
        end: datetime.datetime,
    ) -> list[Occurrence]:
        """Keyframes whose change starts after `begin` and not after `end`."""
        return [
            following
            for track in TRACKS
            for previous, following in pairwise(self._around(track, end))
            if begin < self._start(previous, following) <= end
        ]

    def next_boundary(self, now: datetime.datetime) -> datetime.datetime | None:
        """Return when something starts or finishes changing.

        A keyframe that goes on with the same sun curve changes nothing. Returns
        None if nothing changes until the end of tomorrow's timeline.
        """
        boundaries = []
        for track in TRACKS:
            for previous, following in pairwise(self._around(track, now)):
                if following.at <= now or (
                    following.continues(previous) and not following.keyframe["auto_on"]
                ):
                    continue
                start = self._start(previous, following)
                boundaries.append(start if now < start else following.at)
                break
        return min(boundaries, default=None)
