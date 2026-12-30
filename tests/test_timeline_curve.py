"""A new timeline does exactly what the profile did without one.

Two kinds of comparisons: the calculated values through the year, and all service
calls and light states during a day in which everything happens.
"""

import datetime
from copy import deepcopy
from zoneinfo import ZoneInfo

import pytest
from homeassistant.components.adaptive_lighting import color_and_brightness
from homeassistant.components.adaptive_lighting.const import (
    ATTR_ADAPTIVE_LIGHTING_MANAGER,
    CONF_ADAPT_UNTIL_SLEEP,
    CONF_AUTORESET_CONTROL,
    CONF_BRIGHTNESS_MODE,
    CONF_BRIGHTNESS_MODE_TIME_DARK,
    CONF_BRIGHTNESS_MODE_TIME_LIGHT,
    CONF_COLOR_TEMP_MODE,
    CONF_DETECT_NON_HA_CHANGES,
    CONF_EVENING_BRIGHTNESS,
    CONF_EVENING_COLOR_TEMP,
    CONF_EVENING_DURATION,
    CONF_EVENING_OFFSET,
    CONF_INITIAL_TRANSITION,
    CONF_INTERCEPT,
    CONF_MAX_SUNSET_TIME,
    CONF_MIN_COLOR_TEMP,
    CONF_MIN_SUNSET_TIME,
    CONF_MULTI_LIGHT_INTERCEPT,
    CONF_SLEEP_MODE_SCENE,
    CONF_SLEEP_MODE_SCENE_TRANSITION,
    CONF_SLEEP_RGB_OR_COLOR_TEMP,
    CONF_SLEEP_TRANSITION,
    CONF_SUNRISE_TIME,
    CONF_SUNSET_OFFSET,
    CONF_SUNSET_TIME,
    CONF_TRANSITION,
    CONF_TRANSITION_UNTIL_SLEEP_AFTER_RAMP,
    DOMAIN,
    SERVICE_APPLY,
    SERVICE_SET_MANUAL_CONTROL,
)
from homeassistant.components.adaptive_lighting.switch import AdaptiveSwitch
from homeassistant.components.adaptive_lighting.timeline_convert import (
    _earlier_points,
)
from homeassistant.components.adaptive_lighting.timeline_store import (
    PROFILE_SCHEMA,
    TIMELINE_STORE,
    async_get_timeline_store,
)
from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
)
from homeassistant.components.light import DOMAIN as LIGHT_DOMAIN
from homeassistant.const import (
    EVENT_CALL_SERVICE,
)
from homeassistant.core import callback
from homeassistant.util import dt as dt_util

from .test_switch import (
    ENTITY_LIGHT_1,
    ENTITY_LIGHT_2,
    _setup_bedtime_scene,
    setup_lights_and_switch,
)

try:
    from pytest_homeassistant.common import (
        async_fire_time_changed,
        async_test_home_assistant,
    )
except ImportError:
    from tests.common import async_fire_time_changed, async_test_home_assistant

BOTH = [ENTITY_LIGHT_1, ENTITY_LIGHT_2]
# The test fixture has fixed sun times; use the real sun, as most profiles do.
SUN = {CONF_SUNRISE_TIME: "None", CONF_SUNSET_TIME: "None"}
SCENE = {
    CONF_ADAPT_UNTIL_SLEEP: True,
    CONF_SLEEP_MODE_SCENE: "scene.bedtime",
    CONF_SLEEP_MODE_SCENE_TRANSITION: 360,
}
EVENING = {
    CONF_EVENING_BRIGHTNESS: 54,
    CONF_EVENING_COLOR_TEMP: 2700,
    CONF_EVENING_OFFSET: -1800,
    CONF_EVENING_DURATION: 1800,
}
RAMP = {CONF_BRIGHTNESS_MODE_TIME_DARK: 1800, CONF_BRIGHTNESS_MODE_TIME_LIGHT: 1800}
PROFILES = {
    "default, evening": {**SUN, **EVENING, CONF_COLOR_TEMP_MODE: "linear"},
    "toward sleep after color ramp": {
        **SUN,
        CONF_ADAPT_UNTIL_SLEEP: True,
        CONF_COLOR_TEMP_MODE: "tanh",
    },
    "toward sleep after ramp": {
        **SUN,
        CONF_ADAPT_UNTIL_SLEEP: True,
        CONF_TRANSITION_UNTIL_SLEEP_AFTER_RAMP: True,
    },
    "default": SUN,
    "default, fixed times": {},
    "default, toward sleep": {**SUN, CONF_ADAPT_UNTIL_SLEEP: True},
    "default, toward sleep in rgb": {
        **SUN,
        CONF_ADAPT_UNTIL_SLEEP: True,
        CONF_SLEEP_RGB_OR_COLOR_TEMP: "rgb_color",
    },
    "default, scene at sunset": {**SUN, **SCENE},
    "linear": {**SUN, **RAMP, CONF_BRIGHTNESS_MODE: "linear"},
    "linear, evening, script": {
        **SUN,
        **RAMP,
        **SCENE,
        **EVENING,
        CONF_BRIGHTNESS_MODE: "linear",
        CONF_SLEEP_MODE_SCENE: "script.night",
        CONF_SUNSET_OFFSET: -1200,
    },
    "tanh, color ramp": {
        **SUN,
        **RAMP,
        CONF_BRIGHTNESS_MODE: "tanh",
        CONF_COLOR_TEMP_MODE: "tanh",
    },
    "tanh, evening, limited sunset, scene after the ramp": {
        **SUN,
        **RAMP,
        **SCENE,
        **EVENING,
        CONF_BRIGHTNESS_MODE: "tanh",
        CONF_MIN_SUNSET_TIME: datetime.time(21),
        CONF_MAX_SUNSET_TIME: datetime.time(22),
        CONF_TRANSITION_UNTIL_SLEEP_AFTER_RAMP: True,
    },
}
by_profile = pytest.mark.parametrize("conf", PROFILES.values(), ids=PROFILES)


@pytest.fixture(autouse=True)
def one_clock(monkeypatch):
    """Let the sun-based settings follow the frozen time, like the timeline."""
    monkeypatch.setattr(
        color_and_brightness,
        "utcnow",
        lambda: dt_util.utcnow(),  # noqa: PLW0108
    )


def as_points(switch):
    """Get the timeline that the editor creates."""
    everyday = {"id": "daily", "name": "Every day", "days": list(range(7))}
    return {**everyday, **switch.points()}


async def save(hass, switch, *timelines):
    await hass.data[TIMELINE_STORE].async_set(
        switch._config_entry.entry_id,
        PROFILE_SCHEMA({"timelines": list(timelines)}) if timelines else None,
    )
    await hass.async_block_till_done()


def both_ways(switch: AdaptiveSwitch, transition=0):
    """Get the settings now, with and without the timeline."""
    engine = switch._timeline
    assert engine is not None
    result = []
    for use in (engine, None):
        switch._timeline, switch._timeline_position = use, None
        result.append(switch._get_settings(is_sleep=False, transition=transition))
    switch._timeline = engine
    return result


def assert_same(points, usual, scene):
    """Compare settings; less than a light can show may differ."""
    in_scene = usual["in_sleep_transition"] and scene is not None
    assert points["timeline_scene"] == (scene if in_scene else None)
    if in_scene:
        return
    assert points["force_rgb_color"] == usual["force_rgb_color"]
    assert points["brightness_pct"] == pytest.approx(usual["brightness_pct"], abs=0.02)
    if not points["force_rgb_color"]:
        kelvin = pytest.approx(usual["color_temp_kelvin"], abs=5)
        assert points["color_temp_kelvin"] == kelvin
    assert points["rgb_color"] == pytest.approx(usual["rgb_color"], abs=1)


@by_profile
@pytest.mark.parametrize("intensity", [100, 40])
async def test_same_values_through_the_year(hass, freezer, conf, intensity):
    """Including the days on which the clock changes."""
    await _setup_bedtime_scene(hass)
    switch, _ = await setup_lights_and_switch(hass, conf)
    await save(hass, switch, as_points(switch))
    switch._set_intensity(intensity)
    scene = conf.get(CONF_SLEEP_MODE_SCENE)
    dates = [datetime.date(2026, 1, 3) + datetime.timedelta(23 * i) for i in range(16)]
    dates += [datetime.date(2026, 3, 8), datetime.date(2026, 11, 1)]
    for date in dates:
        midnight = dt_util.start_of_local_day(date)
        for minute in range(0, 25 * 60, 13):
            freezer.move_to(midnight + datetime.timedelta(minutes=minute, seconds=1))
            points, usual = both_ways(switch, minute % 3)
            try:
                assert_same(points, usual, scene)
            except AssertionError as err:
                raise AssertionError(dt_util.now()) from err


async def _day(freezer, conf, *, with_timeline, date):
    """Record what happens to the lights during a day with a bit of everything."""
    log = []
    now = [None]
    async with async_test_home_assistant() as hass:
        try:
            await hass.config.async_set_time_zone("Europe/London")
            hass.config.latitude, hass.config.longitude = 51.5, 0.0
            tz = ZoneInfo("Europe/London")
            freezer.move_to(datetime.datetime.combine(date, datetime.time(5), tz))
            await _setup_bedtime_scene(hass)
            hass.services.async_register("script", SERVICE_TURN_ON, lambda _: None)
            switch, _ = await setup_lights_and_switch(
                hass,
                {
                    CONF_INTERCEPT: True,
                    CONF_MULTI_LIGHT_INTERCEPT: True,
                    CONF_AUTORESET_CONTROL: 7200,
                    CONF_DETECT_NON_HA_CHANGES: False,
                    CONF_TRANSITION: 2,
                    CONF_INITIAL_TRANSITION: 1,
                    CONF_SLEEP_TRANSITION: 0,
                    CONF_MIN_COLOR_TEMP: 2200,
                    **conf,
                },
            )
            manager = hass.data[DOMAIN][ATTR_ADAPTIVE_LIGHTING_MANAGER]
            if with_timeline:
                await save(hass, switch, as_points(switch))
                assert switch.follows_timeline

            def cancel_timers():
                # They use the real clock; the frozen one is always far past them.
                for timer in list(manager.transition_timers.values()):
                    timer.cancel()
                manager.transition_timers.clear()

            cancel_timers()

            @callback
            def called(event):
                if event.data["domain"] in ("scene", "script"):
                    log.append((now[0], "scene", str(event.data)))

            hass.bus.async_listen(EVENT_CALL_SERVICE, called)

            async def service(domain, name, **data):
                log.append((now[0], "do", name))
                await hass.services.async_call(domain, name, data, blocking=True)
                await hass.async_block_till_done()

            async def manual(on, *lights):
                await service(
                    DOMAIN,
                    SERVICE_SET_MANUAL_CONTROL,
                    entity_id=switch.entity_id,
                    lights=list(lights),
                    manual_control=on,
                )

            async def sleep(name):
                await service(
                    "switch",
                    name,
                    entity_id=switch.sleep_mode_switch.entity_id,
                )

            async def autoreset():
                timer = manager.auto_reset_manual_control_timers.get(ENTITY_LIGHT_2)
                assert timer is not None
                await timer.callback()
                await hass.async_block_till_done()

            def on(*lights, **data):
                return lambda: service(
                    LIGHT_DOMAIN,
                    SERVICE_TURN_ON,
                    entity_id=list(lights),
                    **data,
                )

            def off(*lights):
                return lambda: service(
                    LIGHT_DOMAIN,
                    SERVICE_TURN_OFF,
                    entity_id=list(lights),
                )

            def apply():
                return service(
                    DOMAIN,
                    SERVICE_APPLY,
                    entity_id=switch.entity_id,
                    lights=BOTH,
                )

            def dial(value):
                return lambda: switch.async_set_intensity(value, adapt=True)

            events = {
                (0, 5, 30): on(*BOTH),
                (0, 9, 0): off(ENTITY_LIGHT_1),
                (0, 9, 10): on(ENTITY_LIGHT_1),
                (0, 10, 0): off(*BOTH),
                (0, 10, 10): on(*BOTH),
                (0, 12, 0): on(ENTITY_LIGHT_2, brightness=200),
                (0, 13, 0): lambda: manual(False, ENTITY_LIGHT_2),
                (0, 14, 0): on(ENTITY_LIGHT_2, brightness=222),
                (0, 14, 30): autoreset,
                (0, 15, 0): dial(60),
                (0, 15, 30): dial(100),
                (0, 16, 0): apply,
                (0, 16, 30): lambda: sleep(SERVICE_TURN_ON),
                (0, 16, 50): lambda: sleep(SERVICE_TURN_OFF),
                (0, 17, 40): on(ENTITY_LIGHT_2, brightness=180),
                (0, 22, 50): lambda: manual(False, ENTITY_LIGHT_2),
                (0, 23, 0): off(ENTITY_LIGHT_1),
                (0, 23, 10): on(ENTITY_LIGHT_1),
                (0, 23, 20): apply,
                (0, 23, 30): lambda: sleep(SERVICE_TURN_ON),
                (0, 23, 40): on(ENTITY_LIGHT_1),
                (0, 23, 50): lambda: sleep(SERVICE_TURN_OFF),
                (1, 0, 0): on(ENTITY_LIGHT_2, brightness=170),
                (1, 0, 10): autoreset,
                (1, 1, 10): off(*BOTH),
                (1, 3, 0): on(*BOTH),
                (1, 3, 30): on(ENTITY_LIGHT_1, brightness=160),
            }
            start = datetime.datetime.combine(date, datetime.time(5), tz)
            start = start.astimezone(datetime.UTC)
            local_events = {
                datetime.datetime.combine(
                    date + datetime.timedelta(day),
                    datetime.time(hour, minute),
                    tz,
                ).astimezone(datetime.UTC): action
                for (day, hour, minute), action in events.items()
            }
            for step in range(29 * 60 // 5):
                moment = start + datetime.timedelta(minutes=5 * step)
                # Just past the moment, so that also a stray timer would show.
                now[0] = str(moment.astimezone(tz))
                freezer.move_to(moment + datetime.timedelta(seconds=1))
                async_fire_time_changed(hass)
                await hass.async_block_till_done()
                cancel_timers()
                if (action := local_events.pop(moment, None)) is not None:
                    await action()
                    cancel_timers()
                shown = [hass.states.get(light) for light in BOTH]
                log.append(
                    (
                        now[0],
                        "state",
                        dict(manager.manual_control),
                        switch._sleep_scene_active,
                        [state.state for state in shown],
                        [state.attributes.get(ATTR_BRIGHTNESS) for state in shown],
                        [state.attributes.get("rgb_color") for state in shown],
                    ),
                )
            assert not local_events
        finally:
            manager = hass.data.get(DOMAIN, {}).get(ATTR_ADAPTIVE_LIGHTING_MANAGER)
            if manager is not None:
                for timer in list(manager.auto_reset_manual_control_timers.values()):
                    timer.cancel()
                for task in manager.adaptation_tasks:
                    task.cancel()
            switch._cancel_scene_verify()
            await hass.async_stop(force=True)
    return log


@by_profile
@pytest.mark.parametrize(
    "date",
    [datetime.date(2026, 6, 10), datetime.date(2026, 3, 28)],
    ids=["summer", "clock change"],
)
async def test_same_lights_during_a_day(freezer, conf, date):
    """The lights, their manual control and the scenes, at every moment.

    With a timeline the lights are updated more often while something changes, so
    the commands to the lights themselves are not the same.
    """
    usual = await _day(freezer, conf, with_timeline=False, date=date)
    followed = await _day(freezer, conf, with_timeline=True, date=date)
    if CONF_SLEEP_MODE_SCENE in conf:
        assert any(entry[1] == "state" and entry[3] for entry in usual)
    assert len(usual) == len(followed)
    for index, (a, b) in enumerate(zip(usual, followed, strict=True)):
        assert a[:4] == b[:4]
        if a[1] != "state" or _same_state(a, b):
            continue
        # A scene of a timeline starts on time, not at the next interval.
        later = next(entry for entry in usual[index + 1 :] if entry[1] == "state")
        assert a[3], (a, b)
        assert _same_state(later, b), (a, b)


def _same_state(a, b):
    return a[4] == b[4] and all(
        x == pytest.approx(y, abs=1)
        for x, y in zip([*a[5], *a[6]], [*b[5], *b[6]], strict=True)
    )


# --- The points are where the line changes direction


@by_profile
async def test_every_bend_has_a_point(hass, conf):
    """Compare the slope of the line before and after each minute."""
    await _setup_bedtime_scene(hass)
    switch, _ = await setup_lights_and_switch(hass, conf)
    timeline = as_points(switch)
    engine = switch.create_timeline_engine(PROFILE_SCHEMA({"timelines": [timeline]}))
    settings = switch._sun_light_settings
    ranges = {
        "brightness": settings.max_brightness - settings.min_brightness,
        "color": settings.max_color_temp - settings.min_color_temp,
    }
    for week in range(0, 52, 3):
        date = datetime.date(2026, 1, 7) + datetime.timedelta(weeks=week)
        start = dt_util.start_of_local_day(date).timestamp()
        for track, value_range in ranges.items():
            points = [stop.at for stop in engine.stops(track, date)]
            line = [engine.track_value(track, start + 120 * i) for i in range(721)]
            if not all(isinstance(value, float) for value in line):
                continue  # Toward an RGB color.
            for i in range(1, 720):
                bend = (line[i + 1] - 2 * line[i] + line[i - 1]) / value_range
                if abs(bend) < 0.012:  # Smooth lines bend at most this much.
                    continue
                away = min(abs(at - start - 120 * i) for at in points)
                assert away <= 240, (track, str(date), 2 * i, bend)


# --- Timelines of earlier versions


def old_keyframe(kf_id, anchor, look, kind="fade", minutes=0):
    return {
        "id": kf_id,
        "name": "",
        "anchor": anchor,
        "transition": {"type": kind, "minutes": minutes, "easing": "linear"},
        "look": look,
        "auto_on": False,
    }


def sun_curve(**settings):
    look = {"type": "sun", "settings": settings}
    return old_keyframe("curve", {"type": "clock", "minute": 0}, look)


def old_file(key, entry_id, timeline):
    everyday = {"id": "old", "name": "Old", "days": list(range(7))}
    profile = {"selection": "Old", "timelines": [everyday | timeline]}
    data = {"profiles": {entry_id: profile}}
    return {"version": 1, "minor_version": 1, "key": key, "data": data}


async def convert(hass, hass_storage, key, timeline, conf=None):
    """Load a profile with a timeline that an earlier version has stored."""
    await _setup_bedtime_scene(hass)
    switch, _ = await setup_lights_and_switch(hass, conf or {**SUN, **SCENE})
    entry_id = switch._config_entry.entry_id
    stored = old_file(key, entry_id, timeline)
    hass_storage[key] = stored | {"data": deepcopy(stored["data"])}
    hass.data.pop(TIMELINE_STORE)
    await async_get_timeline_store(hass)
    assert await hass.config_entries.async_reload(entry_id)
    await hass.async_block_till_done()
    # An earlier version still finds its own file.
    assert hass_storage[key]["data"] == stored["data"]
    (switch,) = [
        s for s in hass.data[DOMAIN][entry_id].values() if hasattr(s, "points")
    ]
    return switch, hass.data[TIMELINE_STORE].get(entry_id)


@pytest.mark.parametrize(
    ("key", "timeline"),
    [
        (
            "adaptive_lighting.timeline_tracks",
            {
                "sun": {},
                "brightness": [sun_curve()],
                "color": [sun_curve()],
                "scenes": [],
            },
        ),
        ("adaptive_lighting.timelines", {"keyframes": [sun_curve()]}),
    ],
)
async def test_old_sun_curve_becomes_the_same_points(hass, hass_storage, key, timeline):
    switch, profile = await convert(hass, hass_storage, key, timeline)
    assert switch.follows_timeline
    assert profile["selection"] == "Old"
    (day,) = profile["timelines"]
    new = PROFILE_SCHEMA({"timelines": [as_points(switch)]})["timelines"][0]
    for track in ("brightness", "color", "scenes"):
        assert day[track] == new[track]
    saved = hass_storage["adaptive_lighting.timeline_lines"]["data"]["profiles"]
    assert list(saved.values()) == [profile]


def old_point(point_id, minute, value, minutes=None, origin=None, **line):
    return {
        "id": point_id,
        "name": point_id.capitalize(),
        "anchor": {"type": "clock", "minute": minute},
        "value": value,
        "lights": {},
        "line": {"shape": "linear", "minutes": minutes, "from": origin, **line},
        "auto_on": point_id == "auto",
    }


async def test_old_lines_get_a_point_for_their_start(hass, hass_storage):
    _, profile = await convert(
        hass,
        hass_storage,
        "adaptive_lighting.timeline_points",
        {
            "brightness": [
                old_point("day", 480, 100),
                old_point("auto", 960, 50, 30),
                old_point("night", 1260, 10, 60, "day", shape="smooth"),
            ],
            "color": [old_point("white", 0, {"kelvin": 3000})],
            "scenes": [],
        },
    )
    (day,) = profile["timelines"]
    found = [
        (p["id"], p["anchor"]["minute"], p["value"], p["auto_on"])
        for p in day["brightness"]
    ]
    assert found == [
        ("day", 480, 100, False),
        ("auto_starts", 930, None, True),
        ("auto", 960, 50, False),
        ("night_starts", 1170, None, False),
        ("night", 1290, 10, False),
    ]
    assert day["brightness"][1]["name"] == "Auto starts"


async def test_unchanged_points_become_the_new_points(hass, hass_storage):
    """Those of the version that let lines start between two points."""
    conf = PROFILES["tanh, evening, limited sunset, scene after the ramp"]
    await _setup_bedtime_scene(hass)
    switch, _ = await setup_lights_and_switch(hass, conf)
    earlier = _earlier_points(
        switch._sun_light_settings,
        switch._configured_sleep_mode_scene,
        switch._sleep_mode_scene_transition,
        switch._sun_times(),
        dt_util.now().year,
    )
    night = next(p for p in earlier["brightness"] if p["id"] == "night")
    assert night["line"]["from"] == "morning"
    earlier["color"][0]["value"] = {"kelvin": 2345}  # This one was changed.
    old = {
        "selection": "Automatic",
        "timelines": [{"id": "d", "name": "D", "days": list(range(7)), **earlier}],
    }
    key = "adaptive_lighting.timeline_points"
    entry_id = switch._config_entry.entry_id
    data = {"profiles": {entry_id: old}}
    hass_storage[key] = {"version": 1, "minor_version": 1, "key": key, "data": data}
    hass.data.pop(TIMELINE_STORE)
    store = await async_get_timeline_store(hass)
    await switch._convert_old_timeline()
    (day,) = store.get(entry_id)["timelines"]
    new = PROFILE_SCHEMA({"timelines": [as_points(switch)]})["timelines"][0]
    assert day["brightness"] == new["brightness"]
    assert day["scenes"] == new["scenes"]
    assert day["color"][0]["value"] == {"kelvin": 2345}
    assert day["color"] != new["color"]


async def test_old_keyframes_become_points(hass, hass_storage):
    lights = {ENTITY_LIGHT_2: {"brightness": 60, "color": {"rgb": [255, 0, 0]}}}
    look = {"type": "light", "brightness": 20, "color": {"kelvin": 3000}}
    night = {"type": "scene", "entity_id": "scene.bedtime"}
    _, profile = await convert(
        hass,
        hass_storage,
        "adaptive_lighting.timelines",
        {
            "keyframes": [
                old_keyframe(
                    "a",
                    {"type": "clock", "minute": 600},
                    look | {"lights": lights},
                ),
                old_keyframe("s", {"type": "clock", "minute": 1300}, night, minutes=6),
            ],
        },
    )
    (day,) = profile["timelines"]
    (start, brightness), (_, color), (scene,) = (
        day[key] for key in ("brightness", "color", "scenes")
    )
    assert start["value"] is None
    assert (brightness["value"], brightness["lights"]) == (20, {ENTITY_LIGHT_2: 60})
    assert color["lights"] == {ENTITY_LIGHT_2: {"rgb": [255, 0, 0]}}
    assert scene["anchor"]["minute"] == 1294  # It started before its time.
    assert (scene["transition"], scene["end"]) == (6, None)


async def test_changed_settings_of_an_old_curve_are_kept(hass, hass_storage):
    curve = sun_curve(max_brightness=70, sleep_mode_scene=None)
    _, profile = await convert(
        hass,
        hass_storage,
        "adaptive_lighting.timelines",
        {"keyframes": [curve]},
    )
    (day,) = profile["timelines"]
    assert max(point["value"] or 0 for point in day["brightness"]) == 70
    assert day["scenes"] == []


async def test_nonsense_is_not_converted(hass, hass_storage, caplog):
    """The profile then works as without a timeline."""
    switch, profile = await convert(
        hass,
        hass_storage,
        "adaptive_lighting.timelines",
        {"keyframes": [{"look": 1}]},
    )
    assert profile is None
    assert not switch.follows_timeline
    assert "can't be converted" in caplog.text
