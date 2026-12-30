"""Tests for the timeline engine and its validation."""

import datetime
from zoneinfo import ZoneInfo

import pytest
import voluptuous as vol
from astral import Observer
from homeassistant.components.adaptive_lighting.timeline import (
    LightValue,
    SunTimes,
    TimelineEngine,
    ease,
    keyframes_from_curve,
    mix,
)
from homeassistant.components.adaptive_lighting.timeline_store import PROFILE_SCHEMA

TZ = ZoneInfo("Europe/London")
SUN = SunTimes(Observer(51.5, 0.0, 0), TZ)
MONDAY = datetime.date(2026, 3, 2)


def clock(minute):
    return {"type": "clock", "minute": minute}


def sun(event="sunset", **kwargs):
    return {"type": "sun", "event": event, **kwargs}


def light(brightness, kelvin=None, rgb=None, lights=None):
    color = {"rgb": rgb} if rgb else {"kelvin": kelvin or 3000}
    return {
        "type": "light",
        "brightness": brightness,
        "color": color,
        "lights": lights or {},
    }


def scene(entity_id="scene.evening"):
    return {"type": "scene", "entity_id": entity_id}


def keyframe(kf_id, anchor, look, kind="blend", minutes=0, **kwargs):
    if look["type"] == "scene":
        kind = "fade"
    return {
        "id": kf_id,
        "anchor": anchor,
        "look": look,
        "transition": {"type": kind, "minutes": minutes, "easing": "linear"}
        | kwargs.pop("transition", {}),
        **kwargs,
    }


def timeline(keyframes, days=range(7), name="Daily"):
    return {
        "id": name.lower(),
        "name": name,
        "days": list(days),
        "keyframes": keyframes,
    }


def profile(*timelines, selection="Automatic"):
    return PROFILE_SCHEMA({"selection": selection, "timelines": list(timelines)})


def engine(*timelines, selection="Automatic", sun_times=SUN, scene_values=None):
    return TimelineEngine(
        profile(*timelines, selection=selection),
        sun_times,
        scene_values,
    )


def at(hour, minute=0, date=MONDAY):
    return datetime.datetime.combine(
        date,
        datetime.time(hour, minute),
        tzinfo=TZ,
    ).astimezone(datetime.UTC)


def test_blend_between_keyframes():
    """A blend changes gradually over the whole gap."""
    subject = engine(
        timeline(
            [
                keyframe("a", clock(8 * 60), light(20, 2000)),
                keyframe("b", clock(12 * 60), light(100, 4000)),
            ],
        ),
    )
    assert subject.position(at(8)).value() == LightValue(20.0, 2000, (255, 137, 14))
    middle = subject.position(at(10)).value()
    assert middle.brightness == pytest.approx(60)
    assert middle.kelvin == 2667  # Halfway in mired, not in kelvin.
    assert subject.position(at(12)).value().brightness == 100


def test_blend_continues_past_midnight():
    subject = engine(
        timeline(
            [
                keyframe("a", clock(6 * 60), light(100)),
                keyframe("b", clock(18 * 60), light(20)),
            ],
        ),
    )
    value = subject.position(at(0, 0, MONDAY + datetime.timedelta(1))).value()
    assert value.brightness == pytest.approx(60)


def test_fade_holds_and_then_changes():
    subject = engine(
        timeline(
            [
                keyframe("a", clock(8 * 60), light(20)),
                keyframe("b", clock(12 * 60), light(100), "fade", 30),
            ],
        ),
    )
    assert subject.position(at(11, 29)).value().brightness == 20
    assert subject.position(at(11, 45)).value().brightness == pytest.approx(60)
    assert subject.position(at(12, 1)).value().brightness > 99
    assert subject.next_boundary(at(11)) == at(11, 30)
    assert subject.next_boundary(at(11, 40)) == at(12)


def test_fade_is_not_longer_than_the_gap():
    subject = engine(
        timeline(
            [
                keyframe("a", clock(600), light(20)),
                keyframe("b", clock(610), light(100), "fade", 60),
            ],
        ),
    )
    assert subject.position(at(10, 5)).value().brightness == pytest.approx(60)


def test_scene_starts_before_its_keyframe_and_holds():
    """The scene owns the lights from the start of its fade."""
    subject = engine(
        timeline(
            [
                keyframe("a", clock(8 * 60), light(80), "fade", 0),
                keyframe("s", clock(21 * 60), scene(), minutes=6),
            ],
        ),
    )
    assert subject.position(at(20, 53)).scene is None
    assert subject.position(at(20, 53)).value().brightness == 80
    assert subject.position(at(20, 55)).scene == "scene.evening"
    assert subject.position(at(23)).scene == "scene.evening"
    next_day = MONDAY + datetime.timedelta(1)
    assert subject.position(at(7, 59, next_day)).scene == "scene.evening"
    assert subject.position(at(8, 0, next_day)).scene is None


def test_blend_out_of_a_scene_is_limited():
    """Else the scene would never be shown; it starts from the scene's values."""
    subject = engine(
        timeline(
            [
                keyframe("s", clock(6 * 60), scene()),
                keyframe("a", clock(12 * 60), light(100)),
            ],
        ),
        scene_values=lambda _scene, _light: LightValue(50.0, 3000, (255, 180, 107)),
    )
    assert subject.position(at(11, 29)).scene == "scene.evening"
    position = subject.position(at(11, 45))
    assert position.scene is None
    assert position.value("light.one").brightness == pytest.approx(75)


def test_values_per_light():
    subject = engine(
        timeline(
            [
                keyframe(
                    "a",
                    clock(8 * 60),
                    light(
                        20,
                        lights={
                            "light.one": {
                                "brightness": 60,
                                "color": {"rgb": [255, 0, 0]},
                            },
                        },
                    ),
                ),
                keyframe("b", clock(12 * 60), light(100)),
            ],
        ),
    )
    position = subject.position(at(10))
    assert position.differs_per_light
    assert position.value("light.two").brightness == pytest.approx(60)
    assert position.value("light.one").brightness == pytest.approx(80)
    assert position.value("light.one").kelvin is None


def test_weekdays_and_selection():
    week = timeline([keyframe("a", clock(480), light(80))], range(5), "Workday")
    weekend = timeline([keyframe("a", clock(600), light(30))], (5, 6), "Weekend")
    subject = engine(week, weekend)
    saturday = MONDAY + datetime.timedelta(5)
    assert subject.position(at(12)).value().brightness == 80
    assert subject.position(at(12, 0, saturday)).value().brightness == pytest.approx(
        30,
        abs=0.1,
    )
    subject = engine(week, weekend, selection="Weekend")
    assert subject.position(at(12)).value().brightness == 30
    assert not engine(week, weekend, selection="Sun curve").enabled
    # A selection that no longer exists falls back to the weekdays.
    assert engine(week, weekend, selection="Gone").selection == "Automatic"


@pytest.mark.parametrize("follow", [0, 50, 100])
def test_following_the_sun_less(follow):
    kf = keyframe("a", sun("sunset", follow=follow), light(50))
    subject = engine(timeline([kf]))
    kf = subject.timelines[0]["keyframes"][0]
    low, high = subject.span(kf, 2026)
    full_low, full_high = SUN.year_range("sunset", 0, 2026)
    assert high - low == pytest.approx((full_high - full_low) * follow / 100)
    summer = subject.minute_on(kf, datetime.date(2026, 6, 21))
    winter = subject.minute_on(kf, datetime.date(2026, 12, 14))
    assert (summer > winter) is (follow > 0)


def test_offset_and_limits():
    subject = engine(
        timeline(
            [
                keyframe(
                    "a",
                    sun(offset=-30, earliest=17 * 60, latest=20 * 60),
                    light(5),
                ),
            ],
        ),
    )
    kf = subject.timelines[0]["keyframes"][0]
    assert subject.minute_on(kf, datetime.date(2026, 12, 21)) == 17 * 60
    assert subject.minute_on(kf, datetime.date(2026, 6, 21)) == 20 * 60
    march = datetime.date(2026, 3, 20)
    assert subject.minute_on(kf, march) == pytest.approx(
        SUN.minute("sunset", 0, march) - 30,
    )


def test_keyframes_never_change_order():
    """A sun keyframe is kept next to a neighbour it would cross."""
    subject = engine(
        timeline(
            [
                keyframe("late", clock(20 * 60), light(10)),
                keyframe("sunset", sun(), light(50)),
            ],
        ),
    )
    for month in range(1, 13):
        minutes = subject.minutes(subject.timelines[0], datetime.date(2026, month, 21))
        assert [kf["id"] for kf, _ in minutes] == ["sunset", "late"]
        assert minutes[0][1] < minutes[1][1]


def test_polar_night_uses_the_nearest_sunset():
    polar = SunTimes(Observer(70.0, 25.0, 0), ZoneInfo("Europe/Oslo"))
    minute = polar.minute("sunset", 0, datetime.date(2026, 12, 21))
    assert 10 * 60 < minute < 13 * 60
    # An elevation the sun never reaches there.
    assert polar.minute("rising", 60, datetime.date(2026, 6, 21)) == 6 * 60 + 30


@pytest.mark.parametrize("date", ["2026-03-29", "2026-10-25"])
def test_daylight_saving_days(date):
    """Every moment of a 23 or 25 hour day has a position."""
    subject = engine(
        timeline(
            [keyframe("a", clock(90), light(10)), keyframe("b", clock(600), light(90))],
        ),
    )
    start = datetime.datetime.combine(
        datetime.date.fromisoformat(date),
        datetime.time(),
        tzinfo=TZ,
    ).astimezone(datetime.UTC)
    for step in range(0, 26 * 60, 7):
        value = subject.position(start + datetime.timedelta(minutes=step)).value()
        assert 10 <= value.brightness <= 90


def test_started_between():
    subject = engine(
        timeline(
            [
                keyframe("a", clock(480), light(20), "fade", 10),
                keyframe("b", clock(720), light(100), "fade", 0),
            ],
        ),
    )
    assert [
        o.keyframe["id"] for o in subject.started_between(at(7, 49), at(7, 50))
    ] == [
        "a",
    ]
    assert subject.started_between(at(7, 50), at(7, 51)) == []


def test_mix_and_ease():
    red, blue = LightValue(10, None, (255, 0, 0)), LightValue(20, None, (0, 0, 255))
    assert mix(red, blue, 0) is red
    assert mix(red, blue, 1) is blue
    middle = mix(red, blue, 0.5)
    assert middle.brightness == 15
    assert max(middle.rgb) == 255
    for easing in ("linear", "ease_in", "ease_out", "ease_in_out"):
        assert ease(0, easing) == 0
        assert ease(1, easing) == 1
    assert ease(0.5, "ease_in") < 0.5 < ease(0.5, "ease_out")


def _invalid(change):
    kf = keyframe("a", clock(480), light(50))
    data = {"timelines": [timeline([kf])]}
    change(data, kf)
    return data


@pytest.mark.parametrize(
    "change",
    [
        lambda _, kf: kf["look"].update(brightness=0),
        lambda _, kf: kf["look"].update(color={"kelvin": 3000, "rgb": [1, 2, 3]}),
        lambda _, kf: kf["look"].update(lights={"switch.x": {}}),
        lambda _, kf: kf.update(anchor=clock(1440)),
        lambda _, kf: kf.update(anchor=sun("lunch")),
        lambda _, kf: kf.update(anchor=sun(earliest=900, latest=800)),
        lambda _, kf: kf.update(look=scene()),  # Blending toward a scene.
        lambda _, kf: kf.update(look=scene("light.x"), transition={"type": "fade"}),
        lambda d, _: d["timelines"][0].update(days=[0, 1]),
        lambda d, _: d["timelines"][0].update(days=[0, *range(7)]),
        lambda d, _: d["timelines"][0].update(name="Automatic"),
        lambda d, _: d["timelines"][0].update(keyframes=[]),
        lambda d, kf: d["timelines"][0].update(keyframes=[kf, kf]),
    ],
)
def test_invalid_profiles(change):
    with pytest.raises(vol.Invalid):
        PROFILE_SCHEMA(_invalid(change))


def test_keyframes_from_a_curve():
    """A day at 100 % with a dimmed night, and a scene from 21:30 to 7:00."""

    def brightness(minute):
        return min(100, max(10, 10 + (minute - 420) / 60 * 90))

    samples = [
        (minute, brightness(minute), 3000, minute < 420 or minute >= 1290)
        for minute in range(0, 1440, 5)
    ]
    frames = keyframes_from_curve(samples, clock, "scene.evening", 6)
    assert [kf["anchor"]["minute"] for kf in frames] == [420, 480, 1285, 1296]
    assert frames[0]["transition"]["type"] == "fade"
    assert frames[-1]["look"] == scene()
    PROFILE_SCHEMA({"timelines": [timeline(frames)]})


def test_keyframes_from_a_constant_curve():
    samples = [(minute, 40, 3000, False) for minute in range(0, 1440, 5)]
    frames = keyframes_from_curve(samples, clock, None, 0)
    assert len(frames) == 1
