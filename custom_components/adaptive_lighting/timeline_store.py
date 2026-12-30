"""Storage and validation of the timelines."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import voluptuous as vol
from homeassistant.core import callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store

from .const import DOMAIN
from .timeline import (
    ADAPTIVE,
    BRIGHTNESS,
    COLOR,
    DAY_MINUTES,
    LAST_MINUTE,
    SCENES,
    SELECT_AUTOMATIC,
    SELECT_SUN,
    SHAPES,
    SUN_EVENTS,
    TRACKS,
    find_point,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from homeassistant.core import HomeAssistant

TIMELINE_STORE = f"{DOMAIN}_timelines"
SIGNAL_TIMELINE = f"{DOMAIN}_timeline_changed_{{}}"
_STORAGE_VERSION = 1
_STORAGE_KEY = f"{DOMAIN}.timeline_lines"
# Timelines of earlier versions, see `timeline_convert.py`; the newest first. These
# files are only read, so that such a version still finds its timelines.
_OLD_STORAGE_KEYS = (
    f"{DOMAIN}.timeline_points",
    f"{DOMAIN}.timeline_tracks",
    f"{DOMAIN}.timelines",
)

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


_OFFSET_AND_LIMITS = {
    vol.Optional("offset", default=0): vol.All(_NUMBER, vol.Range(min=-1080, max=1080)),
    # A limit after midnight belongs to the evening before it.
    **{
        vol.Optional(key, default=None): vol.Any(
            None,
            vol.All(_NUMBER, vol.Range(min=0, max=2 * DAY_MINUTES)),
        )
        for key in ("earliest", "latest")
    },
}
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
            # In percent: 0 is the same time all year.
            vol.Optional("follow", default=100): vol.All(
                _NUMBER,
                vol.Range(min=0, max=100),
            ),
            **_OFFSET_AND_LIMITS,
        },
        _limits,
    ),
    vol.All(
        {
            # Another point or scene of the same timeline.
            vol.Required("type"): "point",
            vol.Required("track"): vol.In((*TRACKS, SCENES)),
            vol.Required("id"): _ID,
            **_OFFSET_AND_LIMITS,
        },
        _limits,
    ),
    vol.All(
        {
            # Part of the way from one point of the same track to another.
            vol.Required("type"): "between",
            vol.Required("points"): vol.All([_ID], vol.Length(min=2, max=2)),
            vol.Optional("percent", default=50): vol.All(
                _NUMBER,
                vol.Range(min=0, max=100),
            ),
            **_OFFSET_AND_LIMITS,
        },
        _limits,
    ),
)


def _point(value: Any) -> dict[Any, Any]:
    return {
        vol.Required("id"): _ID,
        vol.Optional("name", default=""): _NAME,
        vol.Required("anchor"): _ANCHOR,
        # None: goes on from the point before it.
        vol.Required("value"): vol.Any(None, value),
        # The lights with a value of their own.
        vol.Optional("lights", default=dict): {_entity_id("light"): value},
        # The line toward this point, from the one before it.
        vol.Required("line"): {
            vol.Optional("shape", default="linear"): vol.In(SHAPES),
            # What the editor changes the shape to when an adaptive line is moved.
            vol.Optional("plain", default="linear"): vol.In(
                [shape for shape in SHAPES if shape != ADAPTIVE],
            ),
        },
        vol.Optional("auto_on", default=False): bool,
    }


_SCENE = {
    vol.Required("id"): _ID,
    vol.Optional("name", default=""): _NAME,
    vol.Required("anchor"): _ANCHOR,
    # None: until the next point.
    vol.Optional("end", default=None): vol.Any(None, _ANCHOR),
    vol.Required("entity_id"): _entity_id("scene", "script"),
    # Lights support a transition of up to about 109 minutes.
    vol.Optional("transition", default=0): vol.All(_NUMBER, vol.Range(min=0, max=100)),
    vol.Optional("auto_on", default=False): bool,
}
_ITEMS = {BRIGHTNESS: _point(_BRIGHTNESS), COLOR: _point(_COLOR), SCENES: _SCENE}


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


def _check_timeline(timeline: dict[str, Any]) -> dict[str, Any]:
    if not all(timeline[track] for track in TRACKS):
        msg = "the brightness and the temperature both need a point"
        raise vol.Invalid(msg)
    for track in TRACKS:
        if all(point["value"] is None for point in timeline[track]):
            msg = "at least one point needs a value of its own"
            raise vol.Invalid(msg)
        for point in timeline[track]:
            _check_anchor(timeline, track, point["anchor"], ((track, point["id"]),))
    for scene in timeline[SCENES]:
        for key in ("anchor", "end"):
            if (anchor := scene[key]) is not None:
                _check_anchor(timeline, SCENES, anchor, ((SCENES, scene["id"]),))
    return timeline


def _check_anchor(
    timeline: dict[str, Any],
    track: str,
    anchor: dict[str, Any],
    seen: tuple[tuple[str, str], ...],
) -> None:
    """Reject a time that is based on nothing, or in the end on itself."""
    if anchor["type"] == "point":
        others = [(anchor["track"], anchor["id"])]
    elif anchor["type"] == "between":
        others = [(track, point_id) for point_id in anchor["points"]]
        if track == SCENES or len(set(others)) == 1:
            msg = "a time between two points needs two points of the same kind"
            raise vol.Invalid(msg)
    else:
        return
    for other in others:
        if (point := find_point(timeline, *other)) is None:
            msg = "a point is based on a point that doesn't exist"
            raise vol.Invalid(msg)
        if other in seen:
            msg = "points can't be based on each other in a circle"
            raise vol.Invalid(msg)
        _check_anchor(timeline, other[0], point["anchor"], (*seen, other))


PROFILE_SCHEMA = vol.All(
    {
        vol.Optional("selection", default=SELECT_AUTOMATIC): str,
        vol.Required("timelines"): vol.All(
            [
                vol.All(
                    {
                        vol.Required("id"): _ID,
                        vol.Required("name"): vol.All(_NAME, _timeline_name),
                        vol.Required("days"): [vol.All(int, vol.Range(min=0, max=6))],
                        **{
                            vol.Optional(key, default=list): vol.All(
                                [item],
                                vol.Length(max=48),
                                _unique("id"),
                            )
                            for key, item in _ITEMS.items()
                        },
                    },
                    _check_timeline,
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
        self._old: dict[str, dict[str, Any]] = {}

    async def async_load(self) -> None:
        """Load the stored timelines, or those of an earlier version."""
        if (data := await self._store.async_load()) is not None:
            self._profiles = data["profiles"]
            self._old = data.get("not_converted", {})
            return
        for key in _OLD_STORAGE_KEYS:
            old: Store[dict[str, Any]] = Store(self._hass, _STORAGE_VERSION, key)
            if (data := await old.async_load()) is not None:
                self._old = data["profiles"]
                return

    async def async_convert(
        self,
        entry_id: str,
        convert: Callable[[dict[str, Any]], dict[str, Any]],
    ) -> None:
        """Convert the timelines that an earlier version has stored for a profile."""
        if (old := self._old.pop(entry_id, None)) is None:
            return
        profile = {**old, "timelines": [convert(t) for t in old["timelines"]]}
        self._profiles[entry_id] = PROFILE_SCHEMA(profile)
        await self._async_save()

    async def _async_save(self) -> None:
        data: dict[str, Any] = {"profiles": self._profiles}
        if self._old:
            # Of profiles that aren't loaded, e.g. because they are disabled.
            data["not_converted"] = self._old
        await self._store.async_save(data)

    @callback
    def get(self, entry_id: str) -> dict[str, Any] | None:
        """Return the timelines of a profile; None if it has none."""
        return self._profiles.get(entry_id)

    async def async_set(self, entry_id: str, profile: dict[str, Any] | None) -> None:
        """Validate, store and apply the timelines of a profile."""
        if profile is not None:
            profile = PROFILE_SCHEMA(profile)
        if not profile or not profile["timelines"]:
            self._old.pop(entry_id, None)
            if self._profiles.pop(entry_id, None) is None:
                return
        else:
            self._profiles[entry_id] = profile
        await self._async_save()
        async_dispatcher_send(self._hass, SIGNAL_TIMELINE.format(entry_id))


async def async_get_timeline_store(hass: HomeAssistant) -> TimelineStore:
    """Return the store, loading it the first time."""
    if (store := hass.data.get(TIMELINE_STORE)) is None:
        store = TimelineStore(hass)
        await store.async_load()
        # Another profile may have been set up in the meantime.
        store = hass.data.setdefault(TIMELINE_STORE, store)
    return store
