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
carry the details. The timer list uses the external timer format supported by
the panel, including a deadline for running timers. Register this resulting
sensor under **Timers → Add timer** on the panel.

## Assist activity feed

```json
{"state":"transcribed","sequence":12,"text":"Turn on the lights"}
```

States are `listening`, `transcribed`, `speaking`, `idle`, or `error`.
Advance the sequence for each event, even if the text repeats. The Home
Assistant activity sensor exposes the phase as its state, with `sequence`
and `text` attributes. Panel firmware needs attribute-based Assist
subscriptions to use this resulting activity sensor.

Invalid or unavailable sources make the resulting sensor unavailable.
