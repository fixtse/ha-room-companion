# Timer and Assist display feeds

In the panel’s Room Companion integration options, choose **Timer feeds** or
**Assist activity feeds**. Choose a sensor published by another device. The
integration creates a readable sensor for each selection. The publisher only
needs to report sensor states, for example through ESPHome's native API.

## Timer feed

An idle feed is `{"timers":[]}`. A running feed could publish:

```json
{"timers":[{"name":"Tea","state":"active","duration":240,"remaining":239}]}
```

Each timer has a name, a state (`active`, `paused`, or `ringing`), and
integer durations in seconds. Send up to eight entries, with an optional
`count` if the feed omits some timers. ESPHome publishers must keep the
encoded state within Home Assistant's 255-character state limit.

The Room Companion sensor shows the state of the next timer, or `idle`.
Its `name`, `duration`, `remaining`, `count`, and `timers` attributes
carry the details, and `feed_source` names the selected feed sensor. The timer list uses the external timer format supported by
the panel, including a deadline for running timers. The integration sends
the resulting sensors to the panel; nothing needs registering there.

The panel's and the knob's configuration pages show the same timer feeds in
their **Timers** section. Adding a feed sensor there (**Add timer**) or removing
it changes this option through the `room_companion.set_timer_feeds` action, and
feeds chosen here appear there. The panel shows up to four timer feeds.

## Assist activity feed

```json
{"state":"transcribed","sequence":12,"text":"Turn on the lights"}
```

States are `listening`, `transcribed`, `speaking`, `idle`, or `error`.
Advance the sequence for each event, even if the text repeats. The Home
Assistant activity sensor exposes the phase as its state, with `sequence`
and `text` attributes. An `activity` attribute publishes the phase, sequence,
text, and source entity ID together so a panel receives a complete update.
Select the resulting activity sensor under **Device settings → Assist** on
firmware that supports attribute-based Assist subscriptions.

Invalid or unavailable sources make the resulting sensor unavailable.
