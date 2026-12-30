"""Timelines: the brightness and color of a profile through the day.

A timeline has two independent lists of points, one for the brightness and one for
the color, and a list of scenes. A point has a value and a time, which is based on the
clock, on the sun or on another point. Its line says how the lights get there: all the
way from the point before it, or in the last minutes before its own time.

A line can also start from the value of an earlier point. The points in between are
then steps on the way: the lights stay at a step until the line has passed its value.
That is how an evening level goes together with the dimming for the night.

A scene or script has the lights from its start until its end. The points go on below
it, so the lights continue with them when it ends.

This module only calculates. It has no knowledge of entities or service calls;
`switch.py` uses the result in place of the sun-based settings.
"""

from __future__ import annotations

import datetime
import functools
import math
from dataclasses import dataclass, field
from datetime import timedelta
from typing import TYPE_CHECKING, Any, NamedTuple

import astral.sun
from homeassistant.util.color import color_temperature_to_rgb

from .color_and_brightness import lerp_color_hsv, scaled_tanh

if TYPE_CHECKING:
    from collections.abc import Iterator

    from astral import Observer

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
SHAPES = ("linear", "smooth", "ease_in", "ease_out", "ease_in_out")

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
# The smooth shape has 5 % to go at both ends of its line, and goes on after it.
_STEEPNESS = 2 * math.atanh(0.9)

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
    if shape == "smooth":
        # Stretched to start at 0 and end at 1.
        y = scaled_tanh(x, x1=0, x2=1, y1=0.05, y2=0.95, y_min=0, y_max=1)
        return max(0.0, min(1.0, (y - 0.05) / 0.9))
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


class Timing(NamedTuple):
    """When a point is, and what decided that."""

    at: float  # Timestamp.
    natural: float  # Without the limits.
    held: str | None  # The limit in force: "earliest" or "latest".


@dataclass(slots=True)
class _Line:
    """A point on a certain day, with the line toward it."""

    at: float
    start: float
    begin: float  # From here on the line counts; before `start` if it is smooth.
    value: Value
    shape: str
    minutes: float | None
    point: dict[str, Any]
    date: datetime.date
    steps: list[_Line] = field(default_factory=list)
    falling: bool = True  # Where a line with steps goes to.

    def _smooth(self, x: float) -> float:
        return 0.5 * (math.tanh(_STEEPNESS * (x - 0.5)) + 1)

    def progress(self, now: float) -> float:
        """How far the lights are toward this point, 0-1."""
        if now < self.begin:
            return 0.0
        length = self.at - self.start
        if length <= 0:
            return 1.0 if now >= self.at else 0.0
        x = (now - self.start) / length
        if self.shape == "smooth" and self.minutes is not None:
            # It doesn't jump where it begins, also when there is little time for it.
            before = self._smooth((self.begin - self.start) / length)
            return (self._smooth(x) - before) / (1 - before)
        return ease(x, self.shape)

    def moving(self, now: float) -> bool:
        """Whether the lights are on the line, not counting what is left after it."""
        return self.start < now < self.at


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

    def __init__(self, profile: dict[str, Any], sun: SunTimes) -> None:
        """Initialize with a validated profile."""
        self.sun = sun
        self.timelines: list[dict[str, Any]] = profile["timelines"]
        self.selection: str = profile["selection"]
        self._forced: dict[datetime.date, str] = {}
        self._lines: dict[tuple[str, datetime.date, str | None], list[_Line]] = {}
        self._scenes: dict[datetime.date, list[tuple[float, float, ActiveScene]]] = {}

    @property
    def enabled(self) -> bool:
        """Whether a timeline (and not the sun curve) is selected."""
        return bool(self.timelines) and self.selection != SELECT_SUN

    def show_on(self, date: datetime.date, timeline_id: str) -> None:
        """Use a timeline on a day, whatever its weekdays (for the editor)."""
        self._forced[date] = timeline_id
        self._lines.clear()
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
            at = self._halfway(timeline, track, anchor, date)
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

    def _halfway(
        self,
        timeline: dict[str, Any],
        track: str,
        anchor: dict[str, Any],
        date: datetime.date,
    ) -> float:
        """Halfway from one point to another, which can be on the next day."""
        ids = [point["id"] for point in timeline[track]]
        first, last = (find_point(timeline, track, i) for i in anchor["points"])
        assert first is not None
        assert last is not None
        before = date
        if ids.index(first["id"]) >= ids.index(last["id"]):
            before = date - timedelta(days=1)
        return (
            self.timing(timeline, track, first["anchor"], before).at
            + self.timing(timeline, track, last["anchor"], date).at
        ) / 2

    # --- Points

    def _values(self, track: str, date: datetime.date, light: str | None) -> list[Any]:
        timeline = self.timeline_on(date)
        return [
            (
                point,
                stored_value(track, point["lights"].get(light, point["value"])),
                self.timing(timeline, track, point["anchor"], date).at,
            )
            for point in timeline[track]
        ]

    @staticmethod
    def _steps(values: list[Any], index: int) -> int | None:
        """Where the line toward a point starts, if it has steps on its way."""
        origin = values[index][0]["line"]["from"]
        if origin is None:
            return None
        first = next(
            (i for i in range(index - 1) if values[i][0]["id"] == origin),
            None,
        )
        if first is None:
            return None
        start, *steps, end = (value for _, value, _ in values[first : index + 1])
        if not all(isinstance(value, float) for value in (start, *steps, end)):
            return None
        # A step that isn't on the way is a point like any other.
        low, high = min(start, end), max(start, end)
        return first if all(low <= value <= high for value in steps) else None

    @staticmethod
    def _line(
        previous: float,
        at: float,
        value: Value,
        point: dict[str, Any],
        date: datetime.date,
    ) -> _Line:
        line = point["line"]
        minutes, shape = line["minutes"], line["shape"]
        start = begin = previous if minutes is None else at - minutes * 60
        if minutes is not None and shape == "smooth":
            begin = min(at, (previous + start) / 2)
        elif start < previous:
            start = begin = previous  # There is less time than it should take.
        return _Line(at, start, begin, value, shape, minutes, point, date)

    def lines(
        self,
        track: str,
        date: datetime.date,
        light: str | None = None,
    ) -> list[_Line]:
        """The points of a track around a day, each with the steps before it."""
        if light is not None and not self._has_own_values(track, date, light):
            light = None
        key = (track, date, light)
        if key in self._lines:
            return self._lines[key]
        lines: list[_Line] = []
        for days in range(-2, 3):
            day = date + timedelta(days=days)
            values = self._values(track, day, light)
            first_steps = {}
            for index in range(len(values)):
                if (first := self._steps(values, index)) is not None:
                    first_steps[index] = first
            steps = {
                step: index
                for index, first in first_steps.items()
                for step in range(first + 1, index)
            }
            waiting: list[_Line] = []
            for index, (point, value, at) in enumerate(values):
                on_the_way = index in steps
                before = waiting if on_the_way and waiting else lines
                previous = before[-1].at if before else at - DAY_MINUTES * 60
                line = self._line(previous, max(at, previous + 60), value, point, day)
                if on_the_way:
                    waiting.append(line)
                else:
                    line.steps, waiting = waiting, []
                    if line.steps:
                        line.falling = value <= lines[-1].value
                    lines.append(line)
        if len(self._lines) > 60:
            self._lines.clear()
        self._lines[key] = lines
        return lines

    def _has_own_values(self, track: str, date: datetime.date, light: str) -> bool:
        return any(
            light in point["lights"]
            for days in range(-2, 3)
            for point in self.timeline_on(date + timedelta(days=days))[track]
        )

    def _date(self, now: float) -> datetime.date:
        return datetime.datetime.fromtimestamp(now, self.sun.tz).date()

    def track_value(self, track: str, now: float, light: str | None = None) -> Value:
        """What a track shows at a moment."""
        lines = self.lines(track, self._date(now), light)
        current = max(
            (i for i, line in enumerate(lines) if line.begin <= now),
            default=0,
        )
        value = lines[0].value
        for line in lines[1 : current + 1]:
            value = mix(value, line.value, line.progress(now))
        moving = lines[current].moving(now)
        base = value
        for line in lines[current : current + 2]:
            for step in line.steps:
                if step.begin <= now:
                    moving = moving or step.moving(now)
                    limit = min if line.falling else max
                    value = mix(value, limit(step.value, base), step.progress(now))
        if track == COLOR and isinstance(value, float) and moving:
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

    def day(self, track: str, date: datetime.date) -> list[_Line]:
        """All points of a day in their order."""
        return [
            line
            for main in self.lines(track, date)
            for line in (*main.steps, main)
            if line.date == date
        ]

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
                line.start
                for track in TRACKS
                for line in self.lines(track, date)
                if line.start > start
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

    def _all_lines(self, now: float) -> Iterator[_Line]:
        for track in TRACKS:
            for line in self.lines(track, self._date(now)):
                yield from (*line.steps, line)

    def started_between(
        self,
        begin: datetime.datetime,
        end: datetime.datetime,
    ) -> list[dict[str, Any]]:
        """Points and scenes that start after `begin` and not after `end`."""
        first, last = begin.timestamp(), end.timestamp()
        date = self._date(last)
        return [
            line.point for line in self._all_lines(last) if first < line.start <= last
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
        times = [
            at for line in self._all_lines(stamp) for at in (line.start, line.at)
        ] + [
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
        stamp = now.timestamp()
        return min(
            (
                line.at - line.start
                for line in self._all_lines(stamp)
                # Also when called for the start itself.
                if line.start - 0.01 <= stamp < line.at
            ),
            default=None,
        )
