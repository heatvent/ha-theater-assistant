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

## Release

Displays first, then processors, sources, and switches last. A device stays on while another room's path uses it or an external user is active. `never_power` and `always_on` devices are never turned off. A device with `busy` states (e.g. a Blu-ray "starting") waits them out in the background, so the room's TV Off isn't held up, and never gets a second power command meanwhile. `unroute_on_release` moves every matrix output still on that source to the output's `park` input.

## Config

See [examples/house.yaml](examples/house.yaml) for a whole house: three rooms, two receivers, an HDMI matrix, two Fire TVs, a Blu-ray, an Xbox and a PC.

```yaml
devices:
  - id: lr_receiver
    name: Living Room Receiver
    role: processor            # source | switch | processor | display
    entities: {main: media_player.living_room_receiver}
    power: {warmup: 15}
    inputs:
      fire_tv: {source: FIRE TV, readback: "extInput:mediaBox", from: matrix.out_4}
    input_readback:
      action: rest_command.living_room_receiver_playing
      value: "{{ ... response ... }}"
rooms:
  - id: living_room
    name: Living Room
    display: lr_tv
    audio: lr_receiver
    sources: [lr_fire_tv, theater_fire_tv, blu_ray]
```

Import it all at once with `theater_assistant.import_config` (field `yaml`). The config is checked first, and nothing changes if it isn't usable:

- every room's sources must be reachable;
- no output may feed two inputs;
- every `from` must name a device and output.

Afterwards, each device and room is a subentry on the integration page, where it can be edited on its own. Diagnostics export the whole config, ready to import again.

## Install

Add `https://github.com/heatvent/ha-theater-assistant` as a custom repository of type **Integration** in the Marketplace, install **Theater Assistant**, restart Home Assistant, and add the integration.

## Not in v1

- SofaBaton hubs as triggers, and IR commands through a hub (`controller: sofabaton` is accepted, but nothing is sent yet).
- Releasing automatically when a path changes outside the integration (it happens at the next watch or Off).
- A wiring graph panel.
- A device registry entry per AV device.
