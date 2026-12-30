"""Keyframe timelines: the brightness and color of a profile through the day.

A timeline is an ordered list of keyframes. Each keyframe is anchored to the
clock or to the sun and says how the lights look from then on: a brightness and
color (optionally different per light), or a Home Assistant scene/script. The
keyframe also says how the lights get there: gradually from the previous
keyframe ("blend"), or in the last minutes before it ("fade").

This module only calculates. It has no knowledge of entities or service calls;
`switch.py` uses the result in place of the sun-based settings.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass
from datetime import timedelta
from itertools import pairwise
from typing import TYPE_CHECKING, Any

import astral.sun
from homeassistant.util.color import color_temperature_to_rgb

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from astral import Observer

SELECT_AUTOMATIC = "Automatic"
SELECT_SUN = "Sun curve"

SUN_EVENTS = ("dawn", "sunrise", "noon", "sunset", "dusk", "rising", "setting")
EASINGS = ("linear", "ease_in", "ease_out", "ease_in_out")

DAY_MINUTES = 24 * 60
LAST_MINUTE = DAY_MINUTES - 1
# A scene can't be blended out of gradually from the moment it starts: it would
# never be shown. A blend out of a scene therefore takes at most this long.
MAX_BLEND_FROM_SCENE = 30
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


type SceneValues = Callable[[str, str | None], LightValue | None]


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

    def value(self, light: str | None) -> LightValue:
        """What the light (None: any light without its own setting) shows."""
        look = self.keyframe["look"]
        return light_value(look["lights"].get(light) or look)


@dataclass(frozen=True, slots=True)
class Position:
    """Where a timeline is at a certain moment."""

    previous: Occurrence
    next: Occurrence
    start: datetime.datetime  # When the change toward `next` starts.
    progress: float  # Eased progress of that change, 0-1.
    scene_values: SceneValues | None = None

    @property
    def current(self) -> Occurrence:
        """The keyframe that determines the look: the next one once it starts."""
        return self.next if self.changing and self.next.scene else self.previous

    @property
    def changing(self) -> bool:
        """Whether the change toward the next keyframe has started."""
        return self.progress >= 0

    @property
    def scene(self) -> str | None:
        """The scene or script that owns the lights now."""
        if self.changing:
            return self.next.scene
        return self.previous.scene

    @property
    def differs_per_light(self) -> bool:
        """Whether lights can get different values."""
        return any(
            occurrence.scene is not None or occurrence.keyframe["look"]["lights"]
            for occurrence in (self.previous, self.next)
        )

    def value(self, light: str | None = None) -> LightValue:
        """What the light shows; not to be used while a scene owns the lights."""
        if self.previous.scene is None:
            start = self.previous.value(light)
        else:
            start = (
                self.scene_values(self.previous.scene, light)
                if self.scene_values is not None
                else None
            )
        if not self.changing:
            assert start is not None
            return start
        end = self.next.value(light)
        return end if start is None else mix(start, end, self.progress)


class TimelineEngine:
    """Evaluates the timelines of one profile."""

    def __init__(
        self,
        profile: dict[str, Any],
        sun: SunTimes,
        scene_values: SceneValues | None = None,
    ) -> None:
        """Initialize with a validated profile."""
        self.sun = sun
        self.timelines: list[dict[str, Any]] = profile["timelines"]
        self.selection: str = profile["selection"]
        self._scene_values = scene_values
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
        transition = following.keyframe["transition"]
        if transition["type"] == "blend" and following.scene is None:
            if previous.scene is None:
                return previous.at
            minutes = MAX_BLEND_FROM_SCENE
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
        return Position(previous, following, start, progress, self._scene_values)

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

    def next_boundary(self, now: datetime.datetime) -> datetime.datetime:
        """Return when something starts or finishes changing."""
        position = self.position(now)
        return position.start if now < position.start else position.next.at


def _simplify(
    points: list[tuple[float, float, float]],
    tolerance: float,
) -> list[int]:
    """Return the indices of the points needed to follow a curve (Douglas-Peucker).

    A point is (minute, brightness, color); the deviation is measured at the
    same minute.
    """
    keep = {0, len(points) - 1}
    stack = [(0, len(points) - 1)]
    while stack:
        first, last = stack.pop()
        t0, *v0 = points[first]
        t1, *v1 = points[last]
        worst, index = tolerance, None
        for i in range(first + 1, last):
            x = (points[i][0] - t0) / (t1 - t0)
            deviation = max(
                abs(value - (a + (b - a) * x))
                for value, a, b in zip(points[i][1:], v0, v1, strict=True)
            )
            if deviation > worst:
                worst, index = deviation, i
        if index is not None:
            keep.add(index)
            stack += [(first, index), (index, last)]
    return sorted(keep)


def _same(a: tuple[int, float, int, bool], b: tuple[int, float, int, bool]) -> bool:
    """Whether two samples of a curve look the same."""
    return abs(a[1] - b[1]) < 1 and abs(1e6 / a[2] - 1e6 / b[2]) < 2


def keyframes_from_curve(
    samples: Iterable[tuple[int, float, int, bool]],
    make_anchor: Callable[[int], dict[str, Any]],
    scene: str | None,
    scene_minutes: float,
) -> list[dict[str, Any]]:
    """Describe a day of sun-based settings with a few keyframes.

    `samples` are (minute, brightness, kelvin, scene owns the lights), one per
    few minutes. Used to start a timeline from what a profile does now.
    """
    samples = list(samples)
    keyframes: list[dict[str, Any]] = []

    def add(minute: int, look: dict[str, Any], transition: dict[str, Any]) -> None:
        keyframes.append(
            {
                "id": f"kf{len(keyframes) + 1}",
                "name": "",
                "anchor": make_anchor(minute),
                "transition": transition,
                "auto_on": False,
                "look": look,
            },
        )

    def flush(run: list[tuple[int, float, int, bool]], *, after_scene: bool) -> None:
        # 2 % brightness counts as much as 4 mired.
        points = [(minute, b, 1e6 / kelvin / 2) for minute, b, kelvin, _ in run]
        tolerance = 3.0
        indices = _simplify(points, tolerance)
        while len(indices) > 14:
            tolerance *= 1.5
            indices = _simplify(points, tolerance)
        if len(indices) == 2 and _same(run[indices[0]], run[indices[1]]):
            indices = indices[:1]
        for i in indices:
            minute, brightness, kelvin, _ = run[i]
            add(
                minute,
                {
                    "type": "light",
                    "brightness": max(1.0, round(brightness, 1)),
                    "color": {"kelvin": kelvin},
                    "lights": {},
                },
                {
                    # The sun-based settings take over from a scene at once.
                    "type": "fade" if after_scene and i == 0 else "blend",
                    "minutes": 0,
                    "easing": "linear",
                },
            )

    run: list[tuple[int, float, int, bool]] = []
    in_scene = after_scene = False
    for sample in samples:
        owned = sample[3] and scene is not None
        if owned:
            if run:
                flush(run, after_scene=after_scene)
                run = []
            if not in_scene and sample[0] > 0:
                add(
                    min(LAST_MINUTE, round(sample[0] + scene_minutes)),
                    {"type": "scene", "entity_id": scene},
                    {"type": "fade", "minutes": scene_minutes, "easing": "linear"},
                )
        else:
            if not run:
                after_scene = in_scene
            run.append(sample)
        in_scene = owned
    if run:
        flush(run, after_scene=after_scene)
    looks = [keyframe["look"] for keyframe in keyframes]
    if (
        len(looks) > 4
        and run
        and not samples[0][3]
        and all(look["type"] == "light" for look in (*looks[:2], *looks[-2:]))
        and looks[0] == looks[1] == looks[-1] == looks[-2]
    ):
        # The night continues past midnight, no need for keyframes there.
        keyframes = keyframes[1:-1]
    if (
        len(keyframes) > 1
        and run
        and not samples[0][3]
        and _same(samples[0], samples[-1])
        and samples[-1][0] == LAST_MINUTE
        and keyframes[-1]["look"] == looks[-1]
    ):
        # The first keyframe of the next day is the same.
        keyframes = keyframes[:-1]
    if not keyframes and scene is not None:
        add(
            0,
            {"type": "scene", "entity_id": scene},
            {"type": "fade", "minutes": 0, "easing": "linear"},
        )
    return keyframes
