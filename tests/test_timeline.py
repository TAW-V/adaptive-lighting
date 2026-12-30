"""Tests for the timeline engine and its validation."""

import datetime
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


def point(point_id, anchor, value, minutes=None, shape="linear", **kwargs):
    """Get a point; by default its line comes from the previous point."""
    line = {"shape": shape, "minutes": minutes, "from": kwargs.pop("origin", None)}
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


def engine(*timelines, selection="Automatic", sun_times=SUN):
    return TimelineEngine(profile(*timelines, selection=selection), sun_times)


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
        line.point["id"]: subject.minute(date, line.at)
        for line in subject.day(track, date)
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


def test_line_of_some_minutes():
    subject = engine(
        timeline([point("a", clock(480), 20, 0), point("b", clock(720), 100, 30)]),
    )
    assert level(subject, 11, 29) == 20
    assert level(subject, 11, 45) == pytest.approx(60)
    assert level(subject, 12, 1) == 100
    assert subject.next_boundary(at(11)) == at(11, 30)
    assert subject.next_boundary(at(11, 40)) == at(12)


def test_line_is_not_longer_than_the_gap():
    subject = engine(
        timeline([point("a", clock(600), 20, 0), point("b", clock(610), 100, 60)]),
    )
    assert 20 < level(subject, 10, 5) < 100
    assert level(subject, 10, 0) == pytest.approx(20)


def test_smooth_line_has_tails():
    """Like the tanh mode: 5 % to go at both ends of its minutes."""
    subject = engine(
        timeline(
            [
                point("a", clock(480), 100, 60, "smooth"),
                point("b", clock(1200), 0 + 1, 60, "smooth"),
            ],
        ),
    )
    assert level(subject, 19) == pytest.approx(95, abs=0.2)
    assert level(subject, 19, 30) == pytest.approx(50.5, abs=0.2)
    assert level(subject, 20) == pytest.approx(6, abs=0.2)
    assert level(subject, 22) == pytest.approx(1, abs=0.1)


def test_line_past_a_step():
    """The lights stay at the step until the line passes its level."""
    points = [
        point("day", clock(480), 100, 0),
        point("evening", clock(960), 50, 30),
        point("night", clock(1260), 0 + 10, 60, origin="day"),
    ]
    subject = engine(timeline(points))
    assert level(subject, 15, 45) == pytest.approx(75)
    assert level(subject, 18) == 50
    # From 100 to 10 in an hour: at 50 after 33 minutes.
    assert level(subject, 20, 30) == 50
    assert level(subject, 20, 45) == pytest.approx(32.5)
    # A step that is not in between is an ordinary point.
    points[1]["value"] = 5
    subject = engine(timeline(points))
    assert level(subject, 20, 30) == pytest.approx(7.5)


def test_the_tracks_are_independent():
    brightness = [point("a", clock(480), 20, 0), point("b", clock(720), 100, 0)]
    color = [
        point("a", sun("sunrise"), kelvin(2000), 0),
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


def test_halfway():
    halfway = {"type": "halfway", "points": ["a", "b"], "offset": 10}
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
    # From the evening before to this morning.
    halfway = {"type": "halfway", "points": ["b", "a"]}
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


def test_scenes_have_the_lights_for_a_while():
    subject = engine(
        timeline(
            [point("a", clock(480), 80, 0)],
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
            [point("a", clock(480), 80, 0), point("b", clock(1380), 10, 15)],
            scenes=[scene("s", clock(1290)), scene("t", clock(1320), None, "script.x")],
        ),
    )
    assert subject.position(at(21, 40)).scene == "scene.evening"
    assert subject.position(at(22, 10)).scene == "script.x"  # The last that started.
    assert subject.position(at(22, 46)).scene is None  # The line to "b" has begun.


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


def test_points_never_change_order():
    """A point waits for the one before it."""
    subject = engine(
        timeline([point("sunset", sun(), 50), point("late", clock(19 * 60), 10)]),
    )
    for month in range(1, 13):
        found = minutes(subject, "brightness", datetime.date(2026, month, 21))
        assert list(found) == ["sunset", "late"]
        assert found["sunset"] <= found["late"]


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
            [point("a", clock(480), 20, 10), point("b", clock(720), 100, 0)],
            scenes=[scene("s", clock(500))],
        ),
    )

    def started(*times):
        found = subject.started_between(at(*times[0]), at(*times[1]))
        return [item["id"] for item in found]

    assert started((7, 49), (7, 50)) == ["a"]
    assert started((7, 50), (7, 51)) == []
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
        _change_point(anchor={"type": "halfway", "points": ["b", "b"]}),
        _change(color=[point("c", clock(0), {"kelvin": 3000, "rgb": [1, 2, 3]})]),
        _change(scenes=[scene("s", clock(0), None, "light.x")]),
        _change(scenes=[scene("s", clock(0), after("scenes", "s"))]),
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
