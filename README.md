# Theater Assistant

A Home Assistant integration that runs the TVs in a house the way a Control4 system does. You describe the rooms, the AV equipment and the cables between them. Then you say "watch the Blu-ray in the Living Room": Theater Assistant works out the path, powers on what is needed, sets every input and checks it. When a room turns off, it turns off what no other room, and no music zone, is still using.

It controls equipment through the integrations you already have (Sony TVs and receivers, Fire TV, an HDMI matrix, a Blu-ray player and so on). Model-specific behaviour stays in those integrations. Theater Assistant only has generic settings: delays, power order, read-back, and "don't send it again".

## Ideas

- **Cables, not scripts.** Each device lists its inputs and what feeds them (`from:`). Paths are found from the room's display back to the source, with the fewest switch points.
- **Shared equipment.** A Fire TV, a Blu-ray or a matrix used by several rooms stays on while any room's path goes through it. A room whose Off is running counts as not using anything, so two rooms turning off together don't keep each other's equipment on.
- **State from the devices.** Nothing about use is stored. Each room is traced from what the devices report: the TV's input, then the receiver's, then the matrix output, back to a source. So the Control4 remote, the TV remote and the SofaBaton can all be used, and the next Off still does the right thing. After a restart, the state is simply read again.
- **Music.** A receiver also used by a music zone or a turntable declares it under `external_users`. Watching TV takes the receiver; turning the room off leaves it on for the music.

## What it adds

Per room (with the `ta_` prefix during a move from scripts):

| Entity | What |
|---|---|
| `media_player.ta_<room>` | On/off from the display. `source_list` = the room's sources, `source` = traced. Select source = watch, turn on = default source, turn off = room off. Volume and mute go to the room's audio device; play/pause/next to the current source. |
| `sensor.ta_<room>_av_status` | off / starting / on / degraded / stopping. Attributes: source, path, and the last run step by step. |
| `select.ta_<room>_activity` | The room's sources plus Off. |
| `sensor.theater_assistant_devices` | Per device: on, the rooms using it, external users, degraded. |

Actions: `theater_assistant.watch` (room, source, mute), `room_off`, `activity` (multi-room), `all_off`, `release` (device), `plan` (dry run, returns the plan), `import_config`.

The event `theater_assistant_room_changed` (room, from, to, source) fires whenever a room turns on, off or changes source, whoever did it.

## A watch, step by step

1. **Take the room.** End any external user of its devices (e.g. turn off the room's music zone).
2. **Power and route.** Every device on the path powers on if it is off, waits until it is ready (`ready` template, up to `warmup` seconds), then waits its `settle` time. Then each switch point gets its input as soon as it can:
   - the input is read back first (`input_readback`, or the entity's `source` attribute);
   - it is sent only if different (`only_if_different`);
   - it is checked and retried (`retries`, `retry_delay`).
3. **Extras.** Per-input settings, such as the receiver's sound mode.
4. **Ordering rules.**
   - `cec_order: sink_input_first` on an input: the downstream device must be on and on this input before the upstream device powers on.
   - `wake: last` on a device: woken after the room's display, plus `wake_delay`.
5. **Release** what the room used before and no longer needs.

A failed step is logged and the run carries on; the room then shows `degraded`.

## Rooms

A room is an HA area that has a display in it. Nothing else is set up for it:

- **Audio** is the nearest receiver feeding the display, or the display itself (a TV on its own speakers).
- **Sources** are every source the wiring can reach.
- Overrides go on the display, under `room:` (`id`, `default_source`, `sources`, `hidden_sources`, `audio`, `not_a_room`).
- An area with no display, such as a media closet, holds shared equipment but is not a room.
- The room's entities sit under its display on the integration page.

## Room off (the Control4 rule)

Turning a room off turns off every device located in the room, plus every device elsewhere on the room's path that no other room is using. Displays go first, then processors, sources, and switches last. A device stays on while:
- another room's path uses it;
- an external user is active (a receiver kept on for music);
- it is `never_power` or `always_on`.

A device with `busy` states (e.g. a Blu-ray "starting") waits them out in the background, so the room's TV Off isn't held up, and never gets a second power command meanwhile. `unroute_on_release` moves every matrix output still on that source to the output's `park` input.

## Config

The integration page is a list of devices, one entry each. Each device says which room (HA area) it is in and what feeds its inputs. See [examples/house.yaml](examples/house.yaml) for a whole house: three rooms, a media closet, two receivers, an HDMI matrix, two Fire TVs, a Blu-ray, an Xbox and a PC.

```yaml
devices:
  - id: lr_tv
    name: Living Room TV
    role: display               # source | switch | processor | display
    area: living_room           # defaults to the HA device's area
    room: {id: living_room, default_source: lr_fire_tv}
    entities: {main: media_player.sony_xr_65a80j}
    inputs:
      hdmi_3: {source: HDMI 3, match: contains, from: lr_receiver}
  - id: lr_receiver
    name: Living Room Receiver
    role: processor
    area: living_room
    entities: {main: media_player.living_room_receiver}
    inputs:
      fire_tv: {source: FIRE TV, readback: "extInput:mediaBox", from: matrix.out_4}
```

Power can also be written per function: `power: {control: {by: ha | none}, monitor: {by: ha, entity: binary_sensor.x} | {by: assumed}}`. A device HA never powers can still be watched (`never_power` with a monitor). `input: {control: {by: none}}` makes input selection a manual step.

Import it all at once with `theater_assistant.import_config` (field `yaml`). 1.0 files with a `rooms:` list still import; each room moves onto its display. The config is checked first, and nothing changes if it isn't usable:

- every room's sources must be reachable;
- no output may feed two inputs;
- every `from` must name a device and output;
- one display per room.

Diagnostics export the whole config, ready to import again.

## Install

Add `https://github.com/heatvent/ha-theater-assistant` as a custom repository of type **Integration** in the Marketplace, install **Theater Assistant**, restart Home Assistant, and add the integration.

## Not yet

- SofaBaton hubs as triggers, and IR commands through a hub (`controller: sofabaton` is accepted, but nothing is sent yet).
- Releasing automatically when a path changes outside the integration (it happens at the next watch or Off).
- A wiring graph panel.
- A device registry entry per AV device.
