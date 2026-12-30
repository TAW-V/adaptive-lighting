"""Select which keyframe timeline a profile follows.

Only profiles that have timelines get this entity.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.components.select import SelectEntity
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from .const import CONF_NAME, DOMAIN
from .switch import validate
from .timeline import SELECT_AUTOMATIC, SELECT_SUN
from .timeline_store import SIGNAL_TIMELINE, TIMELINE_STORE

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddEntitiesCallback

    from .timeline_store import TimelineStore


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Add the select entity once the profile has timelines."""
    store: TimelineStore = hass.data[TIMELINE_STORE]
    current: TimelineSelect | None = None

    @callback
    def _update() -> None:
        nonlocal current
        if store.get(config_entry.entry_id) is None:
            if current is not None:
                er.async_get(hass).async_remove(current.entity_id)
                current = None
        elif current is None:
            current = TimelineSelect(store, config_entry)
            async_add_entities([current])
        elif current.hass is not None:
            current.async_write_ha_state()

    config_entry.async_on_unload(
        async_dispatcher_connect(
            hass,
            SIGNAL_TIMELINE.format(config_entry.entry_id),
            _update,
        ),
    )
    _update()


class TimelineSelect(SelectEntity):
    """Follow the weekdays, always use one timeline, or use the sun curve."""

    _attr_should_poll = False
    _attr_has_entity_name = True
    _attr_translation_key = "timeline"
    _attr_icon = "mdi:chart-timeline-variant"

    def __init__(self, store: TimelineStore, config_entry: ConfigEntry) -> None:
        """Initialize the select."""
        self._store = store
        self._entry_id = config_entry.entry_id
        name = validate(config_entry)[CONF_NAME]
        self._attr_unique_id = f"{name}_timeline"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, name)},
            name=f"Adaptive Lighting: {name}",
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def options(self) -> list[str]:
        """Return the choices."""
        profile = self._store.get(self._entry_id) or {"timelines": []}
        names = [timeline["name"] for timeline in profile["timelines"]]
        return [SELECT_AUTOMATIC, *names, SELECT_SUN]

    @property
    def current_option(self) -> str | None:
        """Return the current choice."""
        profile = self._store.get(self._entry_id)
        return profile["selection"] if profile else None

    async def async_select_option(self, option: str) -> None:
        """Change the choice."""
        if (profile := self._store.get(self._entry_id)) is not None:
            await self._store.async_set(
                self._entry_id,
                {**profile, "selection": option},
            )
