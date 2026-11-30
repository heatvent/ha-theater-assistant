# Theater Assistant — specification

Draft 1, 2026-11-27. Status: built (1.0, 2026-11-27); kept as the design record. The [README](../README.md) describes how it works today.

A Home Assistant custom integration (domain `theater_assistant`) that does what Control4 did for the TVs in this house:
- You describe rooms, AV equipment and the cables between them.
- You pick "watch X in room Y". The integration works out the path, powers on what is needed, sets every input, and verifies them.
- When a room turns off, it turns off what no other room is still using.

It replaces the hand-written room scripts (`living_room_watch`, `bar_watch`, `theater_watch`, the `*_tv_off` scripts and the `*_off_if_unused` helpers). It installs from the HA Marketplace like the other integrations we built (repo `heatvent/ha-theater-assistant`, kept in `\\PLEX\Users\Matt\GitHub`).

---

## 1. Goals and non-goals

**Goals**
1. **Data, not scripts.** Adding a source, a room or a cable is a config change, not a new script copied three times.
2. **Generic engine.** No model-specific code. Model quirks stay in the device integrations: Amp Zone Player, ha-sony-bluray, gofanco, songpal, braviatv, androidtv. Theater Assistant only gets generic knobs (delays, ordering, read-back, "don't re-send").
3. **Shared equipment handled once.** The matrix, the Fire TVs and the Blu-ray are shared between rooms. Their on/off follows which rooms are using them.
4. **State from what's observed, not from what we last sent.** People also use the TV remotes, the Control4 remote in the Theater and the SofaBaton. The integration has to read the current situation from device states.
5. **Clear split between HA and SofaBaton.** Each function of each device is marked as controlled by HA, sent through the SofaBaton hub, or left to the remote.
6. **Easy to debug.** Every run produces a readable plan and a step-by-step result.

**Non-goals (v1)**
- Device drivers. If HA can't control a device, Theater Assistant can't either.
- Whole-home music. Amp Zone Player and Music Assistant own it. Theater Assistant only respects music's claims on a receiver (§8).
- A visual wiring editor. Maybe later (§10.4).
- Lighting scenes, shades and the like. Out of scope; room events (§7.4) let automations do that.

## 2. Prior art (quick look, 2026-11-27)

- [AV Scenes (mkshb/ha_av_scenes)](https://github.com/mkshb/ha_av_scenes) ([forum thread](https://community.home-assistant.io/t/a-v-scenes-activity-based-control-for-your-multimedia-devices/962632)) is Harmony-style: activities per room, devices listed per activity with a power state, input and volume. It turns off what the next activity doesn't need. From its docs, it has no connection graph, no matrix routing and no sharing of a source between rooms. Input switching needs a `source_list`.
- [Harmonium](https://community.home-assistant.io/t/harmonium-a-fast-activity-based-universal-remote-and-browser-platform-for-home-assistant-open-beta-via-hacs/1022037) is an activity-based remote UI, in beta.

Neither one models cables. That is what this house needs: one matrix feeding three rooms, sources shared between rooms, receivers shared with music, and CEC ordering rules. Before building, the Plex PC session should spend about 30 minutes reading AV Scenes' code. If it's close, contributing to it may be better than starting a new integration.

## 3. Concepts

| Term | Meaning |
|---|---|
| **Device** | One piece of equipment, wrapping one or more existing HA entities. It has a role (source, switch, processor, display) and ports. |
| **Port** | A named input or output on a device, e.g. `hdmi_3`, `fire_tv`, `out_4`. It has a signal type: `av` (HDMI), `audio`, `video`. |
| **Connection** | A cable: device A's output port → device B's input port. |
| **Switch point** | A device that picks which input feeds an output: a matrix (per output), a receiver (one zone), a TV (its input). Each switch point says how to select an input and, ideally, how to read it back. |
| **Room** | Has a **display** (a device with a screen) and an **audio endpoint** (where volume goes). It also lists the sources offered in that room, or all reachable sources by default. |
| **Source** | A device a person picks: Fire TV, Blu-ray, Xbox, Plex PC. |
| **Path** | The chain of connections from a source to a room's display, and to its audio endpoint if that is a different device. |
| **Activity** | (room, source, options), e.g. LR + Blu-ray. A **multi-room activity** is a list of these plus extras (e.g. "Theater + Bar Fire TV, Bar muted"). |
| **Use** | "Room R is using device D" when D is on R's current path. Shared devices stay on while any room is using them. |
| **External user** | Something outside Theater Assistant that also needs a device, e.g. a music zone using a receiver. Declared per device (§8). |
| **Controller** | Who carries out a function (power, input, volume, transport): `ha`, `sofabaton` or `none`. See §9. |

## 4. Data model

The config is stored as config-entry subentries (§10), one per device and one per room. It is shown here as YAML for readability, and v1 also accepts this YAML as an import.

### 4.1 Device

```yaml
id: lr_receiver                 # stable slug
name: Living Room Receiver
role: processor                 # source | switch | processor | display
entities:
  main: media_player.living_room_receiver
power:
  controller: ha                # ha | sofabaton | none
  on:  {action: media_player.turn_on}     # default: <domain>.turn_on on `main`
  off: {action: media_player.turn_off}
  state: "{{ is_state(main, 'on') }}"     # optional template; default: main != off/standby/unavailable
  trusted: true                 # false = state can't be read; treat as assumed
  warmup: 15                    # max seconds to wait for `state` true after on
  settle: 0                     # extra seconds after on before sending inputs
  always_on: false              # never turned off (e.g. Plex PC)
  never_power: false            # never turned on or off by us (Plex PC: true)
  busy_states: []               # e.g. Blu-ray: off is refused while 'starting' -> wait (§6.5)
inputs:                         # only for switch points
  fire_tv: {select: {action: media_player.select_source, data: {source: "FIRE TV"}}}
  xbox:    {select: {action: media_player.select_source, data: {source: "XBOX"}}}
input_readback:                 # optional; how to read the current input
  action: rest_command.living_room_receiver_playing   # response parsed by template
  value: "{{ ...zone 1 uri... }}"
  map: {fire_tv: "extInput:mediaBox", xbox: "extInput:game"}
input_policy:
  only_if_different: true       # AZ1000ES pops its Watch menu if re-selected
  retries: 3
  retry_delay: 3
outputs: [hdmi_out]
extras:                         # per-source settings applied after the input
  sound_mode:
    action: media_player.select_sound_mode
    by_input: {fire_tv: "Auto Format Decoding for Movie", xbox: "Auto Format Decoding", pc: "2ch Stereo"}
    only_if_different: true
    delay_before: 2
volume:                         # if this device can be a room's audio endpoint
  entity: media_player.living_room_receiver
external_users: [...]           # §8
```

Matrix-style switch points declare one input selector per output:

```yaml
id: matrix
role: switch
entities: {power: switch.gofanco_matrix_power}
power: {settle: 3, trusted: true}
outputs:
  out_1: {select: select.gofanco_matrix_output_1_source}
  out_3: {select: select.gofanco_matrix_output_3_source}
  out_4: {select: select.gofanco_matrix_output_4_source}
inputs:                         # input port -> option text on each output select
  in_1: "Theater Fire TV Cube"
  in_2: "Living Room Fire TV Cube"
  in_4: "Sony 4K Blu-ray"
park_input: null                # §6.4: where to point an output when released (null = leave)
refresh_button: button.gofanco_matrix_refresh_status
```

Source-specific wake steps belong to the source device:

```yaml
id: lr_fire_tv
role: source
entities: {main: media_player.living_room_fire_tv, remote: remote.living_room_fire_tv}
power:
  on_extra: [{action: remote.send_command, target: remote, data: {command: WAKEUP}}]
outputs: [hdmi_out]
transport: {entity: media_player.living_room_fire_tv}   # play/pause etc. for the room player
```

### 4.2 Connection

```yaml
- from: lr_fire_tv.hdmi_out   to: matrix.in_2
- from: matrix.out_4          to: lr_receiver.fire_tv
- from: lr_receiver.hdmi_out  to: lr_tv.hdmi_3
  cec_order: sink_input_first   # §6.3
```

### 4.3 Room

```yaml
id: living_room
name: Living Room
display: lr_tv
audio: lr_receiver              # where volume/mute go; = display if the TV is the speaker (Bar)
sources: [lr_fire_tv, theater_fire_tv, blu_ray]   # optional; default = every reachable source
default_source: lr_fire_tv
remote: {hub: lr_hub}           # §9
```

### 4.4 Multi-room activity

```yaml
id: theater_bar_fire_tv
name: Theater + Bar Fire TV
members:
  - {room: theater, source: theater_fire_tv}
  - {room: bar, source: theater_fire_tv, mute: true}   # the Theater speakers cover the basement
```

## 5. This house, as config

These are the facts the first version has to reproduce. They come from the current scripts (`/config/scripts.yaml`, `/config/packages/tv_rooms.yaml`, `blu_ray.yaml`) and the C4 report.

| Device | Entities | Notes |
|---|---|---|
| LR TV (Sony XR-65A80J) | `media_player.sony_xr_65a80j` | Input HDMI 3 = LR receiver. The input name is matched by "contains HDMI 3" against `source_list`. `source_list` is only there once the TV is fully on. |
| Theater TV (XR-83A80L) | `media_player.sony_xr_83a80l` | HDMI 3 = Theater receiver |
| Bar TV (XR-48A90K) | `media_player.sony_xr_48a90k` | HDMI 3 = matrix out 1. TV speakers, so the Bar's audio endpoint is the TV |
| LR receiver (STR-AZ1000ES) | `media_player.living_room_receiver`, `rest_command.living_room_receiver_playing` | FIRE TV input (mediaBox) = matrix out 4. Read the input back from the API (the songpal `source` is wrong during AirPlay). Only re-select if different. Sound mode AFD Movie. |
| Theater receiver (STR-AZ1000ES) | `media_player.theater_receiver`, `rest_command.theater_receiver_playing` | FIRE TV (mediaBox) = matrix out 3, XBOX (game) = Xbox, PC = Plex PC, RETRO HIFI (AUX) = turntable. Sound modes: AFD Movie / AFD (Xbox) / 2ch Stereo (PC) / Multi Stereo (AUX) |
| gofanco matrix | `switch.gofanco_matrix_power`, `select.gofanco_matrix_output_{1,3,4}_source`, `button.gofanco_matrix_refresh_status` | in 1 Theater Fire TV Cube, in 2 LR Fire TV Cube, in 3 EA-5 (unused?), in 4 Sony 4K Blu-ray. out 1 Bar, out 3 Theater, out 4 LR, out 2 unused. Settle 3 s after power on. Off when no room uses it. |
| LR Fire TV Cube | `media_player/remote.living_room_fire_tv` | turn_on + WAKEUP. CEC device control off. |
| Theater Fire TV Cube | `media_player/remote.theater_fire_tv` | same |
| Blu-ray (UBP-X800) | `media_player.blu_ray_player`, `remote.blu_ray_player_remote`, `sensor.blu_ray_player_status` | Wake **last** (§6.3). Off is refused while `starting`; wait (busy_states). On release, point its matrix outputs elsewhere (half-on player re-wakes rooms over CEC). Power-on is unreliable by design. |
| Xbox | Theater SofaBaton hub, IR port 1 | power: `sofabaton` (or `none` until IR is set up) |
| Plex PC | — | `never_power: true`. Shown as "Plex PC (troubleshooting)". |

Rooms:

| Room | Display | Audio | Sources |
|---|---|---|---|
| Living Room | LR TV | LR receiver | LR Fire TV, Theater Fire TV, Blu-ray |
| Theater | Theater TV | Theater receiver | Theater Fire TV, LR Fire TV, Blu-ray, Xbox, Plex PC |
| Bar | Bar TV | Bar TV | Theater Fire TV, LR Fire TV, Blu-ray |

Multi-room: "Theater + Bar Fire TV" (Bar muted), which replaces `script.theater_bar_watch_fire_tv`.

## 6. Engine

### 6.1 Working out the path

On `watch(room, source)`:
1. Search the connection graph from the source's output to the room's display. Then search to the room's audio endpoint if it's a different device; usually the display path already goes through it.
2. If there's more than one path, pick the one with the fewest switch points. Ties go to the first defined, and the choice is logged.
3. The result is a **plan**: the devices that must be on, and each switch point's required (output → input).
4. **Conflicts.** A switch output can have only one input. If another room is using the same output with a different input, the plan fails with a clear error. This can't happen in this house: each matrix output feeds one room.
5. **Sharing.** A source used by two rooms is fine (Fire TV in Theater and Bar).

### 6.2 Run phases

A run is one ordered list of steps. Steps in the same phase run in parallel unless an ordering rule (§6.3) says otherwise.

1. **Take the room.** Turn off any external user of the room's devices, per its policy: end the room's music zone, or shut the turntable down (§8).
2. **Power.** Turn on every plan device that's off, in dependency order: a switch point turns on before the devices behind it need it, then its `settle` delay runs. A device already on is left alone.
3. **Route.** Set each switch point once it reports on:
   - read the input back if possible;
   - send only if it's different (when `only_if_different` is set);
   - retry up to `retries` times.
4. **Extras.** Per-input extras, e.g. the receiver sound mode.
5. **Release the old source.** For the source this room just stopped using, run the release (§6.4).
6. **Late steps.** Anything marked `wake: last`, e.g. the Blu-ray, after its condition is met.

If a step fails, it's logged and the run continues (today's `continue_on_error` behaviour). The room's status then shows `degraded` along with the failed step.

`mode: restart` per room: a new watch/off for a room cancels that room's running plan. Runs for different rooms are independent, but changes to a shared device are serialized with a per-device lock.

### 6.3 Ordering rules

Learned the hard way; each becomes a config flag, not code.

- `cec_order: sink_input_first` on a connection. The downstream device (the TV) has to be on and set to this input **before** the upstream device (the receiver) is powered. Otherwise CEC makes the AZ1000ES the active source and it pops its Watch menu. This is used on LR receiver → LR TV. The Theater scripts currently power both at once, and that works there, so the flag is per connection.
- `wake: last` on a device, with `wake_after` (default: the room display is on) and `wake_delay` (Blu-ray: 4 s). The device is woken after everything else is on.
- `warmup` waits with timeouts: receiver 15 s, TV 25 s (until `source_list` exists), matrix settle 3 s.
- `delay_before` on extras: 2 s before the Theater receiver sound mode.

### 6.4 Release (room off, or switching source)

For each device on the room's old path:
1. If another room is using it, or an external user (§8) is, leave it on. For a switch point, leave its other outputs alone too.
2. Otherwise:
   - if the device has a `park_input`, move this room's switch outputs there first;
   - then turn it off unless it's `always_on` or `never_power`.

Devices are released display-first (the TV), then processors, then sources, then switches last. The matrix goes off only when no room's path uses it.

**Decided (user, 2026-11-27): the matrix follows use, like every other device.** It stays on while any room's traced path goes through it, and turns off when none does. So the Theater on Xbox or Plex PC with no other room on the matrix turns the matrix off. Today's `matrix_off_if_unused` rule ("on while any TV is on") is **not** carried over, and there is no special matrix option. The next watch that needs the matrix powers it on and waits its 3 s settle.

Scope reminder from the user: Theater Assistant owns every connection, input, output, power on/off, and every key press that the SofaBaton doesn't send itself.

**Un-routing a source that misbehaves:** the Blu-ray gets `unroute_on_release: true`. When it's released, every matrix output still pointing at it is moved to that output's `park_input`, or to the room's default source if there's no park input. This is the CEC re-wake fix from 2026-11-27.

A release must not hold up the room's TV Off. Slow device offs (the Blu-ray waiting out `starting`) run in the background, still holding the device's lock.

### 6.5 Busy states

A device can list states in which commands are refused or unsafe (`busy_states`). The Blu-ray has `starting` and `stopping`. The engine waits up to `busy_timeout` for the device to leave those states, then sends the command. It never sends a second power command in the meantime: a second wake-on-LAN can toggle the Blu-ray back to standby.

### 6.6 Working out state from what's observed

Each room's status is recalculated whenever a related entity changes:
- **Room on** = its display is on.
- **Current source** = trace backwards from the display: the TV input → the receiver's read-back input → the matrix output select → the source device. If the trace breaks (unknown input, e.g. the TV on Google TV home), the source is `other`.
- **Use** comes from the traced paths. That makes off-if-unused correct even when someone used the Control4 or TV remote.
- A room whose Off is running counts as **not using** anything (today's rule, which fixed Theater + Bar keeping each other's equipment on).
- **A path that changes outside the integration triggers a release check** on the devices it dropped. Example: the Theater receiver moves to RETRO HIFI for the turntable, so the Theater Fire TV and the matrix output are no longer in use. Today `theater_tv_off` covers this by always offering the Fire TV for release; with the graph it falls out of the trace. The check is debounced (about 10 s) so a source switch in progress doesn't release anything.

Nothing about use is persisted. After a restart, state is rebuilt from what's observed. The last requested activity per room is stored only as a hint, for the UI and for working out multi-room activities.

## 7. What it adds to HA

### 7.1 Per room
- `media_player.<room>` (during migration `media_player.ta_<room>`, see §11):
  - state on/off from the display;
  - `source_list` = the room's sources, and `source` = the traced current source;
  - `select_source` → watch, and `turn_on` → watch the default source;
  - `turn_off` → room off;
  - volume and mute → the audio endpoint;
  - play/pause/next etc. → the current source's `transport` entity.
- `sensor.<room>_av_status` with state `off` / `starting` / `on` / `degraded` / `stopping`. Attributes: source, path (list of device ids), and last run summary.
- `select.<room>_activity`: the same choices as the source list plus Off. Handy for dashboards and remotes.

### 7.2 House-wide
- `sensor.theater_assistant_devices`: per device, the rooms using it, its power state, and whether it's assumed.
- A device registry entry per configured device, linked to the original device with `via_device`, so the HA device pages show both.

### 7.3 Actions
- `theater_assistant.watch` (room, source, options like mute)
- `theater_assistant.room_off` (room)
- `theater_assistant.activity` (multi-room activity id)
- `theater_assistant.all_off`
- `theater_assistant.release` (device): force a release check, for debugging.
- `theater_assistant.plan` (room, source): **dry run**. Returns the plan as a response without doing anything.

### 7.4 Events and traces
- `theater_assistant_room_changed` (room, from, to, source), for lights and other automations.
- Each run writes a logbook entry and keeps the last 20 runs per room. These appear in diagnostics and in the status sensor's `last_run` attribute: each step, its result, and how long it took.

## 8. Shared with music (external users)

The receivers are also Amp Zone Player zones (`media_player.living_room_speakers`, `theater_speakers`). The Theater receiver also carries the turntable. A device declares its external users and what to do when a room takes it:

```yaml
external_users:
  - id: lr_music
    active: "{{ states('media_player.living_room_speakers') not in ['off','unavailable','unknown'] }}"
    on_take: [{action: media_player.turn_off, target: {entity_id: media_player.living_room_speakers}}]
    input_unreliable_while_active: true    # songpal source lies during AirPlay; always re-check
  - id: turntable
    active: "{{ is_state_attr('media_player.theater_receiver','source','RETRO HIFI') and is_state('switch.retro_hi_fi','on') }}"
    on_take: [ ...retro_hi_fi + niles off, whole_home_source Off... ]
```

- **Room off:** a device with an active external user is not turned off. For example, the receiver stays on for music.
- **Music taking a room with the TV on:** the current automations (`tv_off_when_music_takes_living_room` / `_theater`) stay in v1 and call `theater_assistant.room_off`. v2 could watch `active` turning true and do this itself.
- `whole_home_play` skips receiver rooms whose TV is on. In v2 it could read the room status sensor instead.

## 9. SofaBaton and who controls what

### 9.1 Controller per function
Each device function (power, input, volume, transport) has a controller:
- `ha`: Theater Assistant calls the HA action. This is the default for everything with an integration.
- `sofabaton`: Theater Assistant sends it as an IR or Bluetooth command through a hub (`remote.send_command` on the hub's remote entity, device + command name). It's for the Xbox. **This needs checking** against the Sofabaton X integration: can HA fire a hub device's IR command? The hub exposes `infrared.theater_x1s_hub_ir_emitter` and `remote.theater_x1s_hub_remote`. If it can't, Xbox power falls back to `none`.
- `none`: nothing is sent. The person uses the device's own remote. The state is assumed, and the plan step shows "manual".

### 9.2 Remotes as triggers
Each room can name a hub. The integration takes over what the `sofabaton_*` packages do today:
- **Hub activity → room activity.** A change of `select.<hub>_activity` maps to watch/off with a per-room mapping table. Off only fires when the hub's activity goes to **Powered Off**, counting only a change within 2.5 s of the press. Activity-stop events are never used for power-off.
- **Wi-Fi commands:** `sensor.<hub>_wifi_commands`, matched on from_device/received_command, map to watch / off / volume / mute.
- **Hub park:** if the room's TV has been off for 15 s while the hub still shows an activity, set the hub to Powered Off (today's `sofabaton_hub_park.yaml`).
- **Setup sheet:** a diagnostics page listing, for each hub, the Wi-Fi device commands, which command starts which activity, and the key bindings. It has to stay within the hub's limits: 10 command slots, 20-character names, one start command per activity. You then set up the SofaBaton app from it, and resync the remote after any rename.

v1 can leave the existing SofaBaton automations alone and just change what they call. Moving them into the integration is v2.

## 10. Setup UI

### 10.1 Layout (user, 2026-11-27)

The settings follow how a person thinks about the house, in three steps:
1. **Rooms**
2. **Equipment in the rooms**
3. **Connections**

One config entry per house; rooms and equipment are **config subentries**, each with its own add/edit/delete flow.

**Rooms come from HA areas.** "Add room" picks an HA area (area selector), and the room's name and id come from it. Equipment can sit in an area that isn't a room, such as the Media Closet holding the matrix, receivers and Fire TVs. It is used by rooms through connections, not by where it sits.

**Equipment is an HA device, or a label.** "Add equipment" asks one question first:
- **HA device:** pick it with the device selector, e.g. the Sony receiver device. Its entities fill in the controls below, and the equipment's area defaults to the HA device's area.
- **Label only:** a name and an area, and nothing in HA. HA never controls or monitors it. It's used for passive items like a wall plate, a splitter or an HDMI extender, and for anything without an integration. It still has inputs and outputs, so paths trace through it.

**Each function is set separately: who controls it, and who monitors it.** Power, input selection, volume and transport each have:

| | Choices |
|---|---|
| **Controlled by** | HA (an entity or action, prefilled from the device) · SofaBaton (hub + hub device + command) · Not controlled (shown as "manual" in the plan) |
| **Monitored by** | An HA entity or template (prefilled from the device) · Assumed (on while in use) · Not monitored |

Power has a third setting, **Never power**. With it, HA never turns the device on or off even if a power action exists. The Plex PC needs it.

This house's cases:
- **Xbox:** power controlled by SofaBaton (Theater hub, IR port 1), monitored by HA through the Xbox integration (`binary_sensor.media_closet_xbox` / `sensor.media_closet_xbox_status`). So the plan can wait for it to really be on, and a room trace can tell when it's off.
- **Plex PC:** monitored by HA (`binary_sensor.plex_pc`; HASS.Agent could add more), with power set to never. The restart/shutdown buttons that exist must never be used.
- **Fire TVs, TVs, receivers, matrix, Blu-ray:** controlled and monitored by HA.
- **The turntable (Retro Hi-Fi):** label-only equipment, or an HA switch, feeding the Theater receiver's RETRO HIFI input.

**Inputs and outputs live on the equipment.** For an HA device, inputs are prefilled from its `source_list` or select options. You keep the ones that matter and can rename them, e.g. "HDMI 3 (eARC/ARC)" → "From receiver". Outputs default to one ("HDMI out"); a matrix gets one per output select.

**Connections are made from the input side.** Each input has a "fed by" picker listing every equipment output, label-only equipment included. This keeps the wiring step separate from adding equipment, so the equipment can be added first and the cables done after.

### 10.2 Room settings
- The area.
- **Display** and **audio** equipment, chosen from equipment in that area first, then any equipment.
- The source checklist, pre-filled with every source the wiring can reach.
- The default source, and the SofaBaton hub with its activity mapping.

### 10.3 Advanced, per equipment (collapsed)
Warmup/settle, read-back, only-if-different / always-select, retries, wake-last, busy states, park/un-route on release, and external users (as templates).

### 10.4 Later
An integration panel showing the wiring graph with live use. Read-only first, editable later.

### 10.5 Import
`theater_assistant.import_config` takes the YAML from §4, to bootstrap this house quickly and for backups. Export comes from diagnostics.

Validation runs on every change:
- every room's sources are reachable;
- no output feeds two inputs;
- every referenced entity exists;
- it warns on a switch point without read-back.

## 11. Moving over from the scripts

1. **Build v1 alongside.** Room entities get the `ta_` prefix. The scripts, `tv_rooms.yaml` and the SofaBaton packages stay as they are.
2. **Living Room first.** Point the LR kiosk buttons and the LR SofaBaton automation at `theater_assistant.*`. Test (§12). Keep the old scripts for a week as a fallback.
3. **Bar, then Theater.** Only when the user says the Theater is free; the user's son uses it with the Control4 remote.
4. **Clean-up:**
   - remove the room scripts and `*_off_if_unused`;
   - remove the universal players in `tv_rooms.yaml`, then rename `media_player.ta_<room>` → `media_player.<room>_tv`, so dashboards keep their entity ids;
   - follow the safe-rename checks (dashboards, automations, SofaBaton packages).
5. Back up `/config/scripts.yaml` and the packages under `/config/dashboard_backups/<date>-theater-assistant/` before each step.

## 12. Test checklist per room

Run from a fully off house unless noted. When done, everything is off except `switch.media_closet_control4_amplifier`, which always stays on.

1. Watch each source. Check:
   - the TV input, receiver input (read back from the API) and sound mode are correct;
   - no receiver Watch menu pops up;
   - the matrix routing is right;
   - the source wakes.
2. Switch sources while on. The old source turns off only if no other room uses it.
3. Off: the display and processor turn off; music zones keep the receiver; the matrix goes off only when no room's path still uses it. Also test the Theater on Xbox with no other room on: the matrix turns off.
4. Two rooms on the same Fire TV, then one turns off: the Fire TV stays on.
5. Change something outside the integration (TV remote, Control4): the room status and source follow, and the next Off releases correctly.
6. Music takes a room with the TV on, and TV takes a room from music.
7. Blu-ray: a half-on wake is reported as `degraded`, not as a failure. Off during `starting` waits. On release the matrix output is un-routed and no room re-wakes over CEC.
8. Restart HA with rooms on: the state rebuilds and nothing gets toggled.
9. `theater_assistant.plan` dry run matches what then happens.
10. The SofaBaton remote: activity start, volume, Powered Off, hub park.

## 13. Edge cases already known

- The AZ1000ES pops its Watch menu if the current input is re-selected, so read it back and send only if different.
- The songpal `source` is wrong during AirPlay (it says FIRE TV). Use the receiver API read-back.
- The TV's `source_list` is missing until the TV is fully on. Wait for it before selecting HDMI 3.
- CEC crosstalk through the matrix: a receiver or Blu-ray waking can blink other rooms' TVs.
  - Keep CEC device control off on the Fire TV Cubes.
  - Un-route sources that misbehave on release.
- The Blu-ray can come up half-on (on at home screen, no IRCC). The integration reports it; Theater Assistant must not retry the wake.
- The gofanco input-signal sensors only update after `button.gofanco_matrix_refresh_status`. Don't use them for state without pressing it.
- The Plex PC must never be woken or slept.
- The SofaBaton hub sends "TV Off" when switching some activities. Room off only fires on Powered Off.

## 14. Open questions

1. **Is AV Scenes close enough to extend?** (§2)
2. **SofaBaton IR from HA:** can the Sofabaton X integration send a hub device's IR command, for Xbox power? (§9.1)
3. **Name:** is `theater_assistant` free on the Marketplace and GitHub? What about the room entity names after migration?
4. **Matrix in 3 "EA-5" and out 2:** what are they? Leave them out of v1 if they're unused.
5. **Bar volume:** Bar TV speakers only, or does the Bar ever use Theater Front B (Niles SPK-1) for TV? Today only the turntable does.
6. **Kiosk TV page:** keep it on the per-room media players, or add per-room activity buttons driven by `source_list`?
7. **Background release:** when a background release fails (e.g. the Blu-ray never leaves `starting`), should it notify, or just mark the device `degraded`?
