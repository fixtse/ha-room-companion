"""Translate configured device feeds into Home Assistant sensors."""
from __future__ import annotations

import json
from datetime import datetime, timedelta

from homeassistant.components.sensor import SensorEntity
from homeassistant.core import Event, EventStateChangedData, State, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_state_change_event

from . import RoomCompanionConfigEntry
from .const import CONF_ASSIST_FEEDS, CONF_TIMER_FEEDS

ASSIST_STATES = {"listening", "transcribed", "speaking", "idle", "error"}
TIMER_STATES = {"active", "paused", "ringing"}


def _seconds(value: object) -> bool:
    return type(value) is int and 0 <= value <= 31_536_000


def _clock(seconds: int) -> str:
    return f"{seconds // 3600}:{seconds // 60 % 60:02}:{seconds % 60:02}"


def _assist(payload: dict) -> tuple[str, dict] | None:
    state, sequence, text = payload.get("state"), payload.get("sequence"), payload.get("text")
    if not isinstance(state, str) or state not in ASSIST_STATES:
        return None
    if type(sequence) is not int or not 0 <= sequence <= 0xFFFFFFFF or not isinstance(text, str):
        return None
    return state, {"sequence": sequence, "text": text}


def _timers(payload: dict, observed: datetime) -> tuple[str, dict] | None:
    rows = payload.get("timers")
    if not isinstance(rows, list) or len(rows) > 8:
        return None
    timers = []
    for row in rows:
        if not isinstance(row, dict):
            return None
        name, status = row.get("name"), row.get("state")
        duration, remaining = row.get("duration"), row.get("remaining")
        if (not isinstance(name, str) or not isinstance(status, str) or status not in TIMER_STATES
                or not _seconds(duration) or not _seconds(remaining)):
            return None
        timers.append((status, remaining, name, duration))
    rank = {"ringing": 0, "active": 1, "paused": 2}
    timers.sort(key=lambda timer: (rank[timer[0]], timer[1]))
    attributes = []
    for status, remaining, name, duration in timers:
        end = observed + timedelta(seconds=remaining) if status != "paused" else None
        attributes.append({
            "label": name, "status": status, "duration": _clock(duration), "remaining": _clock(remaining),
            "fire_time": end.timestamp() if end else None,
            "local_time_iso": end.isoformat() if end else None,
        })
    status, remaining, name, duration = timers[0] if timers else ("idle", 0, "", 0)
    count = payload.get("count", len(timers))
    if type(count) is not int or count < len(timers):
        return None
    return status, {"name": name, "duration": duration, "remaining": remaining,
                    "count": count, "timers": attributes}


async def async_setup_entry(hass, entry: RoomCompanionConfigEntry, async_add_entities) -> None:
    """Create one readable entity per source selected for this panel."""
    async_add_entities([
        DisplayFeed(entry, source, kind)
        for option, kind in ((CONF_TIMER_FEEDS, "timers"), (CONF_ASSIST_FEEDS, "assist"))
        for source in dict.fromkeys(entry.options.get(option, []))
    ])


class DisplayFeed(SensorEntity):
    """A live projection of an ordinary device sensor."""

    _attr_should_poll = False

    def __init__(self, entry: RoomCompanionConfigEntry, source: str, kind: str) -> None:
        self._entry = entry
        self._source = source
        self._kind = kind
        self._attr_unique_id = f"{entry.entry_id}:{kind}:{source}"
        source_name = source.split(".", 1)[-1].replace("_", " ")
        self._attr_name = f"{entry.title} {source_name} {'countdown' if kind == 'timers' else 'activity'}"
        self._attr_icon = "mdi:timer-outline" if kind == "timers" else "mdi:message-processing-outline"

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        target = self._entry.runtime_data.assist_entities if self._kind == "assist" else self._entry.runtime_data.timer_entities
        if self.entity_id not in target:
            target.append(self.entity_id)
        self.async_on_remove(async_track_state_change_event(self.hass, self._source, self._changed))
        self._read(self.hass.states.get(self._source))

    @callback
    def _changed(self, event: Event[EventStateChangedData]) -> None:
        self._read(event.data["new_state"])
        self.async_write_ha_state()

    @callback
    def _read(self, source: State | None) -> None:
        result = None
        if source is not None:
            registered = er.async_get(self.hass).async_get(self._source)
            if self._kind == "timers" and registered and registered.platform == "assistant_zero":
                timers = source.attributes.get("timers")
                if source.state in TIMER_STATES | {"idle"} and isinstance(timers, list):
                    result = source.state, {
                        **{key: source.attributes[key] for key in ("name", "duration", "remaining", "count")},
                        "timers": [{**timer, "control_entity": self._source} for timer in timers],
                    }
            else:
                try:
                    payload = json.loads(source.state)
                except (ValueError, RecursionError):
                    payload = None
                if isinstance(payload, dict) and "schema" not in payload:
                    result = _assist(payload) if self._kind == "assist" else _timers(payload, source.last_updated)
                if result is not None:
                    state, attributes = result
                    if self._kind == "assist":
                        attributes["activity"] = {"state": state, **attributes, "source": self._source}
                    elif self._source.endswith("_timer_feed"):
                        for timer in attributes["timers"]:
                            timer["source"] = self._source
        if result is not None and self._kind == "timers":
            # Lets a configuration page map this sensor back to its feed.
            result[1]["feed_source"] = self._source
        self._attr_available = result is not None
        self._attr_native_value, self._attr_extra_state_attributes = result or (None, None)
