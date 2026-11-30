"""Setup, config flow, services, lyrics and assets."""

from http import HTTPStatus
import io
from unittest.mock import patch

from PIL import Image
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.setup import async_setup_component

from custom_components.room_companion.const import (
    CONF_LYRICS,
    CONF_MEDIA_PLAYERS,
    CONF_PREFIX,
    CONF_TOKEN,
    DOMAIN,
    EMOJI_PNG_URL,
    LRCLIB_URL,
)

from .conftest import PREFIX

TOKEN = "test-token-123"


async def _setup(hass: HomeAssistant, options=None) -> MockConfigEntry:
    await async_setup_component(hass, "http", {})
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=PREFIX, title="Panel",
        data={CONF_PREFIX: PREFIX, CONF_TOKEN: TOKEN}, options=options or {},
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_flow_finds_panel(hass: HomeAssistant, panel_calls) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_PREFIX: PREFIX})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_PREFIX] == PREFIX
    assert len(result["data"][CONF_TOKEN]) >= 24


async def test_flow_without_panels(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_panels"


async def test_show_message_and_notify(hass: HomeAssistant, panel_calls) -> None:
    entry = await _setup(hass)
    await hass.services.async_call(DOMAIN, "show_message", {
        "panel": entry.entry_id, "title": "Hi", "message": "There", "timeout": 5,
        "image_url": "http://example.com/a.png",
    }, blocking=True)
    call = panel_calls[-1]
    assert call.service == f"{PREFIX}_show_message"
    assert call.data["title"] == "Hi" and call.data["timeout_seconds"] == 5
    assert f"/api/room_companion/{TOKEN}/image/" in call.data["image_url"]

    await hass.services.async_call("notify", "send_message", {
        "entity_id": hass.states.async_entity_ids("notify")[0], "message": "Hello",
    }, blocking=True)
    assert panel_calls[-1].data["message"] == "Hello"


async def test_lyrics_sent_on_track(hass: HomeAssistant, panel_calls, aioclient_mock) -> None:
    aioclient_mock.get(LRCLIB_URL, json={"syncedLyrics": "[00:01.00] la"})
    await _setup(hass, {CONF_MEDIA_PLAYERS: ["media_player.spotify"], CONF_LYRICS: True})
    hass.states.async_set("media_player.spotify", "playing", {
        "media_title": "Song", "media_artist": "Band", "media_duration": 200,
    })
    await hass.async_block_till_done()
    sent = [c for c in panel_calls if c.service.endswith("_set_lyrics")]
    assert sent[-1].data == {"entity_id": "media_player.spotify", "title": "Song", "lrc": "[00:01.00] la"}
    assert aioclient_mock.call_count == 1

    hass.states.async_set("media_player.spotify", "off", {})
    await hass.async_block_till_done()
    sent = [c for c in panel_calls if c.service.endswith("_set_lyrics")]
    assert sent[-1].data["lrc"] == "" and sent[-1].data["title"] == ""


async def test_emoji_served_and_cached(hass: HomeAssistant, hass_client_no_auth, aioclient_mock, tmp_path) -> None:
    buffer = io.BytesIO()
    Image.new("RGBA", (128, 128), (255, 200, 0, 255)).save(buffer, "PNG")
    aioclient_mock.get(EMOJI_PNG_URL.format(stem="1f600"), content=buffer.getvalue())
    with patch.object(hass.config, "config_dir", str(tmp_path)):
        await _setup(hass)
        client = await hass_client_no_auth()
        response = await client.get(f"/api/room_companion/{TOKEN}/emoji/1f600.bgra?size=48")
        assert response.status == HTTPStatus.OK
        assert len(await response.read()) == 48 * 48 * 4
        response = await client.get(f"/api/room_companion/{TOKEN}/emoji/1f600.png?size=32")
        assert response.status == HTTPStatus.OK
        assert aioclient_mock.call_count == 1  # The second size came from the disk cache.
        assert (await client.get(f"/api/room_companion/wrong/emoji/1f600.png")).status == HTTPStatus.NOT_FOUND
        assert (await client.get(f"/api/room_companion/{TOKEN}/emoji/..%2Fx.png")).status in (HTTPStatus.BAD_REQUEST, HTTPStatus.NOT_FOUND)
        assert (await client.get(f"/api/room_companion/{TOKEN}/emoji/zz.png")).status == HTTPStatus.NOT_FOUND
        info = await (await client.get(f"/api/room_companion/{TOKEN}/info")).json()
        assert info["api"] == 1


async def test_flow_finds_knob(hass: HomeAssistant, knob_calls) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_PREFIX: "onx2424g013_ab12cd"})
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_announces_assets(hass: HomeAssistant, panel_calls) -> None:
    await _setup(hass)
    sent = [c for c in panel_calls if c.service.endswith("_set_companion")]
    assert sent and sent[-1].data["url"].endswith(f"/api/room_companion/{TOKEN}")


async def test_lyrics_offset_number(hass: HomeAssistant, panel_calls) -> None:
    await _setup(hass)
    entity_id = hass.states.async_entity_ids("number")[0]
    await hass.services.async_call("number", "set_value", {"entity_id": entity_id, "value": 1.5}, blocking=True)
    sent = [c for c in panel_calls if c.service.endswith("_set_lyrics_offset")]
    assert sent[-1].data == {"offset_ms": 1500}
    assert hass.states.get(entity_id).state == "1.5"


async def test_mid_song_request(hass: HomeAssistant, panel_calls, aioclient_mock) -> None:
    """A panel that opens a player mid-song asks for its lyrics."""
    from homeassistant.helpers import device_registry as dr
    from custom_components.room_companion.const import LYRICS_REQUEST_EVENT

    aioclient_mock.get(LRCLIB_URL, json={"syncedLyrics": "[00:01.00] mid"})
    esphome = MockConfigEntry(domain="esphome", data={"device_name": "onx3248g035-dbbc54"})
    esphome.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=esphome.entry_id, identifiers={("esphome", "aa:bb")}, name="ONX3248G035 dbbc54",
        model="ESPHome Room Companion ONX3248G035",
    )
    hass.states.async_set("media_player.radio", "playing", {"media_title": "Song", "media_artist": "Band"})
    await _setup(hass)  # The radio is not one of the configured players.
    hass.bus.async_fire(LYRICS_REQUEST_EVENT, {"device_id": "other", "entity_id": "media_player.radio"})
    await hass.async_block_till_done()
    assert not [c for c in panel_calls if c.service.endswith("_set_lyrics")]
    hass.bus.async_fire(LYRICS_REQUEST_EVENT, {"device_id": device.id, "entity_id": "media_player.radio"})
    await hass.async_block_till_done()
    sent = [c for c in panel_calls if c.service.endswith("_set_lyrics")]
    assert sent[-1].data == {"entity_id": "media_player.radio", "title": "Song", "lrc": "[00:01.00] mid"}


async def test_display_feeds(hass: HomeAssistant, panel_calls) -> None:
    """Expose readable states and attributes from the configured modern feeds."""
    hass.states.async_set("sensor.kitchen_timers", '{"timers":[]}')
    hass.states.async_set("sensor.kitchen_assist", '{"state":"idle","sequence":0,"text":""}')
    entry = await _setup(hass, {
        "timer_feeds": ["sensor.kitchen_timers"],
        "assist_feeds": ["sensor.kitchen_assist"],
    })
    timer = "sensor.panel_kitchen_timers_countdown"
    assist = "sensor.panel_kitchen_assist_activity"
    feeds = [c for c in panel_calls if c.service.endswith("_set_feeds")]
    assert feeds and feeds[-1].data == {"assist": assist, "timers": timer}
    assert hass.states.get(timer).state == "idle"
    assert hass.states.get(assist).attributes["sequence"] == 0
    hass.states.async_set("sensor.kitchen_timers", '{"timers":[{"name":"Tea","state":"active","duration":240,"remaining":239}]}')
    hass.states.async_set("sensor.kitchen_assist", '{"state":"speaking","sequence":2,"text":"Ready"}')
    await hass.async_block_till_done()
    assert hass.states.get(timer).state == "active"
    attributes = hass.states.get(timer).attributes
    assert attributes["remaining"] == 239
    assert attributes["timers"][0]["remaining"] == "0:03:59"
    assert attributes["timers"][0]["local_time_iso"]
    assert attributes["feed_source"] == "sensor.kitchen_timers"
    assert hass.states.get(assist).state == "speaking"
    assert hass.states.get(assist).attributes["text"] == "Ready"
    assert hass.states.get(assist).attributes["activity"] == {
        "state": "speaking", "sequence": 2, "text": "Ready", "source": "sensor.kitchen_assist",
    }
    for entity, payload in (
        ("sensor.kitchen_timers", '{"schema":"onx.timer.v1","state":"idle","timers":[]}'),
        ("sensor.kitchen_assist", '{"schema":"onx.assist.v1","e":"idle","n":2,"t":""}'),
    ):
        hass.states.async_set(entity, payload)
    await hass.async_block_till_done()
    assert hass.states.get(timer).state == "unavailable"
    assert hass.states.get(assist).state == "unavailable"
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_zero_profile_timer_feed(hass: HomeAssistant, panel_calls) -> None:
    """Only the selected Zero profile is sent to a panel, with action identity."""
    from homeassistant.helpers import entity_registry as er

    registry = er.async_get(hass)
    source = registry.async_get_or_create("sensor", "assistant_zero", "profile-one", suggested_object_id="zero_maria_timers")
    other = registry.async_get_or_create("sensor", "assistant_zero", "profile-two", suggested_object_id="zero_alex_timers")
    row = {"timer_id": "11111111-1111-4111-8111-111111111111", "label": "Tea", "status": "paused",
           "duration": "0:10:00", "remaining": "0:02:00", "fire_time": None, "local_time_iso": None}
    attributes = {"name": "Tea", "duration": 600, "remaining": 120, "count": 1, "timers": [row]}
    hass.states.async_set(source.entity_id, "paused", attributes)
    hass.states.async_set(other.entity_id, "paused", {**attributes, "name": "Private"})
    entry = await _setup(hass, {"timer_feeds": [source.entity_id]})
    feed = "sensor.panel_zero_maria_timers_countdown"
    calls = [call for call in panel_calls if call.service.endswith("_set_feeds")]
    assert calls[-1].data["timers"] == feed
    assert hass.states.get(feed).attributes["timers"] == [{**row, "control_entity": source.entity_id}]
    assert hass.states.get(feed).attributes["feed_source"] == source.entity_id
    hass.states.async_set(source.entity_id, "unavailable")
    await hass.async_block_till_done()
    assert hass.states.get(feed).state == "unavailable"
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_set_timer_feeds_from_panel(hass: HomeAssistant, panel_calls) -> None:
    """A panel's Timers section adds and removes feeds; options and the panel follow."""
    import pytest
    from homeassistant.exceptions import ServiceValidationError

    hass.states.async_set("sensor.kitchen_timers", '{"timers":[]}')
    hass.states.async_set("sensor.office_timers", '{"timers":[]}')
    entry = await _setup(hass, {"timer_feeds": ["sensor.kitchen_timers"]})
    sources = [c for c in panel_calls if c.service.endswith("_set_timer_sources")]
    assert sources[-1].data == {"sources": "sensor.kitchen_timers"}

    await hass.services.async_call(DOMAIN, "set_timer_feeds", {
        "device": PREFIX.replace("_", "-"), "add": ["sensor.office_timers"],
    }, blocking=True)
    await hass.async_block_till_done()
    assert entry.options["timer_feeds"] == ["sensor.kitchen_timers", "sensor.office_timers"]
    sources = [c for c in panel_calls if c.service.endswith("_set_timer_sources")]
    assert sources[-1].data == {"sources": "sensor.kitchen_timers,sensor.office_timers"}
    feeds = [c for c in panel_calls if c.service.endswith("_set_feeds")]
    assert feeds[-1].data["timers"].split(",") == [
        "sensor.panel_kitchen_timers_countdown", "sensor.panel_office_timers_countdown"]

    await hass.services.async_call(DOMAIN, "set_timer_feeds", {
        "panel": entry.entry_id, "remove": ["sensor.kitchen_timers"],
    }, blocking=True)
    await hass.async_block_till_done()
    assert entry.options["timer_feeds"] == ["sensor.office_timers"]
    sources = [c for c in panel_calls if c.service.endswith("_set_timer_sources")]
    assert sources[-1].data == {"sources": "sensor.office_timers"}

    # Unchanged: the panel is told the current list again (its page may be stale).
    count = len(sources)
    await hass.services.async_call(DOMAIN, "set_timer_feeds", {
        "device": PREFIX, "add": ["sensor.office_timers"],
    }, blocking=True)
    await hass.async_block_till_done()
    assert len([c for c in panel_calls if c.service.endswith("_set_timer_sources")]) == count + 1

    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "set_timer_feeds", {
            "device": "other_panel", "add": ["sensor.office_timers"],
        }, blocking=True)
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_panel_timers_sensor(hass: HomeAssistant, hass_client_no_auth, panel_calls) -> None:
    """One sensor lists every timer of the panel's feeds, with how to control each."""
    from homeassistant.helpers import entity_registry as er

    registry = er.async_get(hass)
    zero = registry.async_get_or_create("sensor", "assistant_zero", "profile-one", suggested_object_id="zero_maria_timers")
    row = {"timer_id": "11111111-1111-4111-8111-111111111111", "label": "Bread", "status": "paused",
           "duration": "0:10:00", "remaining": "0:04:00", "fire_time": None, "local_time_iso": None}
    hass.states.async_set(zero.entity_id, "paused", {"name": "Bread", "duration": 600, "remaining": 240, "count": 1,
                                                     "timers": [row]})
    hass.states.async_set("sensor.kitchen_timer_feed",
                          '{"timers":[{"name":"Tea","state":"active","duration":240,"remaining":120}]}')
    entry = await _setup(hass, {"timer_feeds": [zero.entity_id, "sensor.kitchen_timer_feed", "sensor.missing"]})
    state = hass.states.get("sensor.panel_timers")
    assert state.state == "2"
    attributes = state.attributes
    assert attributes["room_companion_timers"] is True
    assert attributes["available_feeds"] == [zero.entity_id, "sensor.kitchen_timer_feed"]
    tea, bread = attributes["timers"]
    assert tea["label"] == "Tea" and tea["status"] == "active" and tea["fire_time"]
    assert tea["stop_button"] == "button.kitchen_stop_timer_alarm"
    assert tea["feed_source"] == "sensor.kitchen_timer_feed"
    assert bread == {**row, "control_entity": zero.entity_id, "feed_source": zero.entity_id}
    hass.states.async_set("sensor.kitchen_timer_feed", '{"timers":[]}')
    await hass.async_block_till_done()
    assert hass.states.get("sensor.panel_timers").state == "1"
    # The dashboard card is served by the integration.
    client = await hass_client_no_auth()
    response = await client.get("/room_companion_static/room-companion-timers-card.js")
    assert response.status == 200
    assert "room-companion-timers-card" in await response.text()
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_panel_timers_from_the_panel(hass: HomeAssistant, panel_calls) -> None:
    """The panel's own Assist timers and the helpers and Google timers registered on it."""
    from datetime import timedelta

    from homeassistant.helpers import device_registry as dr, entity_registry as er
    from homeassistant.util import dt as dt_util

    esphome = MockConfigEntry(domain="esphome", data={"device_name": PREFIX.replace("_", "-")})
    esphome.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(config_entry_id=esphome.entry_id,
                                                    identifiers={("esphome", "aa:bb")}, name="Kitchen display")
    entities = er.async_get(hass)
    entities.async_get_or_create("sensor", "esphome", "feed", device_id=device.id,
                                 suggested_object_id="kitchen_display_timer_feed")
    entities.async_get_or_create("sensor", "esphome", "listed", device_id=device.id,
                                 suggested_object_id="kitchen_display_timer_entities")
    end = dt_util.utcnow() + timedelta(minutes=3)
    hass.states.async_set("sensor.kitchen_display_timer_feed",
                          '{"count":1,"timers":[{"name":"Eggs","state":"ringing","duration":300,"remaining":0}]}')
    hass.states.async_set("timer.pasta", "active", {"friendly_name": "Pasta", "duration": "0:10:00",
                                                    "remaining": "0:10:00", "finishes_at": end.isoformat()})
    hass.states.async_set("timer.idle", "idle", {"duration": "0:05:00"})
    hass.states.async_set("sensor.living_timers", "2026-11-30T18:00:00+00:00", {"friendly_name": "Living timers", "timers": [
        {"timer_id": "g1", "label": "Oven", "status": "set", "duration": "0:20:00", "remaining": "0:12:00",
         "fire_time": end.timestamp() + 600, "local_time_iso": None},
        {"timer_id": "g2", "label": "Done", "status": "none"},
    ]})
    hass.states.async_set("sensor.kitchen_display_timer_entities", "timer.pasta,timer.idle,sensor.living_timers")
    entry = await _setup(hass)
    state = hass.states.get("sensor.panel_timers")
    eggs, pasta, oven = state.attributes["timers"]
    assert state.state == "3"
    assert eggs["label"] == "Eggs" and eggs["status"] == "ringing"
    assert eggs["stop_button"] == "button.kitchen_display_stop_timer_alarm"
    assert pasta["helper"] == "timer.pasta" and pasta["status"] == "active" and pasta["fire_time"] == end.timestamp()
    assert oven["google_entity"] == "sensor.living_timers" and oven["status"] == "active"
    assert state.attributes["timer_entities"] == ["timer.pasta", "timer.idle", "sensor.living_timers"]
    # The list follows the panel's registrations and the entities' states.
    hass.states.async_set("timer.pasta", "paused", {"friendly_name": "Pasta", "duration": "0:10:00", "remaining": "0:04:00"})
    await hass.async_block_till_done()
    assert [t["status"] for t in hass.states.get("sensor.panel_timers").attributes["timers"]] == ["ringing", "active", "paused"]
    hass.states.async_set("sensor.kitchen_display_timer_entities", "timer.pasta")
    hass.states.async_set("sensor.kitchen_display_timer_feed", '{"count":0,"timers":[]}')
    await hass.async_block_till_done()
    assert hass.states.get("sensor.panel_timers").state == "1"
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_feeds_resent_when_the_panel_registers_its_actions(hass: HomeAssistant) -> None:
    """A panel that reconnects (new firmware) gets its feeds once ESPHome registers its actions."""
    from datetime import timedelta

    from homeassistant.core import ServiceCall
    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import async_fire_time_changed

    hass.states.async_set("sensor.kitchen_timers", '{"timers":[]}')
    calls: list[ServiceCall] = []

    async def record(call: ServiceCall) -> None:
        calls.append(call)

    # Set up while the panel is offline: nothing can be sent.
    entry = await _setup(hass, {"timer_feeds": ["sensor.kitchen_timers"]})
    assert not calls
    for action in ("show_message", "set_companion", "set_feeds", "set_timer_sources"):
        hass.services.async_register("esphome", f"{PREFIX}_{action}", record)
    await hass.async_block_till_done()
    assert not calls, "Wait until every action is registered"
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=3))
    await hass.async_block_till_done()
    sent = {call.service.removeprefix(PREFIX + "_"): call.data for call in calls}
    assert sent["set_feeds"]["timers"] == "sensor.panel_kitchen_timers_countdown"
    assert sent["set_timer_sources"] == {"sources": "sensor.kitchen_timers"}
    assert await hass.config_entries.async_unload(entry.entry_id)



async def test_show_message_by_esphome_device(hass: HomeAssistant, panel_calls) -> None:
    """Resolve the exact ESPHome device, even with its notify entity disabled."""
    import pytest
    from homeassistant.auth.const import GROUP_ID_ADMIN, GROUP_ID_USER
    from homeassistant.core import Context
    from homeassistant.exceptions import ServiceValidationError, Unauthorized
    from homeassistant.helpers import device_registry as dr, entity_registry as er

    esphome = MockConfigEntry(domain="esphome", data={"device_name": PREFIX.replace("_", "-")})
    esphome.add_to_hass(hass)
    registry = dr.async_get(hass)
    device = registry.async_get_or_create(config_entry_id=esphome.entry_id,
                                          identifiers={("esphome", "aa:bb")}, name="Kitchen display")
    await _setup(hass)
    entities = er.async_get(hass)
    notify = entities.async_get_entity_id("notify", DOMAIN, f"{PREFIX}_notify")
    entities.async_update_entity(notify, disabled_by=er.RegistryEntryDisabler.USER)
    hass.states.async_remove(notify)
    admin = await hass.auth.async_create_user("Panel administrator", group_ids=[GROUP_ID_ADMIN])
    context = Context(user_id=admin.id)
    devices = await hass.services.async_call(DOMAIN, "notification_devices", {},
                                              blocking=True, return_response=True, context=context)
    assert devices == {"device_ids": [device.id]}
    await hass.services.async_call(DOMAIN, "show_message", {"device_id": device.id, "message": "Tea is ready"},
                                   blocking=True, context=context)
    assert panel_calls[-1].service == f"{PREFIX}_show_message"
    assert panel_calls[-1].data["message"] == "Tea is ready"
    count = len(panel_calls)
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "show_message", {"device_id": "0" * 32, "message": "No"},
                                       blocking=True, context=context)
    ordinary = await hass.auth.async_create_user("Ordinary user", group_ids=[GROUP_ID_USER])
    with pytest.raises(Unauthorized):
        await hass.services.async_call(DOMAIN, "show_message", {"device_id": device.id, "message": "No"},
                                       blocking=True, context=Context(user_id=ordinary.id))
    assert len(panel_calls) == count
    hass.services.async_remove("esphome", f"{PREFIX}_show_message")
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "show_message", {"device_id": device.id, "message": "Offline"},
                                       blocking=True, context=context)
