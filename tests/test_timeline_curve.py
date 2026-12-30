"""A sun curve in a timeline does exactly what a profile without one does.

Two kinds of comparisons: the calculated values through the year, and all service
calls and light states during a day in which everything happens.
"""

import asyncio
import datetime
from copy import deepcopy
from zoneinfo import ZoneInfo

import pytest
import voluptuous as vol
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
    CONF_MAX_BRIGHTNESS,
    CONF_MAX_SUNSET_TIME,
    CONF_MIN_BRIGHTNESS,
    CONF_MIN_COLOR_TEMP,
    CONF_MIN_SUNSET_TIME,
    CONF_MULTI_LIGHT_INTERCEPT,
    CONF_PREFER_RGB_COLOR,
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
from homeassistant.components.adaptive_lighting.timeline import (
    MAX_BLEND_OUT,
    ease,
)
from homeassistant.components.adaptive_lighting.timeline_store import (
    CURVE_OPTIONS,
    PROFILE_SCHEMA,
    SHARED_OPTIONS,
    TIMELINE_STORE,
    TRACK_OPTIONS,
)
from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
)
from homeassistant.components.light import DOMAIN as LIGHT_DOMAIN
from homeassistant.const import (
    ATTR_ENTITY_ID,
    EVENT_CALL_SERVICE,
    EVENT_STATE_CHANGED,
)
from homeassistant.core import callback
from homeassistant.util import dt as dt_util

from .test_switch import (
    ENTITY_LIGHT_1,
    ENTITY_LIGHT_2,
    _setup_bedtime_scene,
    setup_lights_and_switch,
)
from .test_timeline import clock, keyframe, light, scene, timeline
from .test_timeline_switch import (
    client,  # noqa: F401
    ws,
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
        CONF_ADAPT_UNTIL_SLEEP: True,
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


def sun_look(**settings):
    return {"type": "sun", "settings": settings}


CURVE = timeline([keyframe("curve", clock(0), sun_look(), "fade")])


async def save(hass, switch, *timelines):
    await hass.data[TIMELINE_STORE].async_set(
        switch._config_entry.entry_id,
        PROFILE_SCHEMA({"timelines": list(timelines)}) if timelines else None,
    )
    await hass.async_block_till_done()


def both_ways(switch: AdaptiveSwitch, transition=0):
    """Settings and scene phase now, with and without the timeline."""
    engine = switch._timeline
    assert engine is not None
    result = []
    for use in (engine, None):
        switch._timeline = use
        settings = switch._get_settings(is_sleep=False, transition=transition)
        result.append(
            (
                {k: v for k, v in settings.items() if not k.startswith("timeline")},
                switch._sleep_mode_scene,
                switch._sleep_scene_controls_lights(transition),
                switch._scene_transition(),
            ),
        )
    switch._timeline = engine
    return result


@by_profile
@pytest.mark.parametrize("intensity", [100, 40])
async def test_same_values_through_the_year(hass, freezer, conf, intensity):
    """Including the days on which the clock changes."""
    await _setup_bedtime_scene(hass)
    switch, _ = await setup_lights_and_switch(hass, conf)
    await save(hass, switch, CURVE)
    switch._set_intensity(intensity)
    dates = [datetime.date(2026, 1, 3) + datetime.timedelta(23 * i) for i in range(16)]
    dates += [datetime.date(2026, 3, 8), datetime.date(2026, 11, 1)]
    for date in dates:
        midnight = dt_util.start_of_local_day(date)
        for minute in range(0, 25 * 60, 13):
            freezer.move_to(midnight + datetime.timedelta(minutes=minute, seconds=1))
            timeline_way, usual_way = both_ways(switch, minute % 3)
            assert timeline_way == usual_way, dt_util.now()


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
                await save(hass, switch, CURVE)
                assert switch.follows_timeline

            def cancel_timers():
                # They use the real clock; the frozen one is always far past them.
                for timer in list(manager.transition_timers.values()):
                    timer.cancel()
                manager.transition_timers.clear()

            cancel_timers()

            @callback
            def called(event):
                if event.data["domain"] in ("light", "scene", "script"):
                    log.append((now[0], "call", str(event.data)))

            @callback
            def changed(event):
                if event.data["entity_id"] in BOTH:
                    state = event.data["new_state"]
                    attributes = str({**state.attributes})
                    log.append((now[0], state.entity_id, state.state, attributes))

            hass.bus.async_listen(EVENT_CALL_SERVICE, called)
            hass.bus.async_listen(EVENT_STATE_CHANGED, changed)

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
                log.append(
                    (
                        now[0],
                        "state",
                        str(dict(manager.manual_control)),
                        switch._sleep_scene_active,
                        {
                            k: v
                            for k, v in switch.extra_state_attributes.items()
                            if k != "autoreset_time_remaining"
                            and not k.startswith("timeline")
                        },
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
async def test_same_calls_during_a_day(freezer, conf, date):
    """Every service call, light state and manual control at the same moment."""
    usual = await _day(freezer, conf, with_timeline=False, date=date)
    followed = await _day(freezer, conf, with_timeline=True, date=date)
    assert sum(entry[1] == "call" for entry in usual) > 100
    if CONF_SLEEP_MODE_SCENE in conf:
        assert any(entry[1] == "state" and entry[3] for entry in usual)
    for a, b in zip(usual, followed, strict=False):
        assert a == b
    assert len(usual) == len(followed)


# --- Changed settings and other keyframes


async def test_changed_settings_give_the_same_as_a_changed_profile(hass, freezer):
    """The options in the timeline mean the same as those of the profile."""
    conf = PROFILES["tanh, evening, limited sunset, scene after the ramp"]
    changes = {
        CONF_EVENING_BRIGHTNESS: 30,
        CONF_BRIGHTNESS_MODE: "linear",
        CONF_BRIGHTNESS_MODE_TIME_DARK: 600,
        CONF_MIN_SUNSET_TIME: "20:30:00",
        CONF_MAX_SUNSET_TIME: None,
        CONF_SLEEP_MODE_SCENE: "scene.other",
        CONF_SLEEP_MODE_SCENE_TRANSITION: 30,
    }
    await _setup_bedtime_scene(hass)
    switch, _ = await setup_lights_and_switch(hass, conf)
    curve = timeline([keyframe("curve", clock(0), sun_look(**changes))])
    options = switch.curve_options()
    assert options[CONF_EVENING_BRIGHTNESS] == 54
    await save(hass, switch, curve)
    assert switch.curve_options() == options  # The profile isn't changed.

    def values():
        found = []
        for minute in range(0, 24 * 60, 11):
            freezer.move_to(
                dt_util.start_of_local_day(datetime.date(2026, 5, 4))
                + datetime.timedelta(minutes=minute),
            )
            settings = switch._get_settings(is_sleep=False, transition=1)
            found.append(
                (
                    {k: v for k, v in settings.items() if "timeline" not in k},
                    switch._sleep_mode_scene,
                    switch._scene_transition(),
                ),
            )
        return found

    followed = values()
    await save(hass, switch)
    switch._set_changeable_settings(
        data={**changes, CONF_MAX_SUNSET_TIME: "None"},
        defaults=deepcopy(switch._current_settings),
    )
    assert followed == values()


DAY = datetime.date(2026, 6, 10)


def curve_engine(switch, *keyframes):
    profile = PROFILE_SCHEMA({"timelines": [timeline(list(keyframes))]})
    return switch.create_timeline_engine(profile)


@pytest.fixture
async def switch(hass, freezer):
    """A profile with an evening and a scene from the end of the ramp."""
    await hass.config.async_set_time_zone("Europe/London")
    freezer.move_to(at(12))
    hass.config.latitude, hass.config.longitude = 51.5, 0.0
    await _setup_bedtime_scene(hass)
    conf = PROFILES["tanh, evening, limited sunset, scene after the ramp"]
    return (await setup_lights_and_switch(hass, conf))[0]


def at(hour, minute=0, date=DAY):
    return dt_util.start_of_local_day(date) + datetime.timedelta(
        hours=hour,
        minutes=minute,
    )


def curve_value(switch, moment):
    values = switch._sun_light_settings.brightness_and_color(moment, is_sleep=False)
    return values["brightness_pct"], values["color_temp_kelvin"]


async def test_own_keyframes_for_part_of_the_day(switch):
    """The curve until a keyframe, and again from the next curve."""
    engine = curve_engine(
        switch,
        keyframe("curve", clock(0), sun_look(), "fade"),
        keyframe("desk", clock(600), light(30, 3000), "fade", 10),
        keyframe("back", clock(900), sun_look(), "fade", 20),
    )
    for hour, minute in ((6, 0), (9, 49), (15, 0), (18, 0), (21, 40)):
        position = engine.position(at(hour, minute))
        assert position.curve == ({}, {})
        value = position.value()
        assert (value.brightness, value.kelvin) == curve_value(switch, position.moment)
    # Halfway a fade, half of the curve at that moment.
    before = curve_value(switch, at(9, 55))[0]
    assert engine.position(at(9, 55)).curve is None
    assert engine.position(at(9, 55)).value().brightness == pytest.approx(
        (before + 30) / 2,
    )
    assert engine.position(at(12)).value().brightness == 30
    after = curve_value(switch, at(14, 50))[0]
    assert engine.position(at(14, 50)).value().brightness == pytest.approx(
        (30 + after) / 2,
    )
    assert engine.position(at(23)).scene == "scene.bedtime"
    # The curve that goes on at midnight is not a moment to do something.
    assert engine.next_boundary(at(16)) == at(9, 50, DAY + datetime.timedelta(1))


async def test_blend_out_of_the_curve_is_limited(switch):
    """Else the curve would never be followed."""
    engine = curve_engine(
        switch,
        keyframe("curve", clock(0), sun_look(), "fade"),
        keyframe("a", clock(720), light(10)),
    )
    start = at(12) - datetime.timedelta(minutes=MAX_BLEND_OUT)
    assert engine.position(start - datetime.timedelta(minutes=1)).curve == ({}, {})
    assert engine.position(start).value().brightness == curve_value(switch, start)[0]
    assert engine.position(at(11, 59)).value().brightness < 14
    # Back at midnight: the scene owns the lights then, so it starts at once.
    assert engine.position(at(23, 59)).scene is None
    assert engine.position(at(23, 59)).value().brightness == 10
    next_day = DAY + datetime.timedelta(1)
    assert engine.position(at(0, 0, next_day)).scene == "scene.bedtime"


async def test_out_of_the_scene_of_the_curve(switch):
    """A keyframe during the scene phase starts from what the scene shows."""
    engine = curve_engine(
        switch,
        keyframe("curve", clock(0), sun_look(), "fade"),
        keyframe("a", clock(180), light(50), "fade", 10),
    )
    assert engine.position(at(2, 49)).scene == "scene.bedtime"
    position = engine.position(at(2, 50))
    assert position.scene is None
    assert position.value(ENTITY_LIGHT_1).brightness < 50


async def test_only_the_curve_schedules_nothing(hass, freezer, switch):
    """No extra updates of the lights next to the usual interval."""
    engine = curve_engine(switch, keyframe("curve", clock(0), sun_look(), "fade"))
    assert engine.next_boundary(at(12)) is None
    auto = keyframe("curve", clock(0), sun_look(), "fade", auto_on=True)
    assert curve_engine(switch, auto).next_boundary(at(12)) == at(24)


async def _go(hass, freezer, hour, minute=0, date=DAY):
    freezer.move_to(at(hour, minute, date) + datetime.timedelta(seconds=1))
    async_fire_time_changed(hass)
    # Interval updates run in a background task; the check of the scene does too
    # and waits for minutes, so don't wait for all of them.
    for _ in range(10):
        await asyncio.sleep(0)
        await hass.async_block_till_done()


async def test_lights_between_the_curve_and_keyframes(hass, freezer, switch):
    """From the scene of the curve to a keyframe and back; manual stays manual."""
    freezer.move_to(at(20))
    day = timeline(
        [
            keyframe("curve", clock(0), sun_look(), "fade"),
            keyframe("late", clock(23 * 60), light(5), "fade", 0),
        ],
    )
    await save(hass, switch, day)
    for entity_id in BOTH:
        await hass.services.async_call(
            LIGHT_DOMAIN,
            SERVICE_TURN_ON,
            {ATTR_ENTITY_ID: entity_id},
            blocking=True,
        )

    def shown():
        return [hass.states.get(e).attributes.get(ATTR_BRIGHTNESS) for e in BOTH]

    await _go(hass, freezer, 22, 35)
    assert switch._sleep_scene_active
    assert shown() == [10, 20]
    await hass.services.async_call(
        LIGHT_DOMAIN,
        SERVICE_TURN_ON,
        {ATTR_ENTITY_ID: ENTITY_LIGHT_2, ATTR_BRIGHTNESS: 200},
        blocking=True,
    )
    await hass.async_block_till_done()
    await _go(hass, freezer, 23)
    assert not switch._sleep_scene_active
    assert shown() == [13, 200]
    next_day = DAY + datetime.timedelta(1)
    await _go(hass, freezer, 0, 0, next_day)
    assert switch._sleep_scene_active
    assert shown() == [10, 200]
    # At sunrise the curve takes all lights back, as without a timeline.
    await _go(hass, freezer, 6, 30, next_day)
    assert not switch._sleep_scene_active
    assert shown()[0] == shown()[1] > 200


# --- The editor's commands


async def test_new_timeline_is_the_curve(hass, freezer, client):  # noqa: F811
    """One keyframe that follows the settings of the profile."""
    switch, _ = await setup_lights_and_switch(hass, PROFILES["linear"])
    entry_id = switch._config_entry.entry_id
    created = (await ws(client, "import", entry_id=entry_id))["result"]
    day = created["timelines"][0]
    for track in ("brightness", "color"):
        (kf,) = day[track]
        assert kf["look"] == {"type": "sun", "settings": {}}
    assert day["scenes"] == []
    assert (await ws(client, "save", entry_id=entry_id, profile=created))["success"]
    (item,) = (await ws(client, "list"))["result"]["profiles"]
    assert set(item["curve"]) == set(CURVE_OPTIONS)
    assert item["curve"][CONF_BRIGHTNESS_MODE] == "linear"
    assert item["curve"][CONF_BRIGHTNESS_MODE_TIME_DARK] == 1800
    assert item["curve"][CONF_MIN_SUNSET_TIME] is None
    # Everything the list gives is a valid setting.
    options = item["curve"]
    day["sun"] = {k: options[k] for k in SHARED_OPTIONS}
    for track in ("brightness", "color"):
        settings = {k: options[k] for k in TRACK_OPTIONS[track]}
        day[track][0]["look"]["settings"] = settings
    result = await ws(client, "save", entry_id=entry_id, profile=created)
    assert result["result"] == created


async def moments(client, switch, look, date=DAY, track="brightness"):  # noqa: F811
    day = timeline([keyframe("curve", clock(0), look, "fade")])
    result = await ws(
        client,
        "evaluate",
        entry_id=switch._config_entry.entry_id,
        profile={"timelines": [day]},
        timeline_id="daily",
        date=date.isoformat(),
    )
    assert result["success"], result
    return {m["kind"]: m for m in result["result"]["tracks"][track]["moments"]}


async def test_moments_of_the_curve(hass, freezer, client, switch):  # noqa: F811
    """They say which setting decides about them, and move with it."""
    freezer.move_to(at(12))
    winter = datetime.date(2026, 12, 10)
    found = await moments(client, switch, sun_look(), winter)
    assert list(found) == [
        "sunrise",
        "bright",
        "evening",
        "evening_full",
        "dimming",
        "sunset",
        "scene",
    ]
    assert found["sunset"]["minute"] == 21 * 60
    assert found["sunset"]["option"] == CONF_MIN_SUNSET_TIME
    assert found["scene"]["minute"] == 21 * 60 + 30
    warm = await moments(client, switch, sun_look(), winter, "color")
    assert list(warm) == [
        "sunrise",
        "noon",
        "evening",
        "evening_full",
        "sunset",
        "scene",
    ]
    assert warm["scene"]["option"] is None  # The brightness decides about it.
    assert warm["noon"]["option"] is None
    for track, items in (("brightness", found), ("color", warm)):
        for kind, moment in items.items():
            if (value := moment["value"]) is None:
                continue
            if isinstance(value, str):
                hour, minute, _ = value.split(":")
                value = f"{hour}:{int(minute) + 10}:00"
            else:
                value += 10 * moment["step"]
            look = sun_look(**{moment["option"]: value})
            moved = await moments(client, switch, look, winter, track)
            assert moved[kind]["minute"] == pytest.approx(
                moment["minute"] + 10,
                abs=0.2,
            )
    assert {kind: m["level"] for kind, m in found.items()} == {
        "sunrise": None,
        "bright": CONF_MAX_BRIGHTNESS,
        "evening": CONF_MAX_BRIGHTNESS,
        "evening_full": CONF_EVENING_BRIGHTNESS,
        "dimming": CONF_EVENING_BRIGHTNESS,  # It has been evening for hours.
        "sunset": None,
        "scene": None,
    }
    # Not what an own keyframe hides, nor what the track doesn't have.
    look = sun_look(evening_brightness=0, sleep_mode_scene=None)
    found = await moments(client, switch, look, winter)
    assert "evening" not in found
    assert "scene" not in found
    assert "dimmed" in found
    assert "evening" in await moments(client, switch, look, winter, "color")


@pytest.mark.parametrize(
    "settings",
    [
        # The sun would set before noon.
        {
            CONF_MIN_SUNSET_TIME: None,
            CONF_MAX_SUNSET_TIME: None,
            CONF_SUNSET_OFFSET: -10 * 3600,
        },
        {CONF_MIN_BRIGHTNESS: 90, CONF_MAX_BRIGHTNESS: 40},
        {CONF_BRIGHTNESS_MODE: "cubic"},
        {CONF_MAX_BRIGHTNESS: 0},
        {CONF_SLEEP_MODE_SCENE: "light.x"},
        {CONF_PREFER_RGB_COLOR: True},  # Not a setting of the curve.
    ],
)
async def test_impossible_settings_are_refused(
    hass,
    client,  # noqa: F811
    switch,
    settings,
):
    entry_id = switch._config_entry.entry_id
    day = timeline([keyframe("curve", clock(0), sun_look(**settings), "fade")])
    result = await ws(client, "save", entry_id=entry_id, profile={"timelines": [day]})
    assert result["error"]["code"] == "invalid_format"
    assert not switch.follows_timeline


async def test_preview_of_the_curve(hass, freezer, client, switch):  # noqa: F811
    freezer.move_to(at(12))
    entry_id = switch._config_entry.entry_id
    await ws(client, "preview", entry_id=entry_id)
    draft = {
        "entry_id": entry_id,
        "profile": {"timelines": [CURVE]},
        "timeline_id": "daily",
        "date": DAY.isoformat(),
    }
    shown = await ws(client, "preview_show", minute=21 * 60 + 30, **draft)
    assert shown["result"] == {"shown": "light"}
    await hass.async_block_till_done()
    brightness = hass.states.get(ENTITY_LIGHT_1).attributes[ATTR_BRIGHTNESS]
    expected = curve_value(switch, at(21, 30))[0]
    assert brightness == pytest.approx(expected * 2.55, abs=1)
    shown = await ws(client, "preview_show", minute=23 * 60, **draft)
    assert shown["result"] == {"shown": "scene"}


def test_tanh_pace():
    """The shape of `brightness_mode: tanh`, from exactly 0 to exactly 1."""
    assert ease(0, "tanh") == 0
    assert ease(1, "tanh") == 1
    assert ease(0.5, "tanh") == pytest.approx(0.5)
    assert ease(0.25, "tanh") < 0.2
    assert ease(0.25, "tanh") == pytest.approx(1 - ease(0.75, "tanh"))


def test_curve_needs_a_keyframe_of_its_own():
    """A stored timeline without the new parts is still valid and the same."""
    old = {"timelines": [timeline([keyframe("s", clock(9), scene("scene.x"))])]}
    assert PROFILE_SCHEMA(old)["timelines"][0]["scenes"][0]["look"] == scene(
        "scene.x",
    )
    with pytest.raises(vol.Invalid):
        PROFILE_SCHEMA(
            {"timelines": [timeline([keyframe("s", clock(9), {"type": "moon"})])]},
        )
