"""Translate configured device feeds into Home Assistant sensors."""
from __future__ import annotations

import json
from datetime import datetime, timedelta

from homeassistant.components.sensor import SensorEntity
from homeassistant.core import Event, EventStateChangedData, State, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.util import dt as dt_util

from . import RoomCompanionConfigEntry
from .const import CONF_ASSIST_FEEDS, CONF_PREFIX, CONF_TIMER_FEEDS
from .panel import find_panel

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


def read_timer_feed(hass, source: str, state: State | None) -> tuple[str, dict] | None:
    """A timer feed sensor's state, as the panels read it: (state, attributes) or None."""
    if state is None:
        return None
    registered = er.async_get(hass).async_get(source)
    if registered and registered.platform == "assistant_zero":
        timers = state.attributes.get("timers")
        if state.state not in TIMER_STATES | {"idle"} or not isinstance(timers, list):
            return None
        result = state.state, {
            **{key: state.attributes[key] for key in ("name", "duration", "remaining", "count")},
            "timers": [{**timer, "control_entity": source} for timer in timers],
        }
    else:
        try:
            payload = json.loads(state.state)
        except (ValueError, RecursionError):
            return None
        if not isinstance(payload, dict) or "schema" in payload:
            return None
        result = _timers(payload, state.last_updated)
        if result is None:
            return None
        if source.endswith("_timer_feed"):
            for timer in result[1]["timers"]:
                timer["source"] = source
    # Lets a configuration page map this sensor back to its feed.
    result[1]["feed_source"] = source
    return result


async def async_setup_entry(hass, entry: RoomCompanionConfigEntry, async_add_entities) -> None:
    """Create one readable entity per source selected for this panel, and the panel's timer list."""
    timer_sources = list(dict.fromkeys(entry.options.get(CONF_TIMER_FEEDS, [])))
    async_add_entities([
        DisplayFeed(entry, source, kind)
        for option, kind in ((CONF_TIMER_FEEDS, "timers"), (CONF_ASSIST_FEEDS, "assist"))
        for source in dict.fromkeys(entry.options.get(option, []))
    ] + [PanelTimers(entry, timer_sources)])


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
        if self._kind == "timers":
            result = read_timer_feed(self.hass, self._source, source)
        elif source is not None:
            try:
                payload = json.loads(source.state)
            except (ValueError, RecursionError):
                payload = None
            if isinstance(payload, dict) and "schema" not in payload:
                result = _assist(payload)
            if result is not None:
                state, attributes = result
                attributes["activity"] = {"state": state, **attributes, "source": self._source}
        self._attr_available = result is not None
        self._attr_native_value, self._attr_extra_state_attributes = result or (None, None)


GOOGLE_STATUS = {"set": "active", "running": "active", "active": "active", "paused": "paused", "ringing": "ringing"}


def _helper_row(state: State) -> dict | None:
    """A timer.* helper as a timer row, while it runs or is paused."""
    if state.state not in ("active", "paused"):
        return None
    attributes = state.attributes
    end = dt_util.parse_datetime(str(attributes.get("finishes_at") or "")) if state.state == "active" else None
    row = {
        "label": attributes.get("friendly_name") or state.entity_id, "status": state.state,
        "duration": attributes.get("duration") or "0:00:00", "remaining": attributes.get("remaining") or "0:00:00",
        "fire_time": end.timestamp() if end else None, "local_time_iso": end.isoformat() if end else None,
        "helper": state.entity_id, "feed_source": state.entity_id,
    }
    if end:
        row["remaining"] = _clock(max(0, round((end - dt_util.utcnow()).total_seconds())))
    return row


def _google_rows(state: State) -> list[dict]:
    """A Google Home timers sensor's running, paused and ringing timers."""
    rows = []
    for timer in state.attributes.get("timers") or []:
        if not isinstance(timer, dict) or (status := GOOGLE_STATUS.get(str(timer.get("status")))) is None:
            continue
        row = {**timer, "status": status, "label": timer.get("label") or state.attributes.get("friendly_name") or "",
               "feed_source": state.entity_id}
        if timer.get("timer_id"):
            row["google_entity"] = state.entity_id
        rows.append(row)
    return rows


class PanelTimers(SensorEntity):
    """Every timer the panel shows, in one list, for dashboards.

    Sources: the entry's timer feeds; the panel's own Assist timers (its
    "Timer feed" sensor); and the timer.* helpers and timer sensors registered
    on the panel (its "Timer entities" sensor), read here from Home Assistant.
    The state is the number of timers; the timers attribute lists them, ringing
    first, then running by end time, then paused. Each row names its source
    (feed_source) and how to control it: helper (timer.*), control_entity and
    timer_id (Zero, assistant_zero.control_timer), google_entity and timer_id
    (Google Home), stop_button (a ringing voice satellite or panel timer).
    """

    _attr_should_poll = False
    _attr_icon = "mdi:timer-outline"
    _attr_native_unit_of_measurement = "timers"

    def __init__(self, entry: RoomCompanionConfigEntry, sources: list[str]) -> None:
        self._entry = entry
        self._sources = sources
        self._tracked: tuple[str, ...] = ()
        self._unsub = None
        self._attr_unique_id = f"{entry.entry_id}:panel_timers"
        self._attr_name = f"{entry.title} timers"

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, self._registry_changed))
        self.async_on_remove(self._untrack)
        self._read()

    @callback
    def _untrack(self) -> None:
        if self._unsub:
            self._unsub()
            self._unsub = None

    @callback
    def _registry_changed(self, _event: Event) -> None:
        # The panel's own timer sensors appear when newer firmware connects.
        self._read()
        self.async_write_ha_state()

    @callback
    def _changed(self, _event: Event[EventStateChangedData]) -> None:
        self._read()
        self.async_write_ha_state()

    def _own(self) -> tuple[str | None, str | None]:
        """The panel's "Timer feed" and "Timer entities" sensors."""
        device = find_panel(self.hass, self._entry.data[CONF_PREFIX]).device_id
        if device is None:
            return None, None
        feed = listed = None
        for item in er.async_entries_for_device(er.async_get(self.hass), device):
            if item.domain != "sensor" or item.platform != "esphome":
                continue
            if item.entity_id.endswith("_timer_feed"):
                feed = item.entity_id
            elif item.entity_id.endswith("_timer_entities"):
                listed = item.entity_id
        return feed, listed

    @callback
    def _read(self) -> None:
        own_feed, listing = self._own()
        listed = []
        if listing and (state := self.hass.states.get(listing)) and state.state not in ("unknown", "unavailable"):
            listed = [e for e in dict.fromkeys(state.state.split(",")) if er.valid_entity_id(e)]
        feeds = list(dict.fromkeys(self._sources + ([own_feed] if own_feed else [])))
        entities = [e for e in listed if e not in feeds]
        tracked = tuple(dict.fromkeys(feeds + entities + ([listing] if listing else [])))
        if tracked != self._tracked:
            self._untrack()
            self._tracked = tracked
            if tracked:
                self._unsub = async_track_state_change_event(self.hass, list(tracked), self._changed)

        rows, available = [], []
        for source in feeds:
            result = read_timer_feed(self.hass, source, self.hass.states.get(source))
            if result is None:
                continue
            available.append(source)
            for timer in result[1]["timers"]:
                row = {**timer, "feed_source": source}
                if source.endswith("_timer_feed"):
                    row["stop_button"] = f"button.{source[7:-len('_timer_feed')]}_stop_timer_alarm"
                rows.append(row)
        for entity in entities:
            state = self.hass.states.get(entity)
            if state is None or state.state in ("unknown", "unavailable"):
                continue
            if entity.startswith("timer."):
                if (row := _helper_row(state)) is not None:
                    rows.append(row)
            elif isinstance(state.attributes.get("timers"), list) and "feed_source" not in state.attributes:
                rows.extend(_google_rows(state))
        rank = {"ringing": 0, "active": 1, "paused": 2}
        rows.sort(key=lambda row: (rank.get(row.get("status"), 3), row.get("fire_time") or float("inf")))
        self._attr_native_value = len(rows)
        self._attr_extra_state_attributes = {
            "room_companion_timers": True, "feeds": feeds, "available_feeds": available,
            "timer_entities": entities, "timers": rows,
        }
