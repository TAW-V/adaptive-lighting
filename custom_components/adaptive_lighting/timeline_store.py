"""Storage and validation of the keyframe timelines.

A timeline has two tracks, one for the brightness and one for the color. Each has
keyframes of its own. Scenes set both, so they are kept next to the tracks. The
sun curves of both tracks share `sun`: the settings of sunrise, sunset and night.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import voluptuous as vol
from homeassistant.core import callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store

from .const import (
    CONF_ADAPT_UNTIL_SLEEP,
    CONF_BRIGHTNESS_MODE,
    CONF_BRIGHTNESS_MODE_TIME_DARK,
    CONF_BRIGHTNESS_MODE_TIME_LIGHT,
    CONF_COLOR_TEMP_MODE,
    CONF_COLOR_TEMP_MODE_TIME_DARK,
    CONF_COLOR_TEMP_MODE_TIME_LIGHT,
    CONF_EVENING_BRIGHTNESS,
    CONF_EVENING_COLOR_TEMP,
    CONF_EVENING_DURATION,
    CONF_EVENING_OFFSET,
    CONF_MAX_BRIGHTNESS,
    CONF_MAX_COLOR_TEMP,
    CONF_MAX_SUNRISE_TIME,
    CONF_MAX_SUNSET_TIME,
    CONF_MIN_BRIGHTNESS,
    CONF_MIN_COLOR_TEMP,
    CONF_MIN_SUNRISE_TIME,
    CONF_MIN_SUNSET_TIME,
    CONF_SLEEP_MODE_SCENE,
    CONF_SLEEP_MODE_SCENE_TRANSITION,
    CONF_SUNRISE_OFFSET,
    CONF_SUNRISE_TIME,
    CONF_SUNSET_OFFSET,
    CONF_SUNSET_TIME,
    CONF_TRANSITION_UNTIL_SLEEP_AFTER_RAMP,
    DOMAIN,
    VALIDATION_TUPLES,
    maybe_coerce,
)
from .timeline import (
    BRIGHTNESS,
    COLOR,
    CURVE_MOMENTS,
    EASINGS,
    LAST_MINUTE,
    SCENES,
    SELECT_AUTOMATIC,
    SELECT_SUN,
    SUN_EVENTS,
    TRACKS,
    find_keyframe,
)

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

TIMELINE_STORE = f"{DOMAIN}_timelines"
SIGNAL_TIMELINE = f"{DOMAIN}_timeline_changed_{{}}"
_STORAGE_VERSION = 1
_STORAGE_KEY = f"{DOMAIN}.timeline_tracks"
# Timelines with one list of keyframes for everything. This file is only read, so
# that an older version of the integration still finds its timelines.
_OLD_STORAGE_KEY = f"{DOMAIN}.timelines"
_MISSING = object()

_ID = vol.All(str, vol.Length(min=1, max=64))
_NAME = vol.All(str, vol.Strip, vol.Length(max=64))
_NUMBER = vol.Any(int, float)
_MINUTE = vol.All(_NUMBER, vol.Range(min=0, max=LAST_MINUTE))
_COLOR = vol.Any(
    {vol.Required("kelvin"): vol.All(int, vol.Range(min=1000, max=10000))},
    {
        vol.Required("rgb"): vol.All(
            [vol.All(int, vol.Range(min=0, max=255))],
            vol.Length(min=3, max=3),
        ),
    },
)
# A light can't be off in a timeline: 0 % would turn it off for good, because
# only lights that are on are adapted.
_BRIGHTNESS = vol.All(_NUMBER, vol.Range(min=1, max=100))


def _entity_id(*domains: str) -> vol.All:
    return vol.All(
        str,
        vol.Match(
            rf"^({'|'.join(domains)})\.[a-z0-9_]+$",
            msg=f"expected an entity of {' or '.join(domains)}",
        ),
    )


def _limits(anchor: dict[str, Any]) -> dict[str, Any]:
    earliest, latest = anchor["earliest"], anchor["latest"]
    if earliest is not None and latest is not None and earliest > latest:
        msg = "'never before' is later than 'never after'"
        raise vol.Invalid(msg)
    return anchor


_ANCHOR = vol.Any(
    {vol.Required("type"): "clock", vol.Required("minute"): _MINUTE},
    vol.All(
        {
            vol.Required("type"): "sun",
            vol.Required("event"): vol.In(SUN_EVENTS),
            vol.Optional("elevation", default=0): vol.All(
                _NUMBER,
                vol.Range(min=-18, max=60),
            ),
            vol.Optional("offset", default=0): vol.All(
                _NUMBER,
                vol.Range(min=-720, max=720),
            ),
            vol.Optional("follow", default=100): vol.All(
                _NUMBER,
                vol.Range(min=0, max=100),
            ),
            vol.Optional("earliest", default=None): vol.Any(None, _MINUTE),
            vol.Optional("latest", default=None): vol.Any(None, _MINUTE),
        },
        _limits,
    ),
    {
        # Another point of the same timeline, in any track. For a sun curve,
        # `moment` says which of its moments.
        vol.Required("type"): "point",
        vol.Required("track"): vol.In((*TRACKS, SCENES)),
        vol.Required("id"): _ID,
        vol.Optional("moment", default=None): vol.Any(None, vol.In(CURVE_MOMENTS)),
        vol.Optional("offset", default=0): vol.All(
            _NUMBER,
            vol.Range(min=-720, max=720),
        ),
    },
)
_TIMES = {
    CONF_SUNRISE_TIME,
    CONF_MIN_SUNRISE_TIME,
    CONF_MAX_SUNRISE_TIME,
    CONF_SUNSET_TIME,
    CONF_MIN_SUNSET_TIME,
    CONF_MAX_SUNSET_TIME,
}
# The options of a profile that a timeline can have its own value for, stored the
# way the options are. What isn't set follows the profile.
#
# These are about when the sun rises and sets and about the night, in which a scene
# can set both the brightness and the color. A timeline has one value for both.
SHARED_OPTIONS = (
    *sorted(_TIMES),
    CONF_SUNRISE_OFFSET,
    CONF_SUNSET_OFFSET,
    CONF_ADAPT_UNTIL_SLEEP,
    CONF_TRANSITION_UNTIL_SLEEP_AFTER_RAMP,
    CONF_SLEEP_MODE_SCENE,
    CONF_SLEEP_MODE_SCENE_TRANSITION,
)
_EVENING_TIMES = (CONF_EVENING_OFFSET, CONF_EVENING_DURATION)
TRACK_OPTIONS = {
    BRIGHTNESS: (
        CONF_MIN_BRIGHTNESS,
        CONF_MAX_BRIGHTNESS,
        CONF_BRIGHTNESS_MODE,
        CONF_BRIGHTNESS_MODE_TIME_DARK,
        CONF_BRIGHTNESS_MODE_TIME_LIGHT,
        CONF_EVENING_BRIGHTNESS,
        *_EVENING_TIMES,
    ),
    COLOR: (
        CONF_MIN_COLOR_TEMP,
        CONF_MAX_COLOR_TEMP,
        CONF_COLOR_TEMP_MODE,
        CONF_COLOR_TEMP_MODE_TIME_DARK,
        CONF_COLOR_TEMP_MODE_TIME_LIGHT,
        CONF_EVENING_COLOR_TEMP,
        *_EVENING_TIMES,
    ),
}
CURVE_OPTIONS = tuple(
    dict.fromkeys((*TRACK_OPTIONS[BRIGHTNESS], *TRACK_OPTIONS[COLOR], *SHARED_OPTIONS)),
)
_MODES = vol.In(("default", "linear", "tanh"))


def _curve_option(key: str, validation: Any) -> Any:
    if key in (CONF_BRIGHTNESS_MODE, CONF_COLOR_TEMP_MODE):
        return _MODES
    if key == CONF_SLEEP_MODE_SCENE:
        return vol.Any(None, _entity_id("scene", "script"))
    validation = maybe_coerce(key, validation)
    # None: no fixed time or limit, also if the profile has one.
    return vol.Any(None, validation) if key in _TIMES else validation


def _settings(options: tuple[str, ...]) -> dict[vol.Optional, Any]:
    return {
        vol.Optional(key): _curve_option(key, validation)
        for key, _, validation in VALIDATION_TUPLES
        if key in options
    }


def _keyframe(look: Any, transitions: tuple[str, ...] = ("blend", "fade")) -> Any:
    return {
        vol.Required("id"): _ID,
        vol.Optional("name", default=""): _NAME,
        vol.Required("anchor"): _ANCHOR,
        vol.Required("transition"): {
            vol.Required("type"): vol.In(transitions),
            # Lights support a transition of up to about 109 minutes.
            vol.Optional("minutes", default=0): vol.All(
                _NUMBER,
                vol.Range(min=0, max=100),
            ),
            vol.Optional("easing", default="linear"): vol.In(EASINGS),
        },
        vol.Optional("auto_on", default=False): bool,
        vol.Required("look"): look,
    }


def _track_look(track: str, value: Any) -> Any:
    return vol.Any(
        {
            vol.Required("type"): "sun",
            # A curve can have shared options of its own, which older timelines
            # with several curves need.
            vol.Optional("settings", default=dict): _settings(
                (*TRACK_OPTIONS[track], *SHARED_OPTIONS),
            ),
        },
        {
            vol.Required("type"): "value",
            vol.Required(track): value,
            # The lights with a value of their own.
            vol.Optional("lights", default=dict): {_entity_id("light"): value},
        },
    )


_TRACK_KEYFRAMES = {
    BRIGHTNESS: _keyframe(_track_look(BRIGHTNESS, _BRIGHTNESS)),
    COLOR: _keyframe(_track_look(COLOR, _COLOR)),
    # A gradual blend toward a scene is impossible: its values may be unknown.
    SCENES: _keyframe(
        {
            vol.Required("type"): "scene",
            vol.Required("entity_id"): _entity_id("scene", "script"),
        },
        transitions=("fade",),
    ),
}


def _unique(key: str) -> Any:
    def check(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        values = [item[key] for item in items]
        if len(set(values)) != len(values):
            msg = f"{key} must be unique"
            raise vol.Invalid(msg)
        return items

    return check


def _check_days(timelines: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if timelines and sorted(d for t in timelines for d in t["days"]) != list(range(7)):
        msg = "every day of the week needs exactly one timeline"
        raise vol.Invalid(msg)
    return timelines


def _timeline_name(name: str) -> str:
    if not name or name in (SELECT_AUTOMATIC, SELECT_SUN):
        msg = "choose another name for the timeline"
        raise vol.Invalid(msg)
    return name


def _check_selection(profile: dict[str, Any]) -> dict[str, Any]:
    """Fall back to the weekdays if the selected timeline no longer exists."""
    names = {timeline["name"] for timeline in profile["timelines"]}
    if profile["selection"] not in {SELECT_AUTOMATIC, SELECT_SUN, *names}:
        profile["selection"] = SELECT_AUTOMATIC
    return profile


def _check_tracks(timeline: dict[str, Any]) -> dict[str, Any]:
    if not timeline[SCENES] and not all(timeline[track] for track in TRACKS):
        msg = "the brightness and the color both need a keyframe"
        raise vol.Invalid(msg)
    for track in (*TRACKS, SCENES):
        for keyframe in timeline[track]:
            _check_point(timeline, track, keyframe)
    return timeline


def _check_point(
    timeline: dict[str, Any],
    track: str,
    keyframe: dict[str, Any],
) -> None:
    """Reject a point that depends on nothing, or in the end on itself."""
    seen = {(track, keyframe["id"])}
    while (anchor := keyframe["anchor"])["type"] == "point":
        other = find_keyframe(timeline, anchor)
        if other is None:
            msg = "a point depends on a point that doesn't exist"
            raise vol.Invalid(msg)
        if anchor["moment"] is not None:
            if other["look"]["type"] != "sun":
                msg = "a point depends on a moment of a sun curve that isn't there"
                raise vol.Invalid(msg)
            return  # A sun curve has its own times.
        if (key := (anchor["track"], anchor["id"])) in seen:
            msg = "points depend on each other in a circle"
            raise vol.Invalid(msg)
        seen.add(key)
        keyframe = other


def _split_keyframes(timeline: Any) -> Any:
    """Convert a timeline with one list of keyframes for everything.

    The lights do the same: both tracks get every keyframe that isn't a scene.
    """
    if not isinstance(timeline, dict) or "keyframes" not in timeline:
        return timeline
    keyframes = timeline["keyframes"]
    curves = [
        keyframe["look"].get("settings", {})
        for keyframe in keyframes
        if keyframe["look"]["type"] == "sun"
    ]
    # Curves with different values keep them; else the timeline gets the value.
    shared = {
        key: value
        for key, value in (curves[0] if curves else {}).items()
        if key in SHARED_OPTIONS and all(c.get(key, _MISSING) == value for c in curves)
    }

    def look(keyframe: dict[str, Any], track: str) -> dict[str, Any]:
        old = keyframe["look"]
        if old["type"] == "sun":
            options = (*TRACK_OPTIONS[track], *SHARED_OPTIONS)
            return {
                "type": "sun",
                "settings": {
                    key: value
                    for key, value in old.get("settings", {}).items()
                    # Unknown settings are kept, to be refused.
                    if (key in options or key not in CURVE_OPTIONS)
                    and key not in shared
                },
            }
        return {
            "type": "value",
            track: old[track],
            "lights": {
                light: values[track] for light, values in old.get("lights", {}).items()
            },
        }

    own = [keyframe for keyframe in keyframes if keyframe["look"]["type"] != "scene"]
    return {
        **{key: value for key, value in timeline.items() if key != "keyframes"},
        "sun": shared,
        # Turning on the lights is needed once.
        BRIGHTNESS: [{**k, "look": look(k, BRIGHTNESS)} for k in own],
        COLOR: [{**k, "look": look(k, COLOR), "auto_on": False} for k in own],
        SCENES: [k for k in keyframes if k["look"]["type"] == "scene"],
    }


def _convert(timeline: Any) -> Any:
    try:
        return _split_keyframes(timeline)
    except (AttributeError, KeyError, TypeError) as err:
        msg = "this is not a timeline"
        raise vol.Invalid(msg) from err


PROFILE_SCHEMA = vol.All(
    {
        vol.Optional("selection", default=SELECT_AUTOMATIC): str,
        vol.Required("timelines"): vol.All(
            [
                vol.All(
                    _convert,
                    {
                        vol.Required("id"): _ID,
                        vol.Required("name"): vol.All(_NAME, _timeline_name),
                        vol.Required("days"): [vol.All(int, vol.Range(min=0, max=6))],
                        vol.Optional("sun", default=dict): _settings(SHARED_OPTIONS),
                        **{
                            vol.Optional(track, default=list): vol.All(
                                [keyframe],
                                vol.Length(max=48),
                                _unique("id"),
                            )
                            for track, keyframe in _TRACK_KEYFRAMES.items()
                        },
                    },
                    _check_tracks,
                ),
            ],
            vol.Length(max=14),
            _unique("id"),
            _unique("name"),
            _check_days,
        ),
    },
    _check_selection,
)


class TimelineStore:
    """The timelines of all profiles, by config entry id."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Initialize."""
        self._hass = hass
        self._store: Store[dict[str, Any]] = Store(
            hass,
            _STORAGE_VERSION,
            _STORAGE_KEY,
        )
        self._profiles: dict[str, dict[str, Any]] = {}

    async def async_load(self) -> None:
        """Load the stored timelines."""
        if (data := await self._store.async_load()) is not None:
            self._profiles = data["profiles"]
            return
        old: Store[dict[str, Any]] = Store(
            self._hass,
            _STORAGE_VERSION,
            _OLD_STORAGE_KEY,
        )
        if (data := await old.async_load()) is not None:
            self._profiles = {
                entry_id: PROFILE_SCHEMA(profile)
                for entry_id, profile in data["profiles"].items()
            }

    @callback
    def get(self, entry_id: str) -> dict[str, Any] | None:
        """Return the timelines of a profile; None if it has none."""
        return self._profiles.get(entry_id)

    async def async_set(self, entry_id: str, profile: dict[str, Any] | None) -> None:
        """Validate, store and apply the timelines of a profile."""
        if profile is not None:
            profile = PROFILE_SCHEMA(profile)
        if not profile or not profile["timelines"]:
            if self._profiles.pop(entry_id, None) is None:
                return
        else:
            self._profiles[entry_id] = profile
        await self._store.async_save({"profiles": self._profiles})
        async_dispatcher_send(self._hass, SIGNAL_TIMELINE.format(entry_id))


async def async_get_timeline_store(hass: HomeAssistant) -> TimelineStore:
    """Return the store, loading it the first time."""
    if (store := hass.data.get(TIMELINE_STORE)) is None:
        store = TimelineStore(hass)
        await store.async_load()
        # Another profile may have been set up in the meantime.
        store = hass.data.setdefault(TIMELINE_STORE, store)
    return store
