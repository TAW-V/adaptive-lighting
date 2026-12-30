"""Storage and validation of the keyframe timelines."""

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
    EASINGS,
    LAST_MINUTE,
    SELECT_AUTOMATIC,
    SELECT_SUN,
    SUN_EVENTS,
)

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

TIMELINE_STORE = f"{DOMAIN}_timelines"
SIGNAL_TIMELINE = f"{DOMAIN}_timeline_changed_{{}}"
_STORAGE_VERSION = 1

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
_VALUES = {
    vol.Required("brightness"): vol.All(_NUMBER, vol.Range(min=1, max=100)),
    vol.Required("color"): _COLOR,
}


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
)
_TIMES = {
    CONF_SUNRISE_TIME,
    CONF_MIN_SUNRISE_TIME,
    CONF_MAX_SUNRISE_TIME,
    CONF_SUNSET_TIME,
    CONF_MIN_SUNSET_TIME,
    CONF_MAX_SUNSET_TIME,
}
# The options of a profile that a sun curve in a timeline can have its own value
# for, stored the way the options are. What isn't set follows the profile.
CURVE_OPTIONS = (
    CONF_MIN_BRIGHTNESS,
    CONF_MAX_BRIGHTNESS,
    CONF_MIN_COLOR_TEMP,
    CONF_MAX_COLOR_TEMP,
    CONF_BRIGHTNESS_MODE,
    CONF_BRIGHTNESS_MODE_TIME_DARK,
    CONF_BRIGHTNESS_MODE_TIME_LIGHT,
    CONF_COLOR_TEMP_MODE,
    CONF_COLOR_TEMP_MODE_TIME_DARK,
    CONF_COLOR_TEMP_MODE_TIME_LIGHT,
    *sorted(_TIMES),
    CONF_SUNRISE_OFFSET,
    CONF_SUNSET_OFFSET,
    CONF_EVENING_BRIGHTNESS,
    CONF_EVENING_COLOR_TEMP,
    CONF_EVENING_OFFSET,
    CONF_EVENING_DURATION,
    CONF_ADAPT_UNTIL_SLEEP,
    CONF_TRANSITION_UNTIL_SLEEP_AFTER_RAMP,
    CONF_SLEEP_MODE_SCENE,
    CONF_SLEEP_MODE_SCENE_TRANSITION,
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


_CURVE_SETTINGS = {
    vol.Optional(key): _curve_option(key, validation)
    for key, _, validation in VALIDATION_TUPLES
    if key in CURVE_OPTIONS
}
_LOOK = vol.Any(
    {
        vol.Required("type"): "sun",
        vol.Optional("settings", default=dict): _CURVE_SETTINGS,
    },
    {
        vol.Required("type"): "light",
        **_VALUES,
        vol.Optional("lights", default=dict): {_entity_id("light"): _VALUES},
    },
    {
        vol.Required("type"): "scene",
        vol.Required("entity_id"): _entity_id("scene", "script"),
    },
)


def _scene_fades(keyframe: dict[str, Any]) -> dict[str, Any]:
    """Reject a gradual blend toward a scene, whose values may be unknown."""
    if keyframe["look"]["type"] == "scene" and keyframe["transition"]["type"] != "fade":
        msg = "a keyframe with a scene needs a fade"
        raise vol.Invalid(msg)
    return keyframe


_KEYFRAME = vol.All(
    {
        vol.Required("id"): _ID,
        vol.Optional("name", default=""): _NAME,
        vol.Required("anchor"): _ANCHOR,
        vol.Required("transition"): {
            vol.Required("type"): vol.In(("blend", "fade")),
            # Lights support a transition of up to about 109 minutes.
            vol.Optional("minutes", default=0): vol.All(
                _NUMBER,
                vol.Range(min=0, max=100),
            ),
            vol.Optional("easing", default="linear"): vol.In(EASINGS),
        },
        vol.Optional("auto_on", default=False): bool,
        vol.Required("look"): _LOOK,
    },
    _scene_fades,
)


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


PROFILE_SCHEMA = vol.All(
    {
        vol.Optional("selection", default=SELECT_AUTOMATIC): str,
        vol.Required("timelines"): vol.All(
            [
                {
                    vol.Required("id"): _ID,
                    vol.Required("name"): vol.All(_NAME, _timeline_name),
                    vol.Required("days"): [vol.All(int, vol.Range(min=0, max=6))],
                    vol.Required("keyframes"): vol.All(
                        [_KEYFRAME],
                        vol.Length(min=1, max=48),
                        _unique("id"),
                    ),
                },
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
            f"{DOMAIN}.timelines",
        )
        self._profiles: dict[str, dict[str, Any]] = {}

    async def async_load(self) -> None:
        """Load the stored timelines."""
        data = await self._store.async_load()
        self._profiles = data["profiles"] if data else {}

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
