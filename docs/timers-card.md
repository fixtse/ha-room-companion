# Timers card

Show every timer of a panel or knob on a Home Assistant dashboard without
picking the timers one by one.

## The `<panel> timers` sensor

Each Room Companion entry has a **`<panel> timers`** sensor, for example
`sensor.bedroom_panel_timers`. It merges every timer of the entry's **Timer
feeds** (the same list as the device's Timers section): Zero profiles, voice
satellites' `*_timer_feed` sensors and other sensors in the
[timer feed format](display-feeds.md). Add or remove feeds in either place and
the sensor follows.

- **State**: the number of timers.
- **`timers`** attribute, ringing first, then running by end time, then paused.
  Each row has `label`, `status` (`active`, `paused` or `ringing`), `duration`
  and `remaining` (`H:MM:SS`), `fire_time` (Unix seconds, running timers),
  `local_time_iso`, and `feed_source` (its feed sensor). Zero timers add
  `control_entity` and `timer_id` (for `assistant_zero.control_timer`); voice
  satellite timers add `stop_button` (their **Stop timer alarm** button).
- **`feeds`** and **`available_feeds`**: the selected feeds, and those that
  currently report valid data.

Timers that exist only on the device (Home Assistant `timer.*` helpers, Google
Home timer sensors, the panel's own Assist timers) are not feeds and are not
listed. Use Home Assistant's own cards for `timer.*` helpers.

## The card

The integration serves and loads the card; there is no resource to add (after
installing or updating, reload the dashboard page once). Add it from the card
picker (**Room Companion timers**) or in YAML:

```yaml
type: custom:room-companion-timers-card
entity: sensor.bedroom_panel_timers
title: Kitchen timers   # optional; defaults to the sensor's name
hide_empty: true        # optional; hide the card while no timer runs
```

Each timer shows a ring with the time left, a live countdown, and its end time
or *Paused* / *Time is up*. Zero timers get **Pause/Resume**, **+1 minute** and
**Cancel**; a ringing voice satellite timer gets **Stop** (when its Stop timer
alarm button exists). Other satellite timers are shown without controls.
