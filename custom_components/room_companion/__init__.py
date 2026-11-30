"""Room Companion: the Home Assistant side of ESPHome Room Companion panels.

One config entry per panel. It sends synced lyrics, forwards notifications,
serves the panel's images (covers, blurred backdrops, emoji, icons, glyphs)
locally, finds the live stream of its cameras, and warns when the panel may not call Home Assistant actions.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
import logging
from pathlib import Path
from typing import Any

import voluptuous as vol

from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import EVENT_HOMEASSISTANT_STOP, EVENT_SERVICE_REGISTERED, STATE_UNAVAILABLE, Platform
from homeassistant.core import (
    Event,
    EventStateChangedData,
    HomeAssistant,
    ServiceCall,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import ServiceValidationError, Unauthorized
from homeassistant.helpers import config_validation as cv, entity_registry as er, issue_registry as ir
from homeassistant.helpers.event import async_call_later, async_track_state_change_event, async_track_time_interval
from homeassistant.helpers.typing import ConfigType
from homeassistant.loader import async_get_integration

from . import panel
from .assets import AssetStore, AssetView, InfoView
from .cameras import Cameras, Snapshots
from .const import (
    ACTION_SET_COMPANION,
    ACTION_SET_FEEDS,
    ACTION_SET_LYRICS_OFFSET,
    ACTION_SET_TIMER_SOURCES,
    LYRICS_REQUEST_EVENT,
    CONF_BASE_URL,
    CONF_KDE,
    CONF_KDE_DEVICES,
    CONF_LYRICS,
    CONF_MEDIA_PLAYERS,
    CONF_PREFIX,
    CONF_TIMER_FEEDS,
    CONF_TIMEOUT,
    CONF_TOKEN,
    DEFAULT_TIMEOUT,
    DOMAIN,
    ESPHOME_DOMAIN,
    URL_BASE,
)
from .lyrics import PanelLyrics
from .notifications import Messenger, internal_url

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [Platform.NOTIFY, Platform.NUMBER, Platform.SENSOR]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
CHECK_INTERVAL = timedelta(minutes=5)
ANNOUNCE_DELAY = 2  # Seconds after the panel's last action registration.

ATTR_PANEL = "panel"
SERVICE_SHOW_MESSAGE = "show_message"
SERVICE_NOTIFICATION_DEVICES = "notification_devices"
SERVICE_DISMISS_MESSAGE = "dismiss_message"
SERVICE_RESEND_LYRICS = "resend_lyrics"
SERVICE_PLAY_CAMERA_AUDIO = "play_camera_audio"
SERVICE_SET_TIMER_FEEDS = "set_timer_feeds"
# The dashboard card (www/), served by the integration and loaded on every dashboard.
CARD_URL = "/room_companion_static/room-companion-timers-card.js"
CARD_FILE = Path(__file__).parent / "www" / "room-companion-timers-card.js"


@dataclass
class RoomCompanionData:
    """Runtime state of one panel."""

    prefix: str
    base: str | None
    messenger: Messenger
    lyrics: PanelLyrics
    offset_ms: int = 0  # Lyrics sync correction (number entity).
    assist_entities: list[str] = field(default_factory=list)
    timer_entities: list[str] = field(default_factory=list)
    unsubs: list[Any] = field(default_factory=list)
    announce: Any = None  # Coroutine function: tell the panel its assets and feeds again.


type RoomCompanionConfigEntry = ConfigEntry[RoomCompanionData]


def _store(hass: HomeAssistant) -> AssetStore:
    return hass.data[DOMAIN]["store"]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the asset views and services once."""
    store = AssetStore(hass)
    cams = Cameras(hass)
    snapshots = Snapshots(hass, cams)
    hass.data[DOMAIN] = {"store": store, "cameras": cams, "snapshots": snapshots}
    hass.http.register_view(InfoView())
    hass.http.register_view(AssetView(store, cams, snapshots))
    await hass.http.async_register_static_paths([StaticPathConfig(CARD_URL, str(CARD_FILE), cache_headers=False)])
    if "frontend" in hass.config.components:
        from homeassistant.components.frontend import add_extra_js_url

        # The version busts browser caches after an update.
        version = (await async_get_integration(hass, DOMAIN)).version
        add_extra_js_url(hass, f"{CARD_URL}?v={version}")

    async def _stop(_: Event) -> None:
        await snapshots.async_stop()

    hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _stop)

    def _entries(call: ServiceCall) -> list[RoomCompanionConfigEntry]:
        ids = call.data[ATTR_PANEL]
        entries = []
        for entry_id in [ids] if isinstance(ids, str) else ids:
            entry = hass.config_entries.async_get_entry(entry_id)
            if entry is None or entry.domain != DOMAIN or entry.state is not ConfigEntryState.LOADED:
                raise ServiceValidationError(
                    translation_domain=DOMAIN, translation_key="panel_not_loaded",
                    translation_placeholders={"panel": entry_id},
                )
            entries.append(entry)
        return entries

    async def _require_admin(call: ServiceCall) -> None:
        if call.context.user_id:
            user = await hass.auth.async_get_user(call.context.user_id)
            if user is None or not user.is_active or not user.is_admin:
                raise Unauthorized(context=call.context)

    def _notification_panels() -> dict[str, RoomCompanionConfigEntry]:
        matches = {}
        ambiguous = set()
        for entry in hass.config_entries.async_entries(DOMAIN):
            if entry.state is not ConfigEntryState.LOADED:
                continue
            device_id = panel.find_panel(hass, entry.data[CONF_PREFIX]).device_id
            if not device_id or device_id in ambiguous:
                continue
            if device_id in matches:
                matches.pop(device_id)
                ambiguous.add(device_id)
            else:
                matches[device_id] = entry
        return matches

    async def notification_devices(call: ServiceCall) -> dict[str, list[str]]:
        await _require_admin(call)
        return {"device_ids": sorted(_notification_panels())}

    async def show_message(call: ServiceCall) -> None:
        device_id = call.data.get("device_id")
        if device_id:
            await _require_admin(call)
            entry = _notification_panels().get(device_id)
            if entry is None:
                raise ServiceValidationError("No Room Companion panel matches this ESPHome device")
            entries = [entry]
        else:
            entries = _entries(call)
        for entry in entries:
            sent = await entry.runtime_data.messenger.show(
                call.data.get("title", ""), call.data["message"],
                call.data.get("image_url", ""), call.data.get("timeout"),
            )
            if device_id and not sent:
                raise ServiceValidationError("The Room Companion panel did not accept the message")

    async def dismiss_message(call: ServiceCall) -> None:
        for entry in _entries(call):
            await entry.runtime_data.messenger.dismiss()

    async def resend_lyrics(call: ServiceCall) -> None:
        for entry in _entries(call):
            entry.runtime_data.lyrics.resend()

    async def play_camera_audio(call: ServiceCall) -> None:
        # Called by a panel (its device name in "device") or by anyone (any panel's options).
        device = (call.data.get("device") or "").replace("-", "_")
        loaded = [e for e in hass.config_entries.async_entries(DOMAIN) if e.state is ConfigEntryState.LOADED]
        entry = next((e for e in loaded if e.data[CONF_PREFIX] == device), loaded[0] if loaded else None)
        if entry is None:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="no_panels")
        origin = (asset_base(hass, entry) or "").split(URL_BASE, 1)[0]
        live = await cams.resolve(dict(entry.options), str(entry.data[CONF_TOKEN]), origin,
                                  call.data["camera"], call.data.get("stream"))
        if live is None or not live.audio:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="no_camera_stream",
                translation_placeholders={"camera": call.data["camera"]},
            )
        await hass.services.async_call("media_player", "play_media", {
            "entity_id": call.data["media_player"], "media_content_id": live.audio,
            "media_content_type": "music", "announce": True,
        }, blocking=False)

    async def set_timer_feeds(call: ServiceCall) -> None:
        # Called by a panel's configuration page (its device name in "device")
        # or by anyone with the panel's config entry. Add/remove, not a full
        # list, so a page that has not seen a newer change cannot undo it.
        await _require_admin(call)
        device = (call.data.get("device") or "").replace("-", "_")
        if device:
            entry = next((e for e in hass.config_entries.async_entries(DOMAIN)
                          if e.data[CONF_PREFIX] == device and e.state is ConfigEntryState.LOADED), None)
            if entry is None:
                raise ServiceValidationError(
                    translation_domain=DOMAIN, translation_key="panel_not_loaded",
                    translation_placeholders={"panel": device},
                )
        else:
            entry = _entries(call)[0]
        remove = set(call.data.get("remove", []))
        feeds = [e for e in entry.options.get(CONF_TIMER_FEEDS, []) if e not in remove]
        feeds += [e for e in call.data.get("add", []) if e not in feeds and e not in remove]
        if feeds != list(entry.options.get(CONF_TIMER_FEEDS, [])):
            # The options listener reloads the entry, which announces the new feeds.
            hass.config_entries.async_update_entry(entry, options={**entry.options, CONF_TIMER_FEEDS: feeds})
        else:
            await entry.runtime_data.announce()

    panels = vol.All(cv.ensure_list, [cv.string])
    sensors = vol.All(cv.ensure_list, [cv.entity_domain("sensor")])
    hass.services.async_register(
        DOMAIN, SERVICE_NOTIFICATION_DEVICES, notification_devices,
        schema=vol.Schema({}), supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(DOMAIN, SERVICE_SHOW_MESSAGE, show_message, vol.All(
        vol.Schema({
            vol.Exclusive(ATTR_PANEL, "destination"): panels,
            vol.Exclusive("device_id", "destination"): cv.string,
            vol.Optional("title", default=""): cv.string,
            vol.Required("message"): cv.string,
            vol.Optional("image_url", default=""): cv.string,
            vol.Optional("timeout"): vol.All(vol.Coerce(int), vol.Range(min=0, max=86400)),
        }),
        cv.has_at_least_one_key(ATTR_PANEL, "device_id"),
    ))
    hass.services.async_register(DOMAIN, SERVICE_DISMISS_MESSAGE, dismiss_message,
                                 vol.Schema({vol.Required(ATTR_PANEL): panels}))
    hass.services.async_register(DOMAIN, SERVICE_RESEND_LYRICS, resend_lyrics,
                                 vol.Schema({vol.Required(ATTR_PANEL): panels}))
    hass.services.async_register(DOMAIN, SERVICE_PLAY_CAMERA_AUDIO, play_camera_audio, vol.Schema({
        vol.Required("camera"): cv.entity_domain("camera"),
        vol.Required("media_player"): cv.entity_domain("media_player"),
        vol.Optional("device"): cv.string,
        vol.Optional("stream"): cv.string,
    }))
    hass.services.async_register(DOMAIN, SERVICE_SET_TIMER_FEEDS, set_timer_feeds, vol.All(
        vol.Schema({
            vol.Exclusive(ATTR_PANEL, "destination"): cv.string,
            vol.Exclusive("device", "destination"): cv.string,
            vol.Optional("add", default=[]): sensors,
            vol.Optional("remove", default=[]): sensors,
        }),
        cv.has_at_least_one_key(ATTR_PANEL, "device"),
    ))
    return True


def asset_base(hass: HomeAssistant, entry: ConfigEntry) -> str | None:
    """The base URL of this panel's assets, as the panel reaches it."""
    origin = (entry.options.get(CONF_BASE_URL) or "").strip().rstrip("/") or internal_url(hass)
    if not origin:
        return None
    return f"{origin}{URL_BASE}/{entry.data[CONF_TOKEN]}"


@callback
def _check_actions(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Raise or clear the repair for 'Allow the device to perform Home Assistant actions'."""
    found = panel.find_panel(hass, entry.data[CONF_PREFIX])
    issue = f"allow_actions_{entry.entry_id}"
    if panel.allows_actions(hass, found) is False:
        ir.async_create_issue(
            hass, DOMAIN, issue, is_fixable=False, severity=ir.IssueSeverity.WARNING,
            translation_key="allow_actions", translation_placeholders={"panel": found.name},
        )
    else:
        ir.async_delete_issue(hass, DOMAIN, issue)


async def async_setup_entry(hass: HomeAssistant, entry: RoomCompanionConfigEntry) -> bool:
    """Set up one panel."""
    prefix = entry.data[CONF_PREFIX]
    options = entry.options
    base = asset_base(hass, entry)
    messenger = Messenger(hass, _store(hass), prefix, base,
                          int(options.get(CONF_TIMEOUT, DEFAULT_TIMEOUT)))
    players = list(options.get(CONF_MEDIA_PLAYERS, [])) if options.get(CONF_LYRICS, True) else []
    lyrics = PanelLyrics(hass, prefix, players)
    data = RoomCompanionData(prefix, base, messenger, lyrics)
    entry.runtime_data = data

    lyrics.start()
    if options.get(CONF_KDE, False):
        data.unsubs.append(messenger.listen_kde(list(options.get(CONF_KDE_DEVICES, []))))

    async def announce() -> None:
        """Tell newer firmware where its assets, feeds and lyrics offset are."""
        if base is not None and panel.has_action(hass, prefix, ACTION_SET_COMPANION):
            await panel.call(hass, prefix, ACTION_SET_COMPANION, {"url": base})
        await announce_feeds()
        if data.offset_ms and panel.has_action(hass, prefix, ACTION_SET_LYRICS_OFFSET):
            await panel.call(hass, prefix, ACTION_SET_LYRICS_OFFSET, {"offset_ms": data.offset_ms})

    async def announce_feeds() -> None:
        """The Assist and timer feeds; the firmware ignores an unchanged list."""
        if panel.has_action(hass, prefix, ACTION_SET_FEEDS):
            await panel.call(hass, prefix, ACTION_SET_FEEDS, {
                "assist": ",".join(data.assist_entities),
                "timers": ",".join(data.timer_entities),
            })
        if panel.has_action(hass, prefix, ACTION_SET_TIMER_SOURCES):
            await panel.call(hass, prefix, ACTION_SET_TIMER_SOURCES, {
                "sources": ",".join(dict.fromkeys(options.get(CONF_TIMER_FEEDS, []))),
            })

    data.announce = announce
    found = panel.find_panel(hass, prefix)

    # ESPHome registers the device's actions one by one when it (re)connects,
    # sometimes after its entities are available again: tell it everything
    # once they have all arrived.
    pending: list[Any] = []

    @callback
    def _announce_later(_now: Any) -> None:
        pending.clear()
        hass.async_create_task(announce())

    @callback
    def _actions_registered(event: Event) -> None:
        if event.data.get("domain") != ESPHOME_DOMAIN or not str(event.data.get("service", "")).startswith(prefix + "_"):
            return
        for cancel in pending:
            cancel()
        pending[:] = [async_call_later(hass, ANNOUNCE_DELAY, _announce_later)]

    @callback
    def _cancel_pending() -> None:
        for cancel in pending:
            cancel()

    data.unsubs.append(hass.bus.async_listen(EVENT_SERVICE_REGISTERED, _actions_registered))
    data.unsubs.append(_cancel_pending)

    # The panel opened a player mid-song without lyrics: send them.
    if found.device_id is not None:
        device_id = found.device_id

        @callback
        def _is_this_panel(event_data: Any) -> bool:
            return event_data.get("device_id") == device_id

        @callback
        def _lyrics_requested(event: Event) -> None:
            if options.get(CONF_LYRICS, True):
                lyrics.request(str(event.data.get("entity_id", "")))

        data.unsubs.append(hass.bus.async_listen(
            LYRICS_REQUEST_EVENT, _lyrics_requested, event_filter=_is_this_panel
        ))

    # When the panel comes back (it restarted or reconnected): resend state.
    if found.device_id is not None:
        registry = er.async_get(hass)
        watched = [e.entity_id for e in er.async_entries_for_device(registry, found.device_id)]

        @callback
        def _panel_changed(event: Event[EventStateChangedData]) -> None:
            old, new = event.data["old_state"], event.data["new_state"]
            if (old is None or old.state == STATE_UNAVAILABLE) and new is not None and new.state != STATE_UNAVAILABLE:
                lyrics.resend()
                hass.async_create_task(announce())

        if watched:
            # One entity is enough to see the device come back.
            data.unsubs.append(async_track_state_change_event(hass, watched[:1], _panel_changed))

    @callback
    def _recheck_actions(_now: Any) -> None:
        # A @callback runs on the event loop; a plain lambda would run in a
        # worker thread, where the issue registry must not be changed.
        _check_actions(hass, entry)
        # A missed announcement must not leave the panel without its feeds.
        hass.async_create_task(announce_feeds())

    _check_actions(hass, entry)
    data.unsubs.append(async_track_time_interval(hass, _recheck_actions, CHECK_INTERVAL))
    entry.async_on_unload(entry.add_update_listener(_options_updated))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    await announce()
    return True


async def _options_updated(hass: HomeAssistant, entry: RoomCompanionConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: RoomCompanionConfigEntry) -> bool:
    """Unload one panel."""
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if ok:
        entry.runtime_data.lyrics.stop()
        for unsub in entry.runtime_data.unsubs:
            unsub()
    return ok


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Drop the panel's repair issue."""
    ir.async_delete_issue(hass, DOMAIN, f"allow_actions_{entry.entry_id}")
