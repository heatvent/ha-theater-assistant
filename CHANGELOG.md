# Changelog

## 1.0.3 - 2026-11-27

- A device that HA never powers can still be watched: its `power.state` template is shown as its on/off (e.g. the Plex PC from `binary_sensor.plex_pc`). It is still never turned on or off.
- Entities named in templates (power state, ready, degraded, external users) are now followed too, so a change to them updates the room and device sensors at once.
- The example house watches the Plex PC through `binary_sensor.plex_pc`.

## 1.0.2 - 2026-11-27

- Every run shows each device's power step: "already" for a device that was on (e.g. a receiver turned on by the TV over CEC), and the power-on extras (such as the Fire TV WAKEUP) as their own step.
- Entity names are no longer doubled: "Living Room", "Living Room AV status", "Living Room Activity". Entity ids don't change.
- `sensor.theater_assistant_devices` shows `on: null` for devices whose power is only assumed (no HA control, never powered, or not trusted).

## 1.0.1 - 2026-11-27

- An import, or several quick edits, reloads the integration once, a second after the last change. It used to reload after every added device and room, logging "config is not usable" for each half-built house on the way.

## 1.0.0 - 2026-11-27

- First release: devices, rooms and the cables between them, as config subentries or imported from YAML (`theater_assistant.import_config`).
- Watch: path from the source to the room's display, power in order (`cec_order: sink_input_first`, `wake: last`), inputs read back and only sent if different, with retries, and per-input extras such as sound mode.
- Room off and release: shared devices stay on while any room's path uses them, or an external user such as a music zone is active. Busy devices are turned off in the background, and `unroute_on_release` moves matrix outputs away from a source.
- State worked out from the devices, never stored: room on/off, current source, and who uses what.
- A TV that reports no input (starting, home screen, an app) is "unknown": the room keeps its last traced path, nothing is released for it, and the room status doesn't change.
- Inputs can be `always_select` (no known read-back value) and accept `aliases`; actions can have a `condition` template.
- Per room: `media_player.ta_<room>`, `sensor.ta_<room>_av_status` and `select.ta_<room>_activity`, plus `sensor.theater_assistant_devices`.
- Actions: watch, room_off, activity (multi-room, with mute), all_off, release, plan (dry run) and import_config. The event `theater_assistant_room_changed` fires on every room change.
