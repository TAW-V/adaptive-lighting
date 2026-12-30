"""Tests for profiles that follow a timeline, and the editor's commands."""

import datetime
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.components.adaptive_lighting.const import (
    ATTR_ADAPTIVE_LIGHTING_MANAGER,
    CONF_ADAPT_UNTIL_SLEEP,
    CONF_AUTORESET_CONTROL,
    CONF_INTERCEPT,
    CONF_LIGHTS,
    CONF_MANUAL_CONTROL,
    CONF_MULTI_LIGHT_INTERCEPT,
    CONF_SLEEP_BRIGHTNESS,
    CONF_SLEEP_MODE_SCENE,
    CONF_SLEEP_MODE_SCENE_TRANSITION,
    DOMAIN,
    SERVICE_SET_MANUAL_CONTROL,
)
from homeassistant.components.adaptive_lighting.timeline_api import (
    async_register_panel,
    timeline_from_sun,
)
from homeassistant.components.adaptive_lighting.timeline_store import (
    PROFILE_SCHEMA,
    TIMELINE_STORE,
)
from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_TRANSITION,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
)
from homeassistant.components.light import DOMAIN as LIGHT_DOMAIN
from homeassistant.const import ATTR_ENTITY_ID, STATE_OFF, STATE_ON
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from .test_switch import (
    ENTITY_LIGHT_1,
    ENTITY_LIGHT_2,
    ENTITY_LIGHT_3,
    _record_scene_light_calls,
    _setup_bedtime_scene,
    _setup_group_sleep_scene,
    _turn_lights,
    setup_lights_and_switch,
)
from .test_timeline import clock, keyframe, light, scene, timeline

try:
    from pytest_homeassistant.common import async_fire_time_changed
except ImportError:
    from tests.common import async_fire_time_changed


@pytest.fixture(autouse=True)
async def cancel_timers(hass):
    """Cancel the timers of the manager, which the end of a test doesn't."""
    yield
    manager = hass.data.get(DOMAIN, {}).get(ATTR_ADAPTIVE_LIGHTING_MANAGER)
    if manager is None:
        return
    for timers in (manager.auto_reset_manual_control_timers, manager.transition_timers):
        for timer in list(timers.values()):
            timer.cancel()
    for task in manager.adaptation_tasks:
        task.cancel()


DATE = datetime.date(2026, 3, 2)
DAY = timeline(
    [
        keyframe("morning", clock(8 * 60), light(20, 2500), "fade", 0),
        keyframe("noon", clock(12 * 60), light(60, 3500), "fade", 10),
        keyframe("evening", clock(21 * 60), scene("scene.bedtime"), minutes=6),
    ],
)


def local(hour, minute=0, second=0, date=DATE):
    return datetime.datetime.combine(
        date,
        datetime.time(hour, minute, second),
        tzinfo=dt_util.get_default_time_zone(),
    )


async def go_to(hass, freezer, hour, minute=0, second=0):
    """Move the clock in one step and run what is due."""
    freezer.move_to(local(hour, minute, second))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def save(hass, switch, *timelines, selection="Automatic"):
    await hass.data[TIMELINE_STORE].async_set(
        switch._config_entry.entry_id,
        {"selection": selection, "timelines": list(timelines)} if timelines else None,
    )
    await hass.async_block_till_done()


async def setup_timeline(
    hass,
    freezer,
    *timelines,
    conf=None,
    hour=9,
    all_lights=False,
):
    freezer.move_to(local(hour))
    await _setup_bedtime_scene(hass)
    switch, _ = await setup_lights_and_switch(
        hass,
        {CONF_INTERCEPT: True, CONF_MULTI_LIGHT_INTERCEPT: True, **(conf or {})},
        all_lights=all_lights,
    )
    await _turn_lights(hass, SERVICE_TURN_ON, [ENTITY_LIGHT_1, ENTITY_LIGHT_2])
    await save(hass, switch, *(timelines or (DAY,)))
    return switch


def brightness(hass, entity_id=ENTITY_LIGHT_1):
    state = hass.states.get(entity_id)
    return state.attributes.get(ATTR_BRIGHTNESS) if state.state == STATE_ON else None


async def turn_on(hass, **data):
    await hass.services.async_call(LIGHT_DOMAIN, SERVICE_TURN_ON, data, blocking=True)
    await hass.async_block_till_done()


async def test_without_timeline_nothing_changes(hass, freezer):
    freezer.move_to(local(9))
    switch, _ = await setup_lights_and_switch(hass)
    assert not switch.follows_timeline
    assert "timeline" not in switch.extra_state_attributes
    assert not hass.states.async_all("select")


async def test_saving_and_removing_a_timeline(hass, freezer):
    """Lights follow the timeline right away, and the sun again after removal."""
    switch = await setup_timeline(hass, freezer)
    assert switch.follows_timeline
    assert brightness(hass) == round(0.2 * 255)
    state = hass.states.get(switch.entity_id)
    assert state.attributes["brightness_pct"] == 20
    assert state.attributes["color_temp_kelvin"] == 2500
    assert state.attributes["timeline"] == "Daily"
    (select,) = hass.states.async_all("select")
    assert select.attributes["options"] == ["Automatic", "Daily", "Sun curve"]
    await save(hass, switch)
    assert not switch.follows_timeline
    assert brightness(hass) != round(0.2 * 255)
    assert "timeline" not in hass.states.get(switch.entity_id).attributes
    assert not hass.states.async_all("select")


async def test_fade_updates_more_often_than_the_interval(hass, freezer):
    await setup_timeline(hass, freezer)
    await go_to(hass, freezer, 11, 49, 59)
    assert brightness(hass) == 51
    seen = set()
    for second in range(0, 601, 5):
        await go_to(
            hass,
            freezer,
            11,
            50 + second // 60 if second < 600 else 59,
            second % 60,
        )
        seen.add(brightness(hass))
    assert len(seen) > 10
    await go_to(hass, freezer, 12, 0, 1)
    assert brightness(hass) == 153


async def test_turning_on_is_intercepted(hass, freezer):
    """A light gets its timeline values in the turn-on command itself."""
    await setup_timeline(hass, freezer)
    await _turn_lights(hass, SERVICE_TURN_OFF, [ENTITY_LIGHT_1])
    calls = []
    hass.bus.async_listen(
        "state_changed",
        lambda event: calls.append(event.data["new_state"]),
    )
    await turn_on(hass, entity_id=ENTITY_LIGHT_1)
    first = next(s for s in calls if s.entity_id == ENTITY_LIGHT_1 and s.state == "on")
    assert first.attributes[ATTR_BRIGHTNESS] == 51


async def test_lights_with_their_own_values(hass, freezer):
    """One command for two lights still gives each its own values."""
    own = {ENTITY_LIGHT_2: {"brightness": 80, "color": {"rgb": [255, 0, 0]}}}
    day = timeline([keyframe("a", clock(480), light(20, lights=own))])
    await setup_timeline(hass, freezer, day)
    assert brightness(hass, ENTITY_LIGHT_1) == 51
    assert brightness(hass, ENTITY_LIGHT_2) == 204
    assert hass.states.get(ENTITY_LIGHT_2).attributes["rgb_color"] == (255, 0, 0)
    both = [ENTITY_LIGHT_1, ENTITY_LIGHT_2]
    await _turn_lights(hass, SERVICE_TURN_OFF, both)
    await turn_on(hass, entity_id=both)
    assert brightness(hass, ENTITY_LIGHT_1) == 51
    assert brightness(hass, ENTITY_LIGHT_2) == 204


async def test_manual_lights_are_left_alone_until_released(hass, freezer):
    switch = await setup_timeline(hass, freezer)
    await turn_on(hass, entity_id=ENTITY_LIGHT_1, brightness=200)
    assert switch.manager.manual_control[ENTITY_LIGHT_1]
    await go_to(hass, freezer, 12, 1)
    assert brightness(hass, ENTITY_LIGHT_1) == 200
    assert brightness(hass, ENTITY_LIGHT_2) == 153
    # Saving another timeline keeps it manual too.
    await save(hass, switch, DAY, selection="Daily")
    assert brightness(hass, ENTITY_LIGHT_1) == 200
    await hass.services.async_call(
        DOMAIN,
        SERVICE_SET_MANUAL_CONTROL,
        {ATTR_ENTITY_ID: switch.entity_id, CONF_MANUAL_CONTROL: False},
        blocking=True,
    )
    await hass.async_block_till_done()
    assert brightness(hass, ENTITY_LIGHT_1) == 153


async def test_autoreset_returns_to_the_timeline(hass, freezer):
    switch = await setup_timeline(hass, freezer, conf={CONF_AUTORESET_CONTROL: 60})
    await turn_on(hass, entity_id=ENTITY_LIGHT_1, brightness=200)
    timer = switch.manager.auto_reset_manual_control_timers[ENTITY_LIGHT_1]
    await timer.callback()  # Its own clock doesn't follow the frozen time.
    await hass.async_block_till_done()
    assert brightness(hass, ENTITY_LIGHT_1) == 51


async def test_scene_keyframe(hass, freezer):
    """The scene starts on time, with its transition, only for lights that are on."""
    switch = await setup_timeline(hass, freezer)
    calls = _record_scene_light_calls(hass)
    await _turn_lights(hass, SERVICE_TURN_OFF, [ENTITY_LIGHT_2])
    await go_to(hass, freezer, 20, 53, 59)
    assert brightness(hass) == 153
    await go_to(hass, freezer, 20, 54)
    assert switch._sleep_scene_active
    assert brightness(hass, ENTITY_LIGHT_1) == 10
    assert brightness(hass, ENTITY_LIGHT_2) is None
    assert calls[0][ATTR_TRANSITION] == pytest.approx(360, abs=1)
    count = len(calls)
    await go_to(hass, freezer, 22)
    assert len(calls) == count  # Not sent again on every interval.
    # A light that turns on gets its scene state at once.
    await turn_on(hass, entity_id=ENTITY_LIGHT_2)
    assert brightness(hass, ENTITY_LIGHT_2) == 20
    assert calls[-1][ATTR_TRANSITION] == 0
    # The next keyframe takes the lights back.
    freezer.move_to(local(8, 0, 1, DATE + datetime.timedelta(1)))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert not switch._sleep_scene_active
    assert brightness(hass, ENTITY_LIGHT_1) == 51


async def test_scene_keyframe_skips_manual_lights(hass, freezer):
    """They keep their state during the scene and after it."""
    switch = await setup_timeline(hass, freezer)
    await turn_on(hass, entity_id=ENTITY_LIGHT_1, brightness=200)
    await go_to(hass, freezer, 21)
    assert brightness(hass, ENTITY_LIGHT_1) == 200
    assert brightness(hass, ENTITY_LIGHT_2) == 20
    freezer.move_to(local(9, date=DATE + datetime.timedelta(1)))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert brightness(hass, ENTITY_LIGHT_1) == 200
    assert brightness(hass, ENTITY_LIGHT_2) == 51
    assert switch.manager.manual_control[ENTITY_LIGHT_1]


async def test_scene_for_members_of_a_group(hass, freezer):
    """A light group gets the scene states of its members."""
    freezer.move_to(local(9))
    switch = await _setup_group_sleep_scene(hass)
    await hass.services.async_call(
        "switch",
        SERVICE_TURN_OFF,
        {ATTR_ENTITY_ID: switch.sleep_mode_switch.entity_id},
        blocking=True,
    )
    await save(
        hass,
        switch,
        timeline(
            [
                keyframe("a", clock(480), light(50), "fade", 0),
                keyframe("s", clock(1200), scene("scene.members")),
            ],
        ),
    )
    assert brightness(hass, "light.light_4") == 128
    await go_to(hass, freezer, 20, 0, 1)
    assert brightness(hass, "light.light_4") == 10
    assert brightness(hass, "light.light_5") == 20


async def test_blending_from_the_values_of_a_scene(hass, freezer):
    """A blend after a scene starts at what the scene showed."""
    freezer.move_to(local(9))
    switch, _ = await setup_lights_and_switch(hass)
    scenes = [
        {
            "name": "red",
            "entities": {
                ENTITY_LIGHT_1: {
                    "state": "on",
                    "brightness": 51,
                    "color_mode": "xy",
                    "xy_color": [0.64, 0.33],
                },
                ENTITY_LIGHT_2: {
                    "state": "on",
                    "brightness": 102,
                    "color_mode": "color_temp",
                    "color_temp_kelvin": 2000,
                },
            },
        },
    ]
    assert await async_setup_component(hass, "scene", {"scene": scenes})
    await hass.async_block_till_done()
    red = switch._scene_light_value("scene.red", ENTITY_LIGHT_1)
    assert red.brightness == pytest.approx(20)
    assert red.kelvin is None
    assert red.rgb[0] == 255
    warm = switch._scene_light_value("scene.red", ENTITY_LIGHT_2)
    assert (warm.brightness, warm.kelvin) == (40, 2000)
    assert switch._scene_light_value("scene.red", ENTITY_LIGHT_3) is None
    assert switch._scene_light_value("script.red", ENTITY_LIGHT_1) is None


async def test_from_one_scene_to_another(hass, freezer):
    switch = await setup_timeline(hass, freezer, hour=19)
    day = timeline(
        [
            keyframe("a", clock(480), light(50)),
            keyframe("s", clock(1200), scene("scene.bedtime")),
            keyframe("t", clock(1260), scene("script.night")),
        ],
    )
    ran = []
    hass.services.async_register("script", SERVICE_TURN_ON, ran.append)
    await save(hass, switch, day)
    await go_to(hass, freezer, 20, 0, 1)
    assert brightness(hass) == 10
    await go_to(hass, freezer, 21, 0, 1)
    assert [call.data[ATTR_ENTITY_ID] for call in ran] == ["script.night"]
    assert switch._sleep_mode_scene == "script.night"


async def test_sleep_mode_goes_before_the_timeline(hass, freezer):
    """Sleep mode uses its own settings and scene; after it the timeline returns."""
    switch = await setup_timeline(hass, freezer, conf={CONF_SLEEP_BRIGHTNESS: 5})
    sleep = {ATTR_ENTITY_ID: switch.sleep_mode_switch.entity_id}
    await hass.services.async_call("switch", SERVICE_TURN_ON, sleep, blocking=True)
    await hass.async_block_till_done()
    assert brightness(hass) == round(0.05 * 255)
    await go_to(hass, freezer, 21)  # The scene keyframe is ignored.
    assert brightness(hass) == round(0.05 * 255)
    await hass.services.async_call("switch", SERVICE_TURN_OFF, sleep, blocking=True)
    await hass.async_block_till_done()
    assert brightness(hass) == 10


async def test_auto_on(hass, freezer):
    """Only a keyframe with `auto_on` turns on lights that are off."""
    day = timeline(
        [
            keyframe("a", clock(480), light(20), "fade", 0),
            keyframe("b", clock(600), light(40), "fade", 0),
            keyframe("c", clock(720), light(60), "fade", 0, auto_on=True),
            keyframe("d", clock(1200), scene("scene.bedtime"), auto_on=True),
        ],
    )
    await setup_timeline(hass, freezer, day)
    both = [ENTITY_LIGHT_1, ENTITY_LIGHT_2]
    await _turn_lights(hass, SERVICE_TURN_OFF, both)
    await go_to(hass, freezer, 10, 0, 1)
    assert brightness(hass) is None
    await go_to(hass, freezer, 11, 59, 59)
    await go_to(hass, freezer, 12, 0, 1)
    assert brightness(hass, ENTITY_LIGHT_1) == 153
    assert brightness(hass, ENTITY_LIGHT_2) == 153
    await _turn_lights(hass, SERVICE_TURN_OFF, both)
    await go_to(hass, freezer, 20)
    assert brightness(hass, ENTITY_LIGHT_1) == 10
    assert brightness(hass, ENTITY_LIGHT_2) == 20


async def test_missed_auto_on_is_not_caught_up(hass, freezer):
    day = timeline([keyframe("c", clock(720), light(60), "fade", 0, auto_on=True)])
    await setup_timeline(hass, freezer, day)
    await _turn_lights(hass, SERVICE_TURN_OFF, [ENTITY_LIGHT_1])
    await go_to(hass, freezer, 13)
    assert brightness(hass) is None


async def test_intensity_dims_the_timeline(hass, freezer):
    switch = await setup_timeline(hass, freezer, conf={CONF_SLEEP_BRIGHTNESS: 1})
    await switch.async_set_intensity(50, adapt=True)
    await hass.async_block_till_done()
    assert brightness(hass) == round(10.5 * 2.55)


async def test_select(hass, freezer):
    weekend = timeline([keyframe("a", clock(480), light(80))], (5, 6), "Weekend")
    week = {**DAY, "days": list(range(5)), "name": "Workday"}
    switch = await setup_timeline(hass, freezer, week, weekend)
    (select,) = hass.states.async_all("select")
    assert select.state == "Automatic"
    for option, expected in (("Weekend", 204), ("Workday", 51), ("Automatic", 51)):
        await hass.services.async_call(
            "select",
            "select_option",
            {ATTR_ENTITY_ID: select.entity_id, "option": option},
            blocking=True,
        )
        await hass.async_block_till_done()
        assert hass.states.get(select.entity_id).state == option
        assert brightness(hass) == expected
    await hass.services.async_call(
        "select",
        "select_option",
        {ATTR_ENTITY_ID: select.entity_id, "option": "Sun curve"},
        blocking=True,
    )
    await hass.async_block_till_done()
    assert not switch.follows_timeline
    # The timelines survive a reload of the profile.
    assert await hass.config_entries.async_reload(switch._config_entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(select.entity_id).state == "Sun curve"


async def test_removing_the_profile_removes_its_timelines(hass, freezer, hass_storage):
    switch = await setup_timeline(hass, freezer)
    entry_id = switch._config_entry.entry_id
    assert entry_id in hass_storage["adaptive_lighting.timelines"]["data"]["profiles"]
    await hass.config_entries.async_remove(entry_id)
    await hass.async_block_till_done()
    assert hass.data[TIMELINE_STORE].get(entry_id) is None


# --- The editor's websocket commands


@pytest.fixture
async def client(hass, hass_ws_client):
    assert await async_setup_component(hass, "websocket_api", {})
    return await hass_ws_client(hass)


async def ws(client, command, **data):
    await client.send_json_auto_id(
        {"type": f"adaptive_lighting/timeline/{command}", **data},
    )
    return await client.receive_json()


async def test_commands_need_an_admin(hass, freezer, client, hass_admin_user):
    await setup_timeline(hass, freezer)
    hass_admin_user.groups = []
    for command, data in (
        ("list", {}),
        ("save", {"entry_id": "x", "profile": None}),
        ("import", {"entry_id": "x"}),
        ("preview", {"entry_id": "x"}),
    ):
        result = await ws(client, command, **data)
        assert result["error"]["code"] == "unauthorized", command


async def test_list_save_and_import(hass, freezer, client):
    switch = await setup_timeline(hass, freezer)
    result = (await ws(client, "list"))["result"]
    (item,) = result["profiles"]
    assert item["switch"] == switch.entity_id
    assert item["lights"] == [ENTITY_LIGHT_1, ENTITY_LIGHT_2]
    assert item["profile"]["timelines"][0]["name"] == "Daily"
    entry_id = item["entry_id"]
    imported = (await ws(client, "import", entry_id=entry_id))["result"]
    result = await ws(client, "save", entry_id=entry_id, profile=imported)
    assert result["result"] == imported
    result = await ws(client, "save", entry_id=entry_id, profile={"timelines": 3})
    assert result["error"]["code"] == "invalid_format"
    result = await ws(client, "save", entry_id="unknown", profile=None)
    assert not result["success"]
    result = await ws(client, "save", entry_id=entry_id, profile=None)
    assert result["success"]
    assert not switch.follows_timeline


async def test_evaluate_and_year(hass, freezer, client):
    switch = await setup_timeline(hass, freezer)
    draft = {
        "entry_id": switch._config_entry.entry_id,
        "profile": PROFILE_SCHEMA({"timelines": [DAY]}),
        "timeline_id": "daily",
        "date": DATE.isoformat(),
    }
    result = (await ws(client, "evaluate", **draft))["result"]
    assert [kf["id"] for kf in result["keyframes"]] == ["morning", "noon", "evening"]
    assert result["keyframes"][2]["start"] == 21 * 60 - 6
    samples = {sample["minute"]: sample for sample in result["samples"]}
    assert samples[600]["brightness"] == 20
    assert samples[1300]["scene"] == "scene.bedtime"
    assert samples[1300]["rgb"] is None  # This scene doesn't set a color.
    assert samples[0]["scene"] == "scene.bedtime"  # Since the evening before.
    result = (await ws(client, "year", keyframe_id="noon", **draft))["result"]
    assert {minute for _, minute in result} == {720}
    result = await ws(client, "evaluate", **{**draft, "timeline_id": "other"})
    assert not result["success"]


async def test_import_looks_like_the_sun_curve(hass, freezer):
    """The imported timeline follows the profile's settings, and its scene."""
    freezer.move_to(local(9))
    await _setup_bedtime_scene(hass)
    switch, _ = await setup_lights_and_switch(
        hass,
        {
            CONF_SLEEP_MODE_SCENE: "scene.bedtime",
            CONF_ADAPT_UNTIL_SLEEP: True,
            CONF_SLEEP_MODE_SCENE_TRANSITION: 360,
        },
    )
    draft = PROFILE_SCHEMA({"timelines": [timeline_from_sun(switch, DATE)]})
    engine = switch.create_timeline_engine(draft)
    settings = switch._sun_light_settings
    for minute in range(3, 1440, 17):
        moment = engine.moment(DATE, minute)
        expected = settings.brightness_and_color(moment, is_sleep=False)
        position = engine.position(moment)
        assert (position.scene is not None) == expected["in_sleep_transition"], minute
        if position.scene is None:
            value = position.value()
            assert value.brightness == pytest.approx(expected["brightness_pct"], abs=3)
            assert 1e6 / value.kelvin == pytest.approx(
                1e6 / expected["color_temp_kelvin"],
                abs=9,
            )


async def test_preview_shows_and_restores(hass, freezer, client):
    """Lights that were off or manual return to exactly that."""
    switch = await setup_timeline(hass, freezer, all_lights=True)
    await turn_on(hass, entity_id=ENTITY_LIGHT_2, brightness=200)
    assert hass.states.get(ENTITY_LIGHT_3).state == STATE_OFF
    entry_id = switch._config_entry.entry_id
    draft = {
        "entry_id": entry_id,
        "profile": PROFILE_SCHEMA({"timelines": [DAY]}),
        "timeline_id": "daily",
        "date": DATE.isoformat(),
    }
    result = await ws(client, "preview_show", minute=800, **draft)
    assert not result["success"]  # Not without starting a preview.
    started = await ws(client, "preview", entry_id=entry_id)
    assert started["success"]
    assert not (await ws(client, "preview", entry_id=entry_id))["success"]
    result = await ws(client, "preview_show", minute=800, **draft)
    assert result["result"] == {"shown": "light"}
    await hass.async_block_till_done()
    for entity_id in (ENTITY_LIGHT_1, ENTITY_LIGHT_2, ENTITY_LIGHT_3):
        assert brightness(hass, entity_id) == 153
    await go_to(hass, freezer, 9, 5)  # The interval doesn't interfere.
    assert brightness(hass, ENTITY_LIGHT_1) == 153
    result = await ws(client, "preview_show", minute=1300, **draft)
    assert result["result"] == {"shown": "scene"}
    assert brightness(hass, ENTITY_LIGHT_2) == 20
    await client.send_json_auto_id(
        {"type": "unsubscribe_events", "subscription": started["id"]},
    )
    await client.receive_json()
    await hass.async_block_till_done()
    assert brightness(hass, ENTITY_LIGHT_1) == 51
    assert brightness(hass, ENTITY_LIGHT_2) == 200
    assert hass.states.get(ENTITY_LIGHT_3).state == STATE_OFF
    assert list(switch.manager.manual_control) is not None
    assert switch.manager.manual_control[ENTITY_LIGHT_2]
    assert not switch.manager.manual_control.get(ENTITY_LIGHT_1)
    assert not switch._timeline_preview


async def test_preview_does_not_run_scripts(hass, freezer, client):
    day = timeline([keyframe("s", clock(480), scene("script.night"))])
    switch = await setup_timeline(hass, freezer)
    entry_id = switch._config_entry.entry_id
    await ws(client, "preview", entry_id=entry_id)
    ran = []
    hass.services.async_register("script", SERVICE_TURN_ON, ran.append)
    result = await ws(
        client,
        "preview_show",
        minute=700,
        entry_id=entry_id,
        profile={"timelines": [day]},
        timeline_id="daily",
        date=DATE.isoformat(),
    )
    assert result["result"] == {"shown": "script"}
    assert not ran


async def test_disconnecting_ends_the_preview(hass, freezer, client):
    switch = await setup_timeline(hass, freezer)
    await ws(client, "preview", entry_id=switch._config_entry.entry_id)
    assert switch._timeline_preview
    await client.close()
    await hass.async_block_till_done()
    assert not switch._timeline_preview


async def test_lights_option_is_used(hass, freezer):
    """A light outside the profile isn't touched by its timeline."""
    switch = await setup_timeline(hass, freezer)
    assert ENTITY_LIGHT_3 not in switch._config_entry.data[CONF_LIGHTS]
    assert hass.states.get(ENTITY_LIGHT_3).state == STATE_OFF


async def test_overlaps_are_found_per_day(hass, freezer, client):
    """Keyframes that move together through the year don't meet."""
    switch = await setup_timeline(hass, freezer)
    sunset = {"type": "sun", "event": "sunset"}
    day = timeline(
        [
            keyframe("a", {**sunset, "offset": -60}, light(80)),
            keyframe("b", {**sunset, "offset": -30}, light(50)),
            keyframe("c", clock(19 * 60), light(20)),
        ],
    )
    result = await ws(
        client,
        "evaluate",
        entry_id=switch._config_entry.entry_id,
        profile={"timelines": [day]},
        timeline_id="daily",
        date=DATE.isoformat(),
    )
    assert result["result"]["overlaps"] == ["b"]


async def test_panel_is_only_added_with_a_frontend(hass):
    """The editor is for admins, and needs no resource from elsewhere."""
    hass.http = AsyncMock()
    with patch(
        "homeassistant.components.panel_custom.async_register_panel",
    ) as register:
        await async_register_panel(hass)
        register.assert_not_called()
        hass.config.components.add("frontend")
        await async_register_panel(hass)
    register.assert_called_once()
    assert register.call_args.kwargs["require_admin"] is True
    (static,) = hass.http.async_register_static_paths.call_args.args[0]
    panel = Path(static.path) / "timeline-panel.js"
    assert panel.name in register.call_args.kwargs["module_url"]
    code = panel.read_text()
    assert "https://" not in code
    assert "http://" not in code
