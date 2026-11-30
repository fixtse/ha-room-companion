# Timers card

Show every timer of a panel or knob on a Home Assistant dashboard without
picking the timers one by one.

## The `<panel> timers` sensor

Each Room Companion entry has a **`<panel> timers`** sensor, for example
`sensor.bedroom_panel_timers`. It lists every timer the panel shows:

- the entry's **Timer feeds** (the same list as the device's Timers section):
  Zero profiles, voice satellites' `*_timer_feed` sensors and other sensors in
  the [timer feed format](display-feeds.md);
- the panel's own Assist timers, from its **Timer feed** sensor
  (`sensor.<panel>_timer_feed`, panel firmware 2026.11.1.59 or later);
- the Home Assistant `timer.*` helpers and Google Home timer sensors registered
  on the panel (its Timers section or pages), from its **Timer entities**
  diagnostic sensor, read here from Home Assistant.

Add or remove timers in any of these places and the sensor follows.

- **State**: the number of timers.
- **`timers`** attribute, ringing first, then running by end time, then paused.
  Each row has `label`, `status` (`active`, `paused` or `ringing`), `duration`
  and `remaining` (`H:MM:SS`), `fire_time` (Unix seconds, running timers),
  `local_time_iso`, and `feed_source` (its feed sensor). Zero timers add
  `control_entity` and `timer_id` (for `assistant_zero.control_timer`), timer
  helpers add `helper`, Google Home timers add `google_entity` and `timer_id`,
  and voice satellite and panel timers add `stop_button` (their **Stop timer
  alarm** button).
- **`feeds`**, **`available_feeds`** and **`timer_entities`**: the feeds read
  (with the panel's own), those reporting valid data, and the registered
  helpers and timer sensors.

The knob does not publish its own timers yet; its sensor lists its timer feeds.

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
or *Paused* / *Time is up*. Controls:

- Timer helpers and Zero timers: **Pause/Resume**, **+1 minute** (running
  helpers) and **Cancel**.
- Google Home timers: **Cancel** (`google_home.delete_timer`).
- A ringing voice satellite or panel timer: **Stop** (its Stop timer alarm
  button).
- Other voice satellite and panel Assist timers are shown without controls.
