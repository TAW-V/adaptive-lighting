"""Tests for the timeline engine and its validation."""

import datetime
from copy import deepcopy
from zoneinfo import ZoneInfo

import pytest
import voluptuous as vol
from astral import Observer
from homeassistant.components.adaptive_lighting.timeline import (
    SHAPES,
    SunTimes,
    TimelineEngine,
    ease,
    mix,
)
from homeassistant.components.adaptive_lighting.timeline_store import PROFILE_SCHEMA

TZ = ZoneInfo("Europe/London")
SUN = SunTimes(Observer(51.5, 0.0, 0), TZ)
MONDAY = datetime.date(2026, 3, 2)
TUESDAY = MONDAY + datetime.timedelta(1)


def clock(minute):
    return {"type": "clock", "minute": minute}


def sun(event="sunset", offset=0, **kwargs):
    return {"type": "sun", "event": event, "offset": offset, **kwargs}


def after(track, point_id, offset=0):
    return {"type": "point", "track": track, "id": point_id, "offset": offset}


def point(point_id, anchor, value=None, shape="linear", **kwargs):
    """Get a point; without a value, it goes on from the previous one."""
    line = {"shape": shape}
    return {"id": point_id, "anchor": anchor, "value": value, "line": line, **kwargs}


def scene(point_id, anchor, end=None, entity_id="scene.evening", **kwargs):
    return {
        "id": point_id,
        "anchor": anchor,
        "end": end,
        "entity_id": entity_id,
        **kwargs,
    }


def kelvin(value):
    return {"kelvin": value}


def timeline(brightness, color=None, scenes=(), days=range(7), name="Daily"):
    return {
        "id": name.lower(),
        "name": name,
        "days": list(days),
        "brightness": brightness,
        "color": color or [point("white", clock(0), kelvin(3000))],
        "scenes": list(scenes),
    }


def profile(*timelines, selection="Automatic"):
    return PROFILE_SCHEMA({"selection": selection, "timelines": list(timelines)})


def usual(track, now):
    """What Adaptive Lighting does in these tests: a line of 24 hours."""
    share = (now % 86400) / 86400
    return 100 - 50 * share if track == "brightness" else 5000 - 2000 * share


def engine(*timelines, selection="Automatic", adaptive=usual):
    return TimelineEngine(profile(*timelines, selection=selection), SUN, adaptive)


def at(hour, minute=0, date=MONDAY):
    return datetime.datetime.combine(
        date,
        datetime.time(hour, minute),
        tzinfo=TZ,
    ).astimezone(datetime.UTC)


def level(subject, *moment, light=None):
    return subject.position(at(*moment)).value(light).brightness


def minutes(subject, track, date=MONDAY):
    """Get the time of each point on a day."""
    return {
        stop.point["id"]: subject.minute(date, stop.at)
        for stop in subject.day(track, date)
        if stop.overtaken_by is None
    }


def test_line_from_the_previous_point():
    subject = engine(
        timeline(
            [point("a", clock(480), 20), point("b", clock(720), 100)],
            [
                point("a", clock(480), kelvin(2000)),
                point("b", clock(720), kelvin(4000)),
            ],
        ),
    )
    assert level(subject, 8) == pytest.approx(20)
    assert level(subject, 10) == pytest.approx(60)
    assert level(subject, 12) == pytest.approx(100)
    assert subject.position(at(10)).value().kelvin == 3000
    # Past midnight, to the first point of the next day.
    assert level(subject, 22) == pytest.approx(60)
    assert level(subject, 0, 0, TUESDAY) == pytest.approx(100 - 80 * 12 / 20)


def test_a_change_starts_at_a_point():
    """The start has no value of its own: it goes on from the previous point."""
    points = [
        point("a", clock(480), 20),
        point("starts", clock(690)),
        point("b", clock(720), 100),
        point("back", clock(1200)),
    ]
    subject = engine(timeline(points))
    assert level(subject, 11, 29) == 20
    assert level(subject, 11, 45) == pytest.approx(60)
    assert level(subject, 12, 1) == 100
    assert level(subject, 19) == 100
    assert subject.next_boundary(at(11)) == at(11, 30)
    assert subject.next_boundary(at(11, 40)) == at(12)
    # Each start has the changed value, unless it has its own.
    points[0]["value"] = 40
    assert level(engine(timeline(points)), 11) == 40
    points[1]["value"] = 70
    assert level(engine(timeline(points)), 11, 29) == pytest.approx(70, abs=0.3)


def test_a_light_goes_on_with_its_own_value():
    points = [
        point("a", clock(480), 20, lights={"light.one": 60}),
        point("starts", clock(690)),
        point("b", clock(720), 100),
    ]
    subject = engine(timeline(points))
    assert level(subject, 11, light="light.one") == 60
    assert level(subject, 11, light="light.two") == 20


def test_smooth_line():
    """Like the tanh mode, which has 5 % to go at both ends of its ramp."""
    smooth = [point("a", clock(480), 100), point("b", clock(600), 1, "smooth")]
    subject = engine(timeline(smooth))
    assert level(subject, 8, 30) == pytest.approx(95, abs=0.3)
    assert level(subject, 9) == pytest.approx(50.5)
    assert level(subject, 9, 30) == pytest.approx(6, abs=0.3)
    # Half of it, for a line that is on its way already.
    smooth[1]["line"]["shape"] = "fast_start"
    subject = engine(timeline(smooth))
    assert level(subject, 8, 6) < 86
    assert level(subject, 9, 50) == pytest.approx(1, abs=0.5)


def test_line_like_adaptive_lighting():
    """The same line, moved to where the points are."""

    def usual_at(hour):
        return usual("brightness", at(hour).timestamp())

    points = [
        point("a", clock(480), usual_at(8), "adaptive"),
        point("b", clock(720), usual_at(12) + 0.2, "adaptive"),
        point("goes on", clock(960), None, "adaptive"),
        point("moved", clock(1200), 20, "adaptive"),
    ]
    subject = engine(timeline(points))

    def expected(*moment):
        return usual("brightness", at(*moment).timestamp())

    # The second value is what it is there, apart from rounding.
    assert level(subject, 10) == pytest.approx(expected(10))
    assert level(subject, 13) == pytest.approx(expected(13))
    assert level(subject, 16) == pytest.approx(expected(16))
    assert level(subject, 20) == pytest.approx(20)
    correction = 20 - expected(20)
    assert level(subject, 18) == pytest.approx(expected(18) + correction / 2)
    # A point that goes on follows the line from a changed value.
    points[1]["value"] = 45
    subject = engine(timeline(points))
    assert level(subject, 16) == pytest.approx(45 + expected(16) - expected(12))


def test_the_tracks_are_independent():
    brightness = [point("a", clock(480), 20), point("b", clock(720), 100)]
    color = [
        point("a", sun("sunrise"), kelvin(2000)),
        point("b", sun(), kelvin(4000)),
    ]
    subject = engine(timeline(brightness, color))
    changed = engine(timeline([point("x", clock(1000), 7)], color))
    for hour in range(24):
        first, second = (e.position(at(hour)).value() for e in (subject, changed))
        assert first.kelvin == second.kelvin
        assert second.brightness == 7


def test_based_on_other_points():
    subject = engine(
        timeline(
            [
                point("a", sun(offset=-30), 80),
                point("b", after("brightness", "a", 45), 40),
            ],
            [point("c", after("scenes", "s", -20), kelvin(2500))],
            [scene("s", after("brightness", "b", 10), clock(1400))],
        ),
    )
    for date in (MONDAY, datetime.date(2026, 6, 21)):
        sunset = SUN.minute("sunset", 0, date)
        assert minutes(subject, "brightness", date) == {
            "a": pytest.approx(sunset - 30, abs=0.01),
            "b": pytest.approx(sunset + 15, abs=0.01),
        }
        assert minutes(subject, "color", date)["c"] == pytest.approx(
            sunset + 5,
            abs=0.01,
        )


def test_between_two_points():
    halfway = {"type": "between", "points": ["a", "b"], "offset": 10}
    subject = engine(
        timeline(
            [
                point("a", clock(480), 1),
                point("m", halfway, 9),
                point("b", clock(900), 2),
            ],
        ),
    )
    assert minutes(subject, "brightness")["m"] == pytest.approx(700)
    day = deepcopy(subject.timelines[0])
    day["brightness"][1]["anchor"]["percent"] = 90
    assert minutes(engine(day), "brightness")["m"] == pytest.approx(868)
    # From the evening before to this morning.
    halfway = {"type": "between", "points": ["b", "a"]}
    subject = engine(
        timeline(
            [
                point("m", halfway, 9),
                point("a", clock(480), 1),
                point("b", clock(1320), 2),
            ],
        ),
    )
    assert minutes(subject, "brightness")["m"] == pytest.approx(180)
    # After the evening point it is in the night that begins on this day.
    day = deepcopy(subject.timelines[0])
    day["brightness"].append(day["brightness"].pop(0))
    subject = engine(day)
    assert minutes(subject, "brightness")["m"] == pytest.approx(180 + 1440)


def test_scenes_have_the_lights_for_a_while():
    subject = engine(
        timeline(
            [point("a", clock(480), 80)],
            scenes=[scene("s", clock(1290), sun("sunrise"), transition=6)],
        ),
    )
    assert subject.position(at(21, 29)).scene is None
    position = subject.position(at(21, 30))
    assert position.scene == "scene.evening"
    assert position.scene_transition == 360
    assert subject.position(at(3, 0, TUESDAY)).scene == "scene.evening"
    assert subject.position(at(7, 0, TUESDAY)).scene is None
    assert position.value().brightness == 80  # The points go on below it.


def test_scene_until_the_next_point():
    subject = engine(
        timeline(
            [point("a", clock(480), 80), point("b", clock(1380), 10)],
            scenes=[scene("s", clock(1290)), scene("t", clock(1320), None, "script.x")],
        ),
    )
    assert subject.position(at(21, 40)).scene == "scene.evening"
    assert subject.position(at(22, 10)).scene == "script.x"  # The last that started.
    assert subject.position(at(23, 1)).scene is None


def test_values_per_light():
    subject = engine(
        timeline(
            [
                point("a", clock(480), 20, lights={"light.one": 60}),
                point("b", clock(720), 100),
            ],
        ),
    )
    assert subject.position(at(10)).differs_per_light
    assert level(subject, 10, light="light.two") == pytest.approx(60)
    assert level(subject, 10, light="light.one") == pytest.approx(80)


def test_weekdays_and_selection():
    week = timeline([point("a", clock(480), 80)], days=range(5), name="Workday")
    weekend = timeline([point("a", clock(600), 30)], days=(5, 6), name="Weekend")
    subject = engine(week, weekend)
    saturday = MONDAY + datetime.timedelta(5)
    assert level(subject, 12) == 80
    assert level(subject, 12, 0, saturday) == 30
    assert level(engine(week, weekend, selection="Weekend"), 12) == 30
    assert not engine(week, weekend, selection="Sun curve").enabled
    # A selection that no longer exists falls back to the weekdays.
    assert engine(week, weekend, selection="Gone").selection == "Automatic"


@pytest.mark.parametrize("follow", [0, 50, 100])
def test_following_the_sun_less(follow):
    subject = engine(timeline([point("a", sun(follow=follow), 50)]))
    summer, winter = (
        minutes(subject, "brightness", datetime.date(2026, *day))["a"]
        for day in ((6, 21), (12, 14))
    )
    low, high = SUN.year_range("sunset", 0, 2026)
    assert summer - winter == pytest.approx((high - low) * follow / 100, abs=6)


def test_offset_and_limits():
    anchor = sun(offset=-30, earliest=17 * 60, latest=20 * 60)
    subject = engine(timeline([point("a", anchor, 5)]))
    day = subject.timelines[0]
    march = datetime.date(2026, 3, 20)
    for date, held, expected in (
        (datetime.date(2026, 12, 21), "earliest", 17 * 60),
        (datetime.date(2026, 6, 21), "latest", 20 * 60),
        (march, None, SUN.minute("sunset", 0, march) - 30),
    ):
        timing = subject.timing(day, "brightness", day["brightness"][0]["anchor"], date)
        assert timing.held == held
        assert subject.minute(date, timing.at) == pytest.approx(expected, abs=0.01)
        assert (timing.at == timing.natural) is (held is None)


def test_a_point_that_comes_after_the_next_one_is_left_out():
    points = [
        point("day", clock(480), 100),
        point("sunset", sun(), 50),
        point("late", clock(19 * 60)),
        point("night", clock(22 * 60), 10),
    ]
    subject = engine(timeline(points))
    winter, summer = datetime.date(2026, 1, 21), datetime.date(2026, 6, 21)
    assert list(minutes(subject, "brightness", winter)) == [p["id"] for p in points]
    assert list(minutes(subject, "brightness", summer)) == ["day", "late", "night"]
    (left_out,) = (s for s in subject.day("brightness", summer) if s.overtaken_by)
    assert left_out.point["id"] == "sunset"
    assert left_out.overtaken_by["id"] == "late"
    # What goes on from it still has its value.
    assert level(subject, 19, 0, summer) == 50
    assert level(subject, 19, 0, winter) == 50


def test_polar_night_uses_the_nearest_sunset():
    polar = SunTimes(Observer(70.0, 25.0, 0), ZoneInfo("Europe/Oslo"))
    minute = polar.minute("sunset", 0, datetime.date(2026, 12, 21))
    assert 10 * 60 < minute < 13 * 60
    # An elevation the sun never reaches there.
    assert polar.minute("rising", 60, datetime.date(2026, 6, 21)) == 6 * 60 + 30


@pytest.mark.parametrize("date", ["2026-03-29", "2026-10-25"])
def test_daylight_saving_days(date):
    """Every moment of a 23 or 25 hour day has a value."""
    subject = engine(
        timeline(
            [point("a", clock(90), 10), point("b", clock(600), 90)],
            scenes=[scene("s", clock(1300), clock(60))],
        ),
    )
    start = datetime.datetime.combine(
        datetime.date.fromisoformat(date),
        datetime.time(),
        tzinfo=TZ,
    ).astimezone(datetime.UTC)
    for step in range(0, 26 * 60, 7):
        moment = start + datetime.timedelta(minutes=step)
        assert 10 <= subject.position(moment).value().brightness <= 90
        assert subject.next_boundary(moment) > moment


def test_started_between():
    subject = engine(
        timeline(
            [point("a", clock(480), 20), point("b", clock(720), 100)],
            scenes=[scene("s", clock(500))],
        ),
    )

    def started(*times):
        found = subject.started_between(at(*times[0]), at(*times[1]))
        return [item["id"] for item in found]

    assert started((7, 59), (8, 0)) == ["a"]
    assert started((8, 0), (8, 1)) == []
    assert started((8, 19), (8, 20)) == ["s"]


def test_mix_and_ease():
    assert mix(10.0, 20.0, 0.5) == 15
    red, blue = (255, 0, 0), (0, 0, 255)
    assert mix(red, blue, 0) == red
    assert mix(red, blue, 1) == blue
    assert max(mix(red, blue, 0.5)) == pytest.approx(255)
    for shape in SHAPES:
        assert ease(0, shape) == pytest.approx(0)
        assert ease(1, shape) == pytest.approx(1)
    assert ease(0.5, "ease_in") < 0.5 < ease(0.5, "ease_out")


def _change_point(**changes):
    return lambda d: d["timelines"][0]["brightness"][0].update(changes)


def _change(**changes):
    return lambda d: d["timelines"][0].update(changes)


@pytest.mark.parametrize(
    "change",
    [
        _change_point(value=0),
        _change_point(value=kelvin(3000)),
        _change_point(lights={"switch.x": 5}),
        _change_point(line={"shape": "bumpy"}),
        _change_point(anchor=clock(1440)),
        _change_point(anchor=sun("lunch")),
        _change_point(anchor=sun(earliest=900, latest=800)),
        _change_point(anchor=after("brightness", "gone")),
        _change_point(anchor=after("brightness", "a")),
        _change_point(anchor=after("color", "loop")),
        _change_point(anchor={"type": "between", "points": ["b", "b"]}),
        _change(color=[point("c", clock(0), {"kelvin": 3000, "rgb": [1, 2, 3]})]),
        _change(scenes=[scene("s", clock(0), None, "light.x")]),
        _change(scenes=[scene("s", clock(0), after("scenes", "s"))]),
        _change_point(anchor={"type": "between", "points": ["b"]}),
        _change(brightness=[point("a", clock(0))]),
        _change(brightness=[]),
        _change(color=[]),
        _change(brightness=[point("a", clock(0), 5)] * 2),
        _change(days=[0, 1]),
        _change(days=[0, *range(7)]),
        _change(name="Automatic"),
        _change(name="Sun curve"),
    ],
)
def test_invalid_profiles(change):
    data = {
        "timelines": [
            timeline(
                [point("a", clock(480), 50), point("b", clock(490), 50)],
                [point("loop", after("brightness", "a"), kelvin(3000))],
            ),
        ],
    }
    PROFILE_SCHEMA(data)
    change(data)
    with pytest.raises(vol.Invalid):
        PROFILE_SCHEMA(data)
