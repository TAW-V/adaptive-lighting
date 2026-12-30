"""Timelines: the brightness and color of a profile through the day.

A timeline has two independent lists of points, one for the brightness and one for
the color, and a list of scenes. A point has a time, which is based on the clock, on
the sun or on other points, and a value. A line always runs from one point to the next,
so every moment where the lights start or stop changing is a point.

A point without a value goes on with that of the point before it. That is how a line
stays level until a change begins. When a point comes after the next one on some day,
because one of them follows the sun, it is left out on that day.

The shape of a line can be the one that Adaptive Lighting itself has between the two
moments. With the points that `timeline_import.py` makes, the result is then the same
as without a timeline.

A scene or script has the lights from its start until its end. The points go on below
it, so the lights continue with them when it ends.

This module only calculates. It has no knowledge of entities or service calls;
`switch.py` uses the result in place of the sun-based settings.
"""

from __future__ import annotations

import datetime
import functools
import math
from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING, Any, NamedTuple

import astral.sun
from homeassistant.util.color import color_temperature_to_rgb

from .color_and_brightness import lerp_color_hsv

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from astral import Observer

    from .color_and_brightness import SunLightSettings

BRIGHTNESS = "brightness"
COLOR = "color"
TRACKS = (BRIGHTNESS, COLOR)
SCENES = "scenes"

SELECT_AUTOMATIC = "Automatic"
SELECT_SUN = "Sun curve"

SUN_EVENTS = (
    "dawn",
    "sunrise",
    "noon",
    "sunset",
    "dusk",
    "midnight",
    "rising",
    "setting",
)
# "adaptive" is the line that Adaptive Lighting itself draws between two moments.
ADAPTIVE = "adaptive"
SHAPES = (
    ADAPTIVE,
    "linear",
    "smooth",
    "ease_in",
    "ease_out",
    "ease_in_out",
    "fast_start",
)

DAY_MINUTES = 24 * 60
LAST_MINUTE = DAY_MINUTES - 1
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
    "midnight": 0,
}
# The smooth shape is twice as long as the ramp of the tanh modes, of which it looks
# the same: these are at 5 % and 95 % at the ends of their ramp.
_STEEPNESS = 4 * math.atanh(0.9)
# Adaptive Lighting's own line is followed exactly between points that are this close
# to it: less than a light can show.
_CLOSE = {BRIGHTNESS: 0.3, COLOR: 20.0}

type RGB = tuple[int, int, int]
type Value = float | tuple[float, float, float]  # Percent or kelvin, or RGB.


@dataclass(frozen=True, slots=True)
class LightValue:
    """What one light should show; `kelvin` is None for a color."""

    brightness: float
    kelvin: int | None
    rgb: RGB


def kelvin_to_rgb(kelvin: float) -> RGB:
    """Convert a color temperature to a rounded RGB color."""
    r, g, b = color_temperature_to_rgb(kelvin)
    return round(r), round(g), round(b)


@functools.lru_cache(maxsize=256)
def closest_kelvin(rgb: RGB) -> int:
    """Return the color temperature that looks most like a color."""
    highest = max(*rgb, 1)
    color = [channel * 255 / highest for channel in rgb]
    return min(
        range(1000, 10001, 100),
        key=lambda kelvin: sum(
            (a - b) ** 2 for a, b in zip(color, kelvin_to_rgb(kelvin), strict=True)
        ),
    )


def stored_value(track: str, value: Any) -> Value:
    """Get the number or RGB color of a stored value of a track."""
    if track == BRIGHTNESS:
        return float(value)
    if (kelvin := value.get("kelvin")) is not None:
        return float(kelvin)
    return tuple(value["rgb"])


def ease(fraction: float, shape: str) -> float:
    """Shape a 0-1 progress."""
    x = max(0.0, min(1.0, fraction))
    if shape == "ease_in":
        return x * x
    if shape == "ease_out":
        return 1 - (1 - x) ** 2
    if shape == "ease_in_out":
        return x * x * (3 - 2 * x)
    if shape in ("smooth", "fast_start"):
        # The second half of the smooth shape has the fast start.
        y = x if shape == "smooth" else (1 + x) / 2
        end = math.tanh(_STEEPNESS / 2)
        y = (math.tanh(_STEEPNESS * (y - 0.5)) / end + 1) / 2
        return y if shape == "smooth" else 2 * y - 1
    return x


def mix(start: Value, end: Value, x: float) -> Value:
    """Interpolate between two values."""
    if x <= 0 or start == end:
        return start
    if x >= 1:
        return end
    if isinstance(start, float) and isinstance(end, float):
        return start + (end - start) * x
    colors = [
        color_temperature_to_rgb(value) if isinstance(value, float) else value
        for value in (start, end)
    ]
    return lerp_color_hsv(colors[0], colors[1], x)


def find_point(
    timeline: dict[str, Any],
    track: str,
    point_id: str,
) -> dict[str, Any] | None:
    """Find a point or scene of a timeline."""
    return next((p for p in timeline[track] if p["id"] == point_id), None)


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
        if event == "midnight":
            # The one at the start of the day, which can be before 0:00.
            start = datetime.datetime.combine(date, datetime.time(), self.tz)
            minute = (time - start).total_seconds() / 60
            return (minute + DAY_MINUTES / 2) % DAY_MINUTES - DAY_MINUTES / 2
        return time.hour * 60 + time.minute + time.second / 60 + time.microsecond / 60e6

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


def adaptive_curve(settings: SunLightSettings) -> Callable[[str, float], Value]:
    """Get what Adaptive Lighting does without a timeline, by track and timestamp."""

    @functools.lru_cache(maxsize=4096)
    def value(track: str, now: float) -> Value:
        moment = datetime.datetime.fromtimestamp(now, datetime.UTC)
        if track == BRIGHTNESS:
            brightness = settings.brightness_pct(moment, is_sleep=False)
            assert brightness is not None
            return float(brightness)
        found = settings.brightness_and_color(moment, is_sleep=False)
        if found["force_rgb_color"]:
            return tuple(found["rgb_color"])
        return float(found["color_temp_kelvin"])

    return value


class Timing(NamedTuple):
    """When a point is, and what decided that."""

    at: float  # Timestamp.
    natural: float  # Without the limits.
    held: str | None  # The limit in force: "earliest" or "latest".


@dataclass(slots=True)
class Stop:
    """A point on a certain day; the line toward it comes from the one before it."""

    at: float
    value: Value | None  # None until it is known what it goes on from.
    point: dict[str, Any]
    date: datetime.date
    # The next point, if that comes first on this day: then this one is left out.
    overtaken_by: dict[str, Any] | None = None


class ActiveScene(NamedTuple):
    """A scene that has the lights."""

    entity_id: str
    transition: float  # Seconds.
    item: dict[str, Any]


@dataclass(frozen=True)
class Position:
    """Where a timeline is at a certain moment."""

    engine: TimelineEngine
    moment: datetime.datetime
    timeline_name: str
    active: ActiveScene | None

    @property
    def scene(self) -> str | None:
        """The scene or script that has the lights now."""
        return self.active.entity_id if self.active else None

    @property
    def scene_transition(self) -> float:
        """The transition of that scene in seconds."""
        return self.active.transition if self.active else 0.0

    @property
    def differs_per_light(self) -> bool:
        """Whether lights can get different values."""
        return self.scene is not None or self.engine.has_light_values(self.moment)

    def value(self, light: str | None = None) -> LightValue:
        """What the light shows, apart from a scene."""
        now = self.moment.timestamp()
        brightness = self.engine.track_value(BRIGHTNESS, now, light)
        color = self.engine.track_value(COLOR, now, light)
        assert isinstance(brightness, float)
        if isinstance(color, float):
            kelvin = round(color)
            return LightValue(brightness, kelvin, kelvin_to_rgb(kelvin))
        r, g, b = color
        return LightValue(brightness, None, (round(r), round(g), round(b)))


class TimelineEngine:
    """Evaluates the timelines of one profile."""

    def __init__(
        self,
        profile: dict[str, Any],
        sun: SunTimes,
        adaptive: Callable[[str, float], Value],
    ) -> None:
        """Initialize with a validated profile.

        `adaptive` returns what Adaptive Lighting does at a timestamp without a
        timeline, for a track.
        """
        self.sun = sun
        self._adaptive = adaptive
        self.timelines: list[dict[str, Any]] = profile["timelines"]
        self.selection: str = profile["selection"]
        self._forced: dict[datetime.date, str] = {}
        self._stops: dict[tuple[str, datetime.date, str | None], list[Stop]] = {}
        self._scenes: dict[datetime.date, list[tuple[float, float, ActiveScene]]] = {}

    @property
    def enabled(self) -> bool:
        """Whether a timeline (and not the sun curve) is selected."""
        return bool(self.timelines) and self.selection != SELECT_SUN

    def show_on(self, date: datetime.date, timeline_id: str) -> None:
        """Use a timeline on a day, whatever its weekdays (for the editor)."""
        self._forced[date] = timeline_id
        self._stops.clear()
        self._scenes.clear()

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

    # --- Times

    def moment(self, date: datetime.date, minute: float) -> datetime.datetime:
        """Convert a local minute of a day, or of a day next to it, to UTC."""
        local = datetime.datetime.combine(date, datetime.time()) + timedelta(
            minutes=minute,
        )
        return local.replace(tzinfo=self.sun.tz).astimezone(datetime.UTC)

    def _stamp(self, date: datetime.date, minute: float) -> float:
        return self.moment(date, minute).timestamp()

    def minute(self, date: datetime.date, at: float) -> float:
        """Convert a timestamp to a local minute, relative to a day."""
        local = datetime.datetime.fromtimestamp(at, self.sun.tz).replace(tzinfo=None)
        midnight = datetime.datetime.combine(date, datetime.time())
        return (local - midnight).total_seconds() / 60

    def timing(
        self,
        timeline: dict[str, Any],
        track: str,
        anchor: dict[str, Any],
        date: datetime.date,
    ) -> Timing:
        """When something with this anchor is on a day, apart from its neighbours."""
        kind = anchor["type"]
        if kind == "clock":
            at = self._stamp(date, anchor["minute"])
            return Timing(at, at, None)
        if kind == "sun":
            event, elevation = anchor["event"], anchor["elevation"]
            minute = self.sun.minute(event, elevation, date)
            if anchor["follow"] != 100:
                low, high = self.sun.year_range(event, elevation, date.year)
                middle = (low + high) / 2
                minute = middle + (minute - middle) * anchor["follow"] / 100
            at = self._stamp(date, minute)
        elif kind == "point":
            other = find_point(timeline, anchor["track"], anchor["id"])
            assert other is not None
            at = self.timing(timeline, anchor["track"], other["anchor"], date).at
        else:
            start, end = self.between(timeline, track, anchor, date)
            at = start + (end - start) * anchor["percent"] / 100
        natural = at + anchor["offset"] * 60
        at, held = natural, None
        if anchor["earliest"] is not None:
            limit = self._stamp(date, anchor["earliest"])
            if at < limit:
                at, held = limit, "earliest"
        if anchor["latest"] is not None:
            limit = self._stamp(date, anchor["latest"])
            if at > limit:
                at, held = limit, "latest"
        return Timing(at, natural, held)

    def between(
        self,
        timeline: dict[str, Any],
        track: str,
        anchor: dict[str, Any],
        date: datetime.date,
    ) -> tuple[float, float]:
        """When the two points are; the second one can be on the next day."""
        points = timeline[track]
        places = {point["id"]: index for index, point in enumerate(points)}
        first, last = (places[point_id] for point_id in anchor["points"])
        own = next(i for i, point in enumerate(points) if point["anchor"] is anchor)
        start_date = end_date = date
        if first > last:
            # Through the night: the one that this day has begun, or will begin.
            if own < first:
                start_date -= timedelta(days=1)
            else:
                end_date += timedelta(days=1)
        start = self.timing(timeline, track, points[first]["anchor"], start_date).at
        end = self.timing(timeline, track, points[last]["anchor"], end_date).at
        return start, end

    # --- Points

    def _in_order(self, track: str, date: datetime.date) -> list[Stop]:
        """The points of some days around a day, also those that are left out."""
        found: list[Stop] = []
        kept: list[Stop] = []
        for days in range(-3, 4):
            day = date + timedelta(days=days)
            timeline = self.timeline_on(day)
            for point in timeline[track]:
                at = self.timing(timeline, track, point["anchor"], day).at
                while kept and kept[-1].at > at + 0.5:
                    kept.pop().overtaken_by = point
                stop = Stop(at, None, point, day)
                found.append(stop)
                kept.append(stop)
        return found

    def _with_values(
        self,
        track: str,
        date: datetime.date,
        light: str | None,
    ) -> list[Stop]:
        """The points of some days around a day with their values, cached."""
        if light is not None and not self._has_own_values(track, date, light):
            light = None
        key = (track, date, light)
        if key in self._stops:
            return self._stops[key]
        stops: list[Stop] = []
        before: Stop | None = None
        for stop in self._in_order(track, date):
            own = stop.point["lights"].get(light, stop.point["value"])
            if own is not None:
                stop.value = stored_value(track, own)
            elif before is not None:
                stop.value = self._go_on(track, before, stop)
            else:
                continue  # Before the first value; too long ago to matter.
            stops.append(stop)
            if own is not None or stop.overtaken_by is None:
                before = stop
        if len(self._stops) > 60:
            self._stops.clear()
        self._stops[key] = stops
        return stops

    def stops(
        self,
        track: str,
        date: datetime.date,
        light: str | None = None,
    ) -> list[Stop]:
        """The points that lines run between around a day."""
        found = self._with_values(track, date, light)
        return [stop for stop in found if stop.overtaken_by is None]

    def _go_on(self, track: str, before: Stop, stop: Stop) -> Value:
        """The value of a point without its own: that of the point before it.

        That is also so on a day on which the point before it is left out.
        """
        assert before.value is not None
        if stop.point["line"]["shape"] != ADAPTIVE:
            return before.value
        value = self._adaptive(track, stop.at)
        if before.overtaken_by is not None:
            near = self._close(track, before.value, value, times=10)
            return value if near else before.value
        start = self._adaptive(track, before.at)
        if self._close(track, before.value, start):
            return value
        if all(isinstance(v, float) for v in (before.value, start, value)):
            return self._limited(track, before.value + value - start)  # type: ignore[operator]
        return before.value

    @staticmethod
    def _limited(track: str, value: float) -> float:
        low, high = (1.0, 100.0) if track == BRIGHTNESS else (1000.0, 10000.0)
        return max(low, min(high, value))

    @staticmethod
    def _close(track: str, a: Value, b: Value, times: float = 1) -> bool:
        if isinstance(a, float) and isinstance(b, float):
            return abs(a - b) <= times * _CLOSE[track]
        return a == b

    def _has_own_values(self, track: str, date: datetime.date, light: str) -> bool:
        return any(
            light in point["lights"]
            for days in range(-3, 4)
            for point in self.timeline_on(date + timedelta(days=days))[track]
        )

    def _date(self, now: float) -> datetime.date:
        return datetime.datetime.fromtimestamp(now, self.sun.tz).date()

    def track_value(self, track: str, now: float, light: str | None = None) -> Value:
        """What a track shows at a moment."""
        stops = self.stops(track, self._date(now), light)
        index = next(i for i, stop in enumerate(stops) if stop.at > now)
        before, after = stops[index - 1], stops[index]
        start, end = before.value, after.value
        assert start is not None
        assert end is not None
        x = (now - before.at) / (after.at - before.at)
        shape = after.point["line"]["shape"]
        if shape == ADAPTIVE:
            own_start = self._adaptive(track, before.at)
            own_end = self._adaptive(track, after.at)
            value = self._adaptive(track, now)
            same = self._close(track, start, own_start), self._close(
                track,
                end,
                own_end,
            )
            if all(same):
                return value
            if all(
                isinstance(v, float) for v in (start, end, own_start, own_end, value)
            ):
                # The same line, moved to where the points are.
                first = 0.0 if same[0] else start - own_start  # type: ignore[operator]
                last = 0.0 if same[1] else end - own_end  # type: ignore[operator]
                moved = value + first + (last - first) * x  # type: ignore[operator]
                return self._limited(track, moved)
            shape = "smooth"
        value = mix(start, end, ease(x, shape))
        if track == COLOR and isinstance(value, float) and start != end:
            value = 5.0 * round(value / 5)
        return value

    def has_light_values(self, moment: datetime.datetime) -> bool:
        """Whether a light has a value of its own around this moment."""
        date = self._date(moment.timestamp())
        return any(
            point["lights"]
            for days in (-1, 0, 1)
            for track in TRACKS
            for point in self.timeline_on(date + timedelta(days=days))[track]
        )

    def day(
        self,
        track: str,
        date: datetime.date,
        light: str | None = None,
    ) -> list[Stop]:
        """All points of a day in their order, also those that are left out."""
        found = self._with_values(track, date, light)
        return [stop for stop in found if stop.date == date]

    # --- Scenes

    def scenes_on(
        self,
        date: datetime.date,
    ) -> list[tuple[float, float, ActiveScene]]:
        """Start and end of the scenes that start on a day."""
        if date not in self._scenes:
            timeline = self.timeline_on(date)
            found = []
            for item in timeline[SCENES]:
                start = self.timing(timeline, SCENES, item["anchor"], date).at
                end = self._end(timeline, item, date, start)
                scene = ActiveScene(item["entity_id"], item["transition"] * 60, item)
                found.append((start, end, scene))
            if len(self._scenes) > 60:
                self._scenes.clear()
            self._scenes[date] = sorted(found, key=lambda scene: scene[0])
        return self._scenes[date]

    def _end(
        self,
        timeline: dict[str, Any],
        item: dict[str, Any],
        date: datetime.date,
        start: float,
    ) -> float:
        if (anchor := item["end"]) is not None:
            end = self.timing(timeline, SCENES, anchor, date).at
            if end > start:
                return end
            tomorrow = date + timedelta(days=1)
            following = self.timeline_on(tomorrow)
            if anchor["type"] == "point" and not find_point(
                following,
                anchor["track"],
                anchor["id"],
            ):
                return end + DAY_MINUTES * 60
            return self.timing(following, SCENES, anchor, tomorrow).at
        return min(
            (
                stop.at
                for track in TRACKS
                for stop in self.stops(track, date)
                if stop.at > start
            ),
            default=start + DAY_MINUTES * 60,
        )

    def scene_at(self, now: float) -> ActiveScene | None:
        """The scene that has the lights: the last one that started."""
        date = self._date(now)
        return next(
            (
                scene
                for days in (0, -1, -2)
                for start, end, scene in reversed(
                    self.scenes_on(date + timedelta(days=days)),
                )
                if start <= now < end
            ),
            None,
        )

    # --- Now

    def position(self, now: datetime.datetime) -> Position:
        """Return where the timeline is at a moment."""
        stamp = now.timestamp()
        name = self.timeline_on(self._date(stamp))["name"]
        return Position(self, now, name, self.scene_at(stamp))

    def _all_stops(self, now: float) -> Iterator[Stop]:
        for track in TRACKS:
            yield from self.stops(track, self._date(now))

    def started_between(
        self,
        begin: datetime.datetime,
        end: datetime.datetime,
    ) -> list[dict[str, Any]]:
        """Points and scenes that are after `begin` and not after `end`."""
        first, last = begin.timestamp(), end.timestamp()
        date = self._date(last)
        return [
            stop.point for stop in self._all_stops(last) if first < stop.at <= last
        ] + [
            scene.item
            for days in (-1, 0)
            for start, _, scene in self.scenes_on(date + timedelta(days=days))
            if first < start <= last
        ]

    def next_boundary(self, now: datetime.datetime) -> datetime.datetime | None:
        """Return when something starts or finishes changing."""
        stamp = now.timestamp()
        date = self._date(stamp)
        times = [stop.at for stop in self._all_stops(stamp)] + [
            at
            for days in (-1, 0, 1)
            for start, end, _ in self.scenes_on(date + timedelta(days=days))
            for at in (start, end)
        ]
        following = min((at for at in times if at > stamp + 0.001), default=None)
        if following is None:
            return None
        return datetime.datetime.fromtimestamp(following, datetime.UTC)

    def shortest_change(self, now: datetime.datetime) -> float | None:
        """Length in seconds of the shortest line that the lights are on now."""
        # Also when called for the start itself.
        stamp = now.timestamp() + 0.01
        lengths = []
        for track in TRACKS:
            stops = self.stops(track, self._date(stamp))
            index = next(i for i, stop in enumerate(stops) if stop.at > stamp)
            before, after = stops[index - 1], stops[index]
            if before.value != after.value or after.point["line"]["shape"] == ADAPTIVE:
                lengths.append(after.at - before.at)
        return min(lengths, default=None)
