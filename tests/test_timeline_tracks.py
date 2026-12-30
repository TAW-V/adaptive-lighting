"""Tests for the two tracks of a timeline, and points that depend on others."""

import datetime

import pytest
import voluptuous as vol
from homeassistant.components.adaptive_lighting.const import (
    CONF_EVENING_BRIGHTNESS,
    CONF_EVENING_OFFSET,
    CONF_MAX_BRIGHTNESS,
    CONF_MIN_SUNSET_TIME,
    CONF_SLEEP_MODE_SCENE,
)
from homeassistant.components.adaptive_lighting.timeline import LightValue
from homeassistant.components.adaptive_lighting.timeline_store import (
    PROFILE_SCHEMA,
    async_get_timeline_store,
)
from homeassistant.components.light import ATTR_BRIGHTNESS, SERVICE_TURN_ON

from .test_switch import ENTITY_LIGHT_1, ENTITY_LIGHT_2, _turn_lights
from .test_timeline import MONDAY, SUN, at, clock, engine, keyframe, light, scene, sun
from .test_timeline import timeline as old_timeline
from .test_timeline_curve import (
    DAY,
    _go,
    curve_value,
    one_clock,  # noqa: F401
    sun_look,
    switch,  # noqa: F401
)
from .test_timeline_curve import at as at_day
from .test_timeline_curve import save as save_timelines
from .test_timeline_switch import brightness, client, ws  # noqa: F401


def level(brightness, **lights):
    lights = {f"light.{name}": value for name, value in lights.items()}
    return {"type": "value", "brightness": brightness, "lights": lights}


def warmth(kelvin):
    return {"type": "value", "color": {"kelvin": kelvin}}


def point(track, kf_id, offset=0, moment=None):
    return {
        "type": "point",
        "track": track,
        "id": kf_id,
        "offset": offset,
        "moment": moment,
    }


def tracks(brightness, color, scenes=(), days=range(7), name="Daily", **shared):
    return {
        "id": name.lower(),
        "name": name,
        "days": list(days),
        "sun": shared,
        "brightness": list(brightness),
        "color": list(color),
        "scenes": list(scenes),
    }


CURVE = keyframe("curve", clock(0), sun_look(), "fade")


def test_tracks_are_independent():
    """Each has its own times and transitions."""
    color = [keyframe("c", clock(720), warmth(4000), "fade", 0)]
    evening = keyframe("d", clock(1200), warmth(2000), "fade", 60)
    dim = keyframe("b", clock(1080), level(20), "fade", 10)
    morning = keyframe("a", clock(480), level(80), "fade", 0)
    subject = engine(tracks([morning, dim], [*color, evening]))
    value = subject.position(at(17, 55)).value()
    assert (value.brightness, value.kelvin) == (50, 4000)
    assert subject.position(at(18)).value().brightness == 20
    assert 2000 < subject.position(at(19, 30)).value().kelvin < 4000
    assert subject.next_boundary(at(18, 30)) == at(19)
    # Another brightness changes nothing about the color, and the other way around.
    other = engine(tracks([keyframe("x", clock(600), level(5))], [*color, evening]))
    third = engine(tracks([morning, dim], [keyframe("y", clock(0), warmth(3000))]))
    for hour in range(24):
        here = subject.position(at(hour)).value()
        assert other.position(at(hour)).value().kelvin == here.kelvin
        assert third.position(at(hour)).value().brightness == here.brightness


def test_a_scene_is_in_both_tracks():
    """It ends when one track goes on; the other keeps what the scene showed."""
    subject = engine(
        tracks(
            [
                keyframe("a", clock(480), level(80), "fade", 0),
                keyframe("b", clock(1380), level(10), "fade", 0),
            ],
            [keyframe("c", clock(540), warmth(3500), "fade", 0)],
            [keyframe("s", clock(1260), scene(), minutes=6)],
        ),
        scene_values=lambda _scene, _light: LightValue(40.0, None, (90, 0, 255)),
    )
    assert subject.position(at(20, 53)).scene is None
    assert subject.position(at(20, 53)).value() == LightValue(
        80.0,
        3500,
        subject.position(at(12)).value().rgb,
    )
    assert subject.position(at(20, 54)).scene == "scene.evening"
    assert subject.position(at(20, 54)).scene_at == at(21)
    assert subject.position(at(22, 59)).scene == "scene.evening"
    position = subject.position(at(23, 1))
    assert position.scene is None
    assert position.differs_per_light
    assert position.value("light.x") == LightValue(10.0, None, (90, 0, 255))
    next_day = MONDAY + datetime.timedelta(1)
    assert subject.position(at(9, 1, next_day)).value("light.x").kelvin == 3500


def test_leaving_a_script_shows_the_values_before_it():
    """Nobody knows what a script does."""
    subject = engine(
        tracks(
            [
                keyframe("a", clock(480), level(80), "fade", 0),
                keyframe("b", clock(1380), level(10), "fade", 0),
            ],
            [keyframe("c", clock(540), warmth(3500), "fade", 0)],
            [keyframe("s", clock(1260), scene("script.party"))],
        ),
    )
    assert subject.position(at(22)).scene == "script.party"
    value = subject.position(at(23, 30)).value()
    assert (value.brightness, value.kelvin) == (10, 3500)


# --- Points that depend on others


def test_points_that_depend_on_other_points():
    """Also on one in the other track, that depends on a third one."""
    day = tracks(
        [
            keyframe("dim", sun(offset=-30), level(40)),
            keyframe("low", point("color", "warm", 45), level(5)),
        ],
        [
            keyframe("cool", clock(600), warmth(5000)),
            keyframe("warm", point("brightness", "dim", 20), warmth(2200)),
        ],
        [keyframe("s", point("brightness", "low", 60), scene(), minutes=5)],
    )
    subject = engine(day)
    (day,) = subject.timelines
    for month in (1, 6, 12):
        date = datetime.date(2026, month, 10)
        dim, low = (subject.minute_on(day, k, date) for k in day["brightness"])
        warm = subject.minute_on(day, day["color"][1], date)
        assert dim == pytest.approx(SUN.minute("sunset", 0, date) - 30)
        assert (warm, low) == pytest.approx((dim + 20, dim + 65))
        assert subject.minute_on(day, day["scenes"][0], date) == pytest.approx(low + 60)
    low_span, high_span = subject.span(day, day["brightness"][1], 2026)
    assert high_span - low_span > 200


@pytest.mark.parametrize(
    ("minute", "offset", "expected"),
    [(1400, 90, 1439), (30, -60, 0)],
)
def test_points_stay_on_their_day(minute, offset, expected):
    subject = engine(
        tracks(
            [
                keyframe("a", clock(minute), level(40)),
                keyframe("b", point("brightness", "a", offset), level(5)),
            ],
            [keyframe("c", clock(0), warmth(3000))],
        ),
    )
    (day,) = subject.timelines
    assert subject.minute_on(day, day["brightness"][1], MONDAY) == expected
    for hour in range(24):  # Every moment still has a position.
        assert 5 <= subject.position(at(hour)).value().brightness <= 40


def test_points_depend_on_the_timeline_of_the_day():
    """Two timelines can have points with the same id."""
    week, weekend = (
        tracks(
            [
                keyframe("a", clock(start), level(80), "fade", 0),
                keyframe("b", point("brightness", "a", 60), level(20), "fade", 0),
            ],
            [keyframe("c", clock(0), warmth(3000))],
            days=days,
            name=name,
        )
        for start, days, name in ((420, range(5), "Week"), (600, (5, 6), "Weekend"))
    )
    subject = engine(week, weekend)
    assert subject.position(at(8, 1)).value().brightness == 20
    saturday = MONDAY + datetime.timedelta(5)
    assert subject.position(at(10, 30, saturday)).value().brightness == 80
    assert subject.position(at(11, 1, saturday)).value().brightness == 20


@pytest.mark.parametrize(
    "anchors",
    [
        (point("brightness", "a"), clock(0)),  # On itself.
        (point("color", "b"), point("brightness", "a")),  # In a circle.
        (point("brightness", "gone"), clock(0)),
        (point("scenes", "b"), clock(0)),
        (point("color", "b", moment="sunset"), clock(0)),  # Not a sun curve.
        (point("color", "b", moment="lunch"), clock(0)),
        (point("color", "b", 1000), clock(0)),
    ],
)
def test_impossible_points(anchors):
    first, second = anchors
    day = tracks(
        [keyframe("a", first, level(5))],
        [keyframe("b", second, warmth(3000))],
    )
    with pytest.raises(vol.Invalid):
        PROFILE_SCHEMA({"timelines": [day]})


def test_both_tracks_need_something():
    with pytest.raises(vol.Invalid):
        PROFILE_SCHEMA({"timelines": [tracks([CURVE], [])]})
    only_a_scene = tracks([], [], [keyframe("s", clock(9), scene())])
    assert engine(only_a_scene).position(at(12)).scene == "scene.evening"


async def test_points_that_depend_on_the_sun_curve(client, switch):  # noqa: F811
    """They move with its moments, so with the settings of the profile."""
    day = tracks(
        [CURVE],
        [
            keyframe("c", point("brightness", "curve", 10, "evening"), warmth(2100)),
            keyframe("d", clock(300), warmth(4000)),
        ],
    )
    profile = PROFILE_SCHEMA({"timelines": [day]})
    subject = switch.create_timeline_engine(profile)
    (day,) = subject.timelines
    sunset = subject.sun.minute("sunset", 0, DAY)
    assert subject.minute_on(day, day["color"][0], DAY) == pytest.approx(
        sunset - 30 + 10,
        abs=0.1,
    )
    entry_id = switch._config_entry.entry_id
    assert (await ws(client, "save", entry_id=entry_id, profile=profile))["success"]
    # A curve without an evening doesn't have this moment.
    day["brightness"][0]["look"]["settings"] = {CONF_EVENING_BRIGHTNESS: 0}
    result = await ws(client, "save", entry_id=entry_id, profile=profile)
    assert "moment" in result["error"]["message"]


# --- Tracks with a sun curve


async def test_own_brightness_with_the_color_of_the_curve(switch):  # noqa: F811
    """The color goes on exactly like the profile, into the scene of the night."""
    morning = keyframe("a", clock(420), level(70), "fade", 0)
    late = keyframe("b", clock(1200), level(30), "fade", 0)
    subject = switch.create_timeline_engine(
        PROFILE_SCHEMA({"timelines": [tracks([morning, late], [CURVE])]}),
    )
    for minutes in range(8 * 60, 22 * 60, 17):
        moment = at_day(0, minutes)
        position = subject.position(moment)
        assert position.curve is None
        value = position.value()
        assert value.kelvin == curve_value(switch, moment)[1]
        assert value.brightness == (70 if minutes < 1200 else 30)
    night = subject.position(at_day(23))
    assert night.scene is None
    assert night.color.scene == "scene.bedtime"
    assert night.value().brightness == 30


async def test_shared_and_own_settings_of_the_curves(switch):  # noqa: F811
    """The sunset is for both tracks, the evening of each track is its own."""
    own = sun_look(**{CONF_EVENING_OFFSET: 0, CONF_MAX_BRIGHTNESS: 90})
    day = tracks([keyframe("x", clock(0), own)], [CURVE])
    day["sun"] = {CONF_MIN_SUNSET_TIME: "20:00:00"}
    subject = switch.create_timeline_engine(PROFILE_SCHEMA({"timelines": [day]}))
    options = subject.position(at_day(12)).curve
    assert options is not None
    usual = switch._sun_light_settings
    changed = switch._curve({**day["sun"], **own["settings"]}).settings
    for minutes in range(0, 1440, 13):
        moment = at_day(0, minutes)
        values = switch._curve_values(options, moment)
        assert values["brightness_pct"] == pytest.approx(
            changed.brightness_and_color(moment, is_sleep=False)["brightness_pct"],
        )
        color = switch._curve(day["sun"]).settings
        assert (
            values["color_temp_kelvin"]
            == color.brightness_and_color(
                moment,
                is_sleep=False,
            )["color_temp_kelvin"]
        )
    assert usual.max_brightness == 100


async def test_lights_during_a_half_scene(hass, freezer, switch):  # noqa: F811
    """A brightness during the scene of the night ends it for the brightness."""
    both = [ENTITY_LIGHT_1, ENTITY_LIGHT_2]
    freezer.move_to(at_day(20))
    day = tracks([CURVE, keyframe("b", clock(1380), level(50), "fade", 0)], [CURVE])
    await save_timelines(hass, switch, day)
    await _turn_lights(hass, SERVICE_TURN_ON, both)
    await _go(hass, freezer, 22, 35)
    assert switch._sleep_scene_active
    assert [brightness(hass, e) for e in both] == [10, 20]
    await _go(hass, freezer, 23)
    assert not switch._sleep_scene_active
    assert [brightness(hass, e) for e in both] == [128, 128]
    # The brightness follows the curve again: the scene is there at once.
    await _go(hass, freezer, 0, 0, DAY + datetime.timedelta(1))
    assert switch._sleep_scene_active
    assert [brightness(hass, e) for e in both] == [10, 20]
    assert hass.states.get(ENTITY_LIGHT_1).attributes[ATTR_BRIGHTNESS] == 10


# --- Timelines from before the tracks


def test_conversion_of_one_list_of_keyframes():
    lights = {"light.one": {"brightness": 60, "color": {"rgb": [255, 0, 0]}}}
    morning = {CONF_EVENING_BRIGHTNESS: 30, CONF_MIN_SUNSET_TIME: "20:00:00"}
    evening = {CONF_MIN_SUNSET_TIME: "20:00:00", CONF_SLEEP_MODE_SCENE: "scene.x"}
    old = old_timeline(
        [
            keyframe("a", clock(0), sun_look(**morning), "fade"),
            keyframe("b", clock(600), light(20, 3000, lights=lights), auto_on=True),
            keyframe("c", clock(900), sun_look(**evening), "fade"),
            keyframe("s", clock(1300), scene(), minutes=6),
        ],
    )
    (day,) = PROFILE_SCHEMA({"timelines": [old]})["timelines"]
    assert "keyframes" not in day
    assert day["sun"] == {CONF_MIN_SUNSET_TIME: "20:00:00"}  # The same in both.
    assert [k["id"] for k in day["brightness"]] == ["a", "b", "c"]
    assert [k["id"] for k in day["color"]] == ["a", "b", "c"]
    assert [k["id"] for k in day["scenes"]] == ["s"]
    assert day["brightness"][0]["look"]["settings"] == {CONF_EVENING_BRIGHTNESS: 30}
    assert day["color"][0]["look"]["settings"] == {}
    for track in ("brightness", "color"):
        settings = day[track][2]["look"]["settings"]
        assert settings == {CONF_SLEEP_MODE_SCENE: "scene.x"}
    assert day["brightness"][1]["look"] == {
        "type": "value",
        "brightness": 20,
        "lights": {"light.one": 60},
    }
    assert day["color"][1]["look"]["lights"] == {"light.one": {"rgb": [255, 0, 0]}}
    assert [k["auto_on"] for k in day["brightness"] + day["color"]].count(True) == 1
    # Converting again changes nothing.
    assert PROFILE_SCHEMA({"timelines": [day]})["timelines"] == [day]


@pytest.mark.parametrize("keyframes", [3, [3], [{"look": {}}], [{"look": 1}]])
def test_conversion_of_nonsense(keyframes):
    with pytest.raises(vol.Invalid):
        PROFILE_SCHEMA({"timelines": [old_timeline(keyframes)]})


async def test_stored_timelines_are_converted(hass, hass_storage):
    """The old file stays as it is, for an older version of the integration."""
    day = old_timeline([keyframe("curve", clock(0), sun_look(), "fade")])
    profile = {"selection": "Daily", "timelines": [day]}
    old = {"version": 1, "minor_version": 1, "key": "adaptive_lighting.timelines"}
    hass_storage["adaptive_lighting.timelines"] = old | {
        "data": {"profiles": {"one": profile}},
    }
    store = await async_get_timeline_store(hass)
    assert store.get("one") == PROFILE_SCHEMA(profile)
    assert store.get("one")["selection"] == "Daily"
    await store.async_set("two", store.get("one"))
    saved = hass_storage["adaptive_lighting.timeline_tracks"]["data"]["profiles"]
    assert set(saved) == {"one", "two"}
    assert hass_storage["adaptive_lighting.timelines"]["data"] == {
        "profiles": {"one": profile},
    }


# --- From the curve to own points


async def test_own_points_instead_of_the_curve(client, switch):  # noqa: F811
    """They resemble it and follow the sun; the scene becomes a point too."""
    day = PROFILE_SCHEMA({"timelines": [tracks([CURVE], [CURVE])]})["timelines"][0]
    entry_id = switch._config_entry.entry_id

    async def convert(track, date):
        result = await ws(
            client,
            "points",
            entry_id=entry_id,
            profile={"timelines": [day]},
            timeline_id="daily",
            date=date.isoformat(),
            track=track,
        )
        assert result["success"], result
        return result["result"]

    for track, close in (("brightness", 3), ("color", 150)):
        result = await convert(track, DAY)
        assert 4 <= len(result["keyframes"]) <= 16
        assert result["difference"] <= close
        assert result["difference_year"] >= result["difference"]
        kinds = {k["anchor"]["type"] for k in result["keyframes"]}
        assert kinds == {"sun", "point"}
        (night,) = result["scenes"]
        assert night["look"]["entity_id"] == "scene.bedtime"
        assert night["transition"]["minutes"] == 6
        day[track], day["scenes"] = result["keyframes"], result["scenes"]
    own = switch.create_timeline_engine(PROFILE_SCHEMA({"timelines": [day]}))
    assert own.position(at_day(21, 40)).scene is None
    assert own.position(at_day(21, 50)).scene == "scene.bedtime"
    assert own.position(at_day(7, 0, DAY + datetime.timedelta(1))).scene is None
