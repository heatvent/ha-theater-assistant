# Theater Assistant

A Home Assistant integration that runs the TVs in a house the way a Control4 system does.

You tell it which devices it controls, which room each one is in, and how they are cabled together. Then you say "watch the Blu-ray in the Living Room" (from a dashboard, a remote, voice or an automation), and it:
- works out the path from the Blu-ray to the Living Room TV;
- turns on whatever is needed, in the right order;
- sets every input on the way and checks it took.

When a room turns off, it turns off everything in that room, plus anything elsewhere that no other room (and no music zone) is still using.

It controls the equipment through the integrations you already have: Sony Bravia TVs, Sony receivers (Songpal), Fire TV, an HDMI matrix, a Blu-ray player, and so on. Theater Assistant has no model-specific code. It reads what those integrations report, and uses their actions.

- [Install](#install)
- [Set up: add your devices](#set-up-add-your-devices)
- [Device settings](#device-settings)
- [Multi-room activities](#multi-room-activities)
- [Remotes](#remotes)
- [The SofaBaton hub's activity](#the-sofabaton-hubs-activity)
- [The sidebar panel](#the-sidebar-panel)
- [Rooms](#rooms)
- [What it adds to Home Assistant](#what-it-adds-to-home-assistant)
- [How a watch works](#how-a-watch-works)
- [How room off works](#how-room-off-works)
- [Sharing with music](#sharing-with-music)
- [Actions](#actions)
- [Advanced: config reference and import](#advanced-config-reference-and-import)
- [Troubleshooting](#troubleshooting)
- [Not yet](#not-yet)

## Install

1. In Home Assistant, open the **Marketplace** (HACS) and add `https://github.com/heatvent/ha-theater-assistant` as a custom repository of type **Integration**.
2. Install **Theater Assistant**, then restart Home Assistant.
3. Go to **Settings › Devices & services › Add integration › Theater Assistant**. There is one Theater Assistant per house.

## Set up: add your devices

The Theater Assistant page is a list of the devices it controls, one entry each. Add each piece of AV equipment with **Add device**:

1. **Pick the Home Assistant device**, e.g. your Sony TV, receiver, Fire TV, Blu-ray or HDMI matrix. Theater Assistant reads what Home Assistant knows about it:
   - the **model** (e.g. Sony XR-65A80J);
   - its **inputs**: a TV's or receiver's input list (HDMI 1–4, FIRE TV, XBOX…), or a matrix's input names;
   - its **outputs**: one per output for a matrix; one "HDMI out" for everything else (integrations don't report outputs);
   - **what it is**: a TV (display), a receiver (processor), a matrix (switch) or a source.

   A Sony TV reports its inputs only while it's on. If the device is off and Theater Assistant has never seen its inputs, it **turns it on, reads them, and turns it back off**. This takes up to 40 seconds.
2. **Name the inputs and outputs.** Each one starts with the device's own name for it. Change it to something meaningful ("HDMI 3 (eARC/ARC)" → "From receiver"), or leave an input blank to skip it. Check **What it is**, and the room if it isn't right.
3. **Connect it** in the device's settings (below).

For something Home Assistant can't control (a wall plate, a passive splitter), add it without a device: give it a name and a room. Theater Assistant then only uses it to trace the wiring.

What the common integrations report:

| Device | Model | Inputs | Outputs |
|---|---|---|---|
| Sony Bravia TV | yes | yes, while the TV is on | none (a TV is an endpoint) |
| Sony receiver (Songpal) | yes | yes, also while off | one "HDMI out" assumed |
| gofanco HDMI matrix | yes | yes (each output's input choices) | one per output |
| Fire TV, Blu-ray, game console, PC | yes | none | one "HDMI out" assumed |

## Device settings

Click the gear of a device to open its settings, which are a single page:

- **Name**, **What it is**, and **Room (area)**. The room is the device's Home Assistant area unless you pick another.
- For a TV: what its room can watch, and the path for each source, e.g. "Blu-ray: Blu-ray → HDMI Matrix → Living Room Receiver → Living Room TV".
- **Inputs:** one dropdown per input, listing every other device's outputs, plus "Not connected". Pick what is plugged into it.
- **Outputs:** one dropdown per output, listing every other device's inputs. Pick what it is plugged into.
- **Names** (folded): rename this device's inputs and outputs. The names are used in every dropdown.
- **Room** (TVs only): the room's default source, sources to leave out of its list, whether music taking the receiver turns the TV off, and the room's SofaBaton hub activity select (see [The SofaBaton hub's activity](#the-sofabaton-hubs-activity)).
- **Sound mode when watching** (receivers only, folded): the sound mode for each input, e.g. "Auto Format Decoding for Movie" on FIRE TV. It's set after the input is chosen, and again when the receiver comes on by itself (a mode sent while it's still waking may not stick), but not while music is playing on it. Home Assistant is asked to read the receiver again before the mode is trusted (songpal's attribute lags). A mode that doesn't show up is sent once more, and the run says **not applied** if it still didn't take (a Sony receiver refuses the Xbox's mode while the Xbox is off).
- **Music on this receiver** (receivers only, folded): the music players that play through it. See [Sharing with music](#sharing-with-music).
- **Power** (folded): who turns it on and off, and which entity shows whether it's on:
  - **Home Assistant** (the default);
  - **a SofaBaton hub**: the hub powers it (e.g. an Xbox with only an IR power toggle), so Theater Assistant never sends it power. It still switches inputs and reads the device's state;
  - **by hand** (Home Assistant doesn't);
  - **never** (e.g. a PC that must not be woken or put to sleep).

  An "on/off shown by" entity lets Theater Assistant know a device's real state, even one it never powers. A room watching a source that reports off shows `degraded`.

A cable can be set from either end. Setting the matrix's "out 1" to "Bar TV › HDMI 3" is the same as setting the Bar TV's "HDMI 3" to "HDMI Matrix › out 1", and the other device is updated to match. A TV is an endpoint, so it only has inputs.

Every save is checked against the whole house, and the page says what's wrong if it isn't usable, e.g. one output plugged into two inputs.

Theater Assistant remembers each device's input list whenever it's on. So the settings page shows every input even while the TV is off, once the TV has been on.

## Multi-room activities

**Add multi-room activity** on the integration page puts the same source in several rooms at once, e.g. the Theater Fire TV in the Theater and the Bar, with the Bar muted. Each room can also have a **start volume** (0–100 %). Start it with `theater_assistant.activity`.

**Go off together** (on by default): when music takes one of the rooms, the others still on the activity go off too. A room that is turned off or switched to another source leaves the activity.

## Remotes

Theater Assistant doesn't need a particular remote. With a **SofaBaton X1S/X2 hub** it puts your equipment on the hub as devices, and you build activities in the SofaBaton app. Any other remote or button can call Theater Assistant's entities instead.

### SofaBaton hubs: virtual devices

Theater Assistant adds a Wi-Fi device to the hub for each piece of equipment a room uses: "Living Room TV", "Living Room Receiver", "Matrix Living Room" (the matrix once per output), "Blu-ray", and so on. You build activities from them in the SofaBaton app like any IR device: pick the devices, pick an input for each. What an activity does is visible in the app, and the physical remote, the app and Home Assistant all run the same thing.

Each command calls Theater Assistant over the local network (a webhook), and Theater Assistant carries it out over IP with its usual checks:

| Command | What Theater Assistant does |
|---|---|
| **Power On** | Sends it and returns at once, so devices boot together. The device's next step waits until it's ready. A device told to turn on less than its warmup ago isn't sent Power On again. |
| **An input** (e.g. "HDMI 3", "FIRE TV", "Blu-ray" on a matrix output) | Takes the device from music if needed, waits until it's ready, reads the current input back and only switches if it's different (some Sony receivers open a menu when the current input is selected again), then applies per-input extras such as the sound mode. |
| **Power Off** | A release, like room off: the device stays on while another room or a music zone uses it. Power Offs from one hub are handled together about 2 s after the last one. If the hub sends a source's Power Off before the step that moves the room off it, it's retried after each later command for 30 s. |
| **Volume Up / Down, Mute** | On receivers, and on a TV that is its room's sound. A held key repeats faster than a receiver steps: a few presses wait, the rest are dropped. |
| **Volume 0** | Sets the volume to 0 once the device is ready, in the activity's order, and unmutes it if it was muted (so Volume Up works). Use it as a step to start a room silent, e.g. the Bar in "Theater/Bar Fire TV". |
| **Keys** (Fire TV devices with an Android TV remote) | Sent with `remote.send_command`. |

Power and input commands from one hub run one at a time, in the activity's order: the hub's order is the plan. Volume, mute and keys don't wait.

**Set up a hub:**

1. In the Sofabaton X integration, turn on the **persistent cache**. If it has no copy of the hub yet, Theater Assistant runs the Control Panel's **Refresh all** for that hub by itself before creating devices or checking activities.
2. Run `theater_assistant.set_remote` with an `id`, the hub (`hub_device`) and the `rooms` it runs. A hub can run several rooms (e.g. `[theater, bar]`). Optional:
   - `names`: your own name for a device on the hub, e.g. `{lr_fire_tv: LR Fire TV Power}`. Use it when the hub already has a device with that name (see the Fire TV note below). Names are cut to 20 characters.
   - `url`: Home Assistant's address as the hub reaches it, if the internal URL isn't right.
3. Run `theater_assistant.create_hub_devices` with the remote's `id`. Each device takes about 40 s; the call may time out in the UI but keeps going. Running it again later adds new commands to devices already there (e.g. after an update adds one).
4. In the SofaBaton app (or the Sofabaton X Control Panel), build each activity:
   - Add the devices in this order: the **source's Power On first** (so a Fire TV boots alongside the TV), then the matrix and its input, the TV and its input, the receiver and its input. A slow or fussy source, like a Blu-ray, goes **last**.
   - Put **a delay of at least 0.5 s after every step**, power-off steps too. The hub drops a command sent straight after another; 0.5 s was reliable in testing. In the Control Panel the delays are set in each sequence's editor and written with the **Sync** bar.
   - Point **Volume** and **Mute** at the receiver (or the room's TV).
   - Optional steps, e.g. **Volume 0** on the Bar TV at the end of "Theater/Bar Fire TV", or a receiver input as a shortcut on the remote's screen (e.g. "PC").
5. Sync the remote.

**Fire TV keys.** Keep the Fire TV's arrows, OK and playback on the hub's own **Bluetooth** Fire TV device, set to **Don't control power**, and add Theater Assistant's Fire TV device (power only) to the same activity. A Bluetooth device with the same name as a Theater Assistant device stops `create_hub_devices` with an error: give the Theater Assistant one another name with `names`.

**Devices Home Assistant can't control,** like an Xbox with an IR power toggle, stay as the hub's own IR devices in the activity. In Theater Assistant, set that device's power to `controller: none`, so the two never both send power.

**If Home Assistant is down,** the hub skips the Theater Assistant steps and runs the rest; nothing hangs.

`theater_assistant.remove_remote` forgets a remote (the devices stay on the hub; delete them there). Remotes are part of `export_config`, Diagnostics and `import_config`, so a restored setup keeps them (the hub must be the same Home Assistant device).

To check a hub's activities, open the sidebar panel's **Remotes** tab and press **Check activities**.

### Other remotes and buttons

Anything that can run a Home Assistant action can start a watch, turn a room off or change the volume: a Harmony hub, a Zigbee or Z-Wave button, a dashboard, voice, an automation. Point it at the room's entities:

```yaml
# "Watch Fire TV" button
- action: media_player.select_source
  target: {entity_id: media_player.ta_living_room}
  data: {source: Living Room Fire TV}

# "Off" button
- action: media_player.turn_off
  target: {entity_id: media_player.ta_living_room}

# Volume, mute, and keys for whatever the room is watching
- action: media_player.volume_up
  target: {entity_id: media_player.ta_living_room}
- action: remote.send_command
  target: {entity_id: remote.ta_living_room}
  data: {command: UP}
```

**Remotes that control the equipment directly** (a TV remote, Control4, a hub sending IR) are fine too: Theater Assistant works out each room's state from the devices (the TV's input, then the receiver's, then the matrix output), not from what it sent. Just don't have a remote both switch a device itself and ask Theater Assistant to switch it: the device gets toggled or switched twice.

## The SofaBaton hub's activity

A room can name its SofaBaton hub's activity select (Room settings). When the room goes off, the hub is set to **Powered Off**, so the remote starts cleanly next time. That happens when:
- the room is turned off;
- music takes the room;
- the TV is seen off for 15 seconds, whoever turned it off.

It's never done while the room is starting, or when the hub is already Powered Off, unavailable or unknown.

**A hub shared by two rooms** (the Bar using the Theater's hub in "Theater/Bar Fire TV"): give both rooms the same select, and on the room that only borrows it, list the activities it uses (**This room uses the hub only in these activities**). The hub is parked only when no room that is on still uses its current activity. So the Theater going off leaves "Theater/Bar Fire TV" running while the Bar TV is on; the Bar going off leaves a Theater-only activity alone.

Each hub change is in the room's last run.

## The sidebar panel

Admins get a **Theater Assistant** item in the sidebar. It is read-only: everything you change is still changed in the settings. It has three tabs:
- **Rooms:** a card per room with its state, what it's watching, the path (source → … → TV), and any device with a problem. Each card also has:
  - **Show plan:** pick a source and see what watching it would do: which devices turn on, which inputs switch, what stays on and why. It's a dry run; nothing is sent.
  - **Last run:** the room's last watch or off, step by step, with times and results.
- **Equipment:** each device with its room, power state, how it's controlled and watched, its inputs and outputs, and who is using it right now (rooms, music).
- **Wiring:** every device and cable, with the paths in use highlighted live.
- **Remotes:** each linked SofaBaton hub, its rooms and its Theater Assistant devices. **Check activities** reads the hub's activities and shows each one's start and off steps with their delays, and flags two Theater Assistant commands with no delay between them (the hub may drop the second). It also shows any device not created on the hub yet.

## Rooms

You don't set up rooms. **A room is a Home Assistant area with a display (TV or projector) in it.**
- **Its sources** are everything the wiring can reach from that display.
- **Its sound** comes from the receiver feeding the display, or from the display itself if no receiver is in the way (e.g. a bar TV on its own speakers).
- **Areas without a display** (e.g. a media closet) hold shared equipment but aren't rooms.

So put each device in the right Home Assistant area: TVs and receivers in their rooms, shared equipment (matrix, streamers, Blu-ray) in the closet where it sits.

## What it adds to Home Assistant

Per room. The room id is the area's id; the `ta_` prefix keeps these apart from anything they replace.

| Entity | What it does |
|---|---|
| `media_player.ta_<room>` | The room as one player. On/off follows the TV. **Source** is what the room is watching right now, worked out from the devices; choosing one watches it. **Turn on** watches the default source, and **turn off** turns the room off. Volume and mute go to the room's receiver (or TV), whose volume and mute it shows; play, pause, play/pause and skip go to the current source's player (only those it supports). Attributes: `source_device`, `source_remote` and `audio_entity`, for kiosks. |
| `sensor.ta_<room>_av_status` | `off`, `starting`, `on`, `degraded` or `stopping`. `degraded` means a step didn't work (e.g. a Blu-ray that came up half-on), or the source being watched reports itself off. Attributes: the source, the path, and the last run step by step. |
| `remote.ta_<room>` | Keys for whatever the room is watching: `remote.send_command` goes to that source's remote entity (e.g. the Fire TV's or the Blu-ray's). For a source Home Assistant doesn't control (an Xbox on a SofaBaton, a PC it only watches), nothing is sent and the log says why. On/off works like the media player. |
| `select.ta_<room>_activity` | The room's sources plus Off, for dashboards and remotes. |

House-wide:
- `sensor.theater_assistant_devices`: how many devices are in use. Its attributes show, per device, whether it's on and which rooms or music zones are using it.
- The event `theater_assistant_room_changed` (room, from, to, source) fires whenever a room turns on, turns off or changes source, whoever did it (Theater Assistant, a TV remote, Control4, a SofaBaton). Use it to dim lights.

**State comes from the devices.** Theater Assistant never stores who is using what. It traces each room from the devices: the TV's input, then the receiver's, then the matrix output, back to a source. So the TV remote, Control4 or a SofaBaton can be used freely, and after a Home Assistant restart the state is simply read again. A TV that reports no input for a moment (starting up, home screen) keeps its room's last known path.

## How a watch works

When you pick a source for a room:

1. **Take the room:** music playing on the room's receiver is stopped (see [Sharing with music](#sharing-with-music)).
2. **Power and inputs:** every device on the path is turned on if it's off. Each waits until it's ready (a TV until it reports its inputs), then each switch point gets its input:
   - the current input is read back first, and only changed if it's different. Some receivers open a menu when the current input is selected again;
   - after a change, the input is read back again, and retried if it didn't take.
3. **Extras:** per-input settings, such as the receiver's sound mode.
4. **Order:** devices power up in parallel, except where an ordering rule applies, e.g. "the TV on HDMI 3 before the receiver powers on", or "wake the Blu-ray last".
5. **Release:** devices the room was using before and no longer needs are turned off, unless another room or a music zone is using them.
6. **Keep on:** a device of the path that something else turns off during the watch, or within 60 seconds after it, is turned back on once (logged as "kept on"). Turning the room off, or music taking it, ends this.

A step that fails is logged, the rest carries on, and the room shows `degraded`.

## How room off works

Like Control4: turning a room off turns off **every device located in the room**, plus every device elsewhere on its path that **no other room is using**. Displays go first, then receivers, sources, and the matrix last.

A device stays on while:
- another room is using it, e.g. a Fire TV watched in two rooms;
- a music zone or turntable is using it, e.g. a receiver;
- it is set to never be powered (e.g. a PC) or always on.

**Turned off outside Theater Assistant** (the TV's own remote, Control4): once the TV has reported itself off for 30 seconds, what the room was using is released the same way, so a Fire TV or the matrix isn't left on. A TV that goes unavailable (a network drop, a restart) isn't treated as off. The room's runs show it as "off seen".

**Shared equipment nobody uses** (a matrix or a source, e.g. a matrix woken over HDMI by a Blu-ray going to standby) is turned off once it has been on for 5 minutes with no room and no music using it. Only devices Theater Assistant powers are affected (not an Xbox on manual power, not a PC it never powers). Set `unused_off: false` in a device's `power` to leave it alone. These runs are in Diagnostics (`house_runs`).

Two rooms turned off at the same time don't keep each other's equipment on. A device that refuses commands for a while (a Blu-ray still starting) is turned off in the background as soon as it can be, without holding up the room's TV.

## Sharing with music

A receiver can also play music, e.g. from Music Assistant (directly, or through an Amp Zone Player zone). In the receiver's settings, **Music on this receiver** lists the music players that play through it. Then:
- **Pick zone players only** (e.g. the Amp Zone Player zone), not Music Assistant's own players, which the list doesn't offer: stopping one of those stops the shared stream in every room.
- **Watching TV takes the receiver:** any of those players that is playing, paused, or idle but still joined to a group is taken first. A player in a group is unjoined, so the other rooms keep playing; a group leader with members is left playing; a lone player is turned off (or stopped, if it can't be turned off). So a paused zone can't resume later and take the room back. A lone idle player doesn't count: Music Assistant players sit idle while their receiver is off.
- **Turning the room off** leaves the receiver on while one of them is playing, paused or grouped.
- **Music can take the room back.** In the TV's **Room** settings, tick **Turn the TV off when music takes the audio**. When one of the receiver's music players starts playing while the room is on (and keeps playing for 3 seconds), the TV side turns off: the TV, its sources, and anything else no other room needs. The receiver stays on for the music. If the room has a **SofaBaton hub activity** select, it is set to "Powered Off", so the remote starts cleanly next time. The room's last run shows "taken by <player>". A room started with a [multi-room activity](#multi-room-activities) takes its partner rooms off with it (the activity's **Go off together**, on by default).

Other uses of a receiver, such as a turntable on one of its inputs, are written as `external_users` with an `active` template and `on_take` actions (see [examples/house.yaml](examples/house.yaml)). They take the room the same way when `active` turns true (the turntable switching the receiver to its input), with an optional separate `playing` template.

## Actions

| Action | What it does |
|---|---|
| `theater_assistant.watch` | `room`, `source` (ids or names), optional `mute`. Watch a source in a room. |
| `theater_assistant.room_off` | `room`. Turn a room off, as described above. |
| `theater_assistant.activity` | `activity`. Start a multi-room activity, e.g. the same Fire TV in two rooms with one muted. |
| `theater_assistant.all_off` | Turn every room off. |
| `theater_assistant.plan` | `room`, `source`. A dry run: returns the path and the inputs it would set, and does nothing. |
| `theater_assistant.release` | `device`. Turn one device off if nothing uses it (for troubleshooting). |
| `theater_assistant.import_config` | `yaml` or `config`. Replace the whole setup from a file; see below. |
| `theater_assistant.export_config` | Returns the whole setup as YAML (a backup, or to edit and import again). |
| `theater_assistant.set_remote` | `id`, `hub_device`, `rooms`, optional `name`, `names`, `url`. Link a SofaBaton hub to the rooms it runs (see [Remotes](#remotes)). |
| `theater_assistant.create_hub_devices` | `remote`. Put the remote's equipment on its hub as virtual devices, or add new commands to them. |
| `theater_assistant.remove_remote` | `id`. Forget a remote. |

## Advanced: config reference and import

Everything the screens set, plus fine-tuning (timings, read-back, ordering rules), can be written as YAML and imported with `theater_assistant.import_config`. This is the quickest way to set up a whole house, or to restore one. `theater_assistant.export_config` returns the current setup in the same form, and so does **Diagnostics** on the integration page.

The import is checked first, and nothing changes if it isn't usable. Devices that already exist are updated in place. A full example, for a house with three rooms, a media closet, two receivers, an HDMI matrix, two Fire TVs, a Blu-ray, an Xbox and a PC, is in [examples/house.yaml](examples/house.yaml).

```yaml
devices:
  - id: lr_tv
    name: Living Room TV
    role: display                 # display | processor | switch | source
    area: living_room             # optional: defaults to the HA device's area
    entities: {main: media_player.sony_xr_65a80j}
    room: {id: living_room, default_source: lr_fire_tv}   # room settings, displays only
    power:
      warmup: 25                  # seconds to wait for it to be ready
      ready: "{{ state_attr(main, 'source_list') is not none }}"
    inputs:
      hdmi_3:
        source: HDMI 3            # the device's name for the input
        match: contains           # "HDMI 3 (eARC/ARC)" also matches
        name: From receiver       # friendly name
        from: lr_receiver         # what is plugged in: device, or device.output
        cec_order: sink_input_first   # TV on this input before the receiver powers on
```

The settings, by section:

- **Device:** `id`, `name`, `role`, `area`, `entities` (`main`, plus e.g. `remote`, `power`), `transport` (the entity for play/pause), `volume` (the entity for volume).
- **`power`:**
  - `warmup`, `settle`, and `ready` (a template saying the device is ready);
  - `on` / `off` / `on_extra`: actions, e.g. a Fire TV `WAKEUP`;
  - `state`: a template for on/off. It also works for a device that is never powered, e.g. a PC watched by ping;
  - `never_power`, `always_on`, `controller: none` (power is manual);
  - `wake: last` with `wake_delay`;
  - `busy` (`entity`, `states`, `timeout`): wait instead of sending power commands, e.g. while a Blu-ray is starting;
  - `degraded`: a template meaning "on but not fully working";
  - `unroute_on_release`: when this source is released, move matrix outputs still showing it to their `park` input;
  - `unused_off: false`: never turn this switch or source off for being on with nothing using it (on by default).
  - `outlet: switch.x`: a switched outlet (smart plug or power-strip channel) that powers the device. It is turned on before the device's own power on, which waits up to `outlet_boot` (60 s) for the device's entity to be available again; once the device has been off with nothing using it for `outlet_off_delay` (120 s), the outlet is turned off. For equipment that is rarely used and should draw nothing in standby.
- **`inputs.<port>`:** `source` (or `option` for a matrix), `match: exact|contains`, `aliases`, `name`, `from`, `readback` (the value the read-back returns for this input), `always_select`, `cec_order`.
- **`input_readback`:** an `action` that returns the current input (e.g. a `rest_command` asking the receiver's own API), and a `value` template that reads it from `response`. Use it when the entity's `source` attribute isn't reliable.
- **`input_policy`:** `only_if_different`, `retries`, `retry_delay`, `timeout`, `manual` (inputs are set by hand).
- **`outputs`:** a list of names, or per port `{select, park, name}`. `select` is the matrix entity choosing that output's input.
- **`extras`:** per-input settings, e.g. a sound mode: `{action, field, attribute, by_input: {port: value}, only_if_different, delay_before}`.
- **`external_users`:** either `{id, player}` for a music player (holds the receiver while playing, paused or grouped; takes the room when it starts playing; taken by turning it off or stopping it), or `{id, active (template), playing (template, defaults to active), on_take (actions, each may have a condition)}` for anything else.
- **`room`** (on a display): `id`, `name`, `sources` (the order shown), `hidden_sources`, `default_source`, `audio`, `not_a_room` (a second screen in the same room), `music_takes_tv_off`, `hub_activity_select`.
- **`activities`** (top level): `{id, name, members: [{room, source, mute}]}`.

Templates can use the device's entities by role: `main`, `remote`, `status`, and so on.

## Troubleshooting

- **A TV shows only some inputs in its settings.** It hasn't been on since it was added. Turn it on once; Theater Assistant remembers its inputs from then on.
- **The room shows `degraded`.** Open `sensor.ta_<room>_av_status` and look at `last_run`: each step, its result, and how long it took. A Blu-ray that came up "half-on" (on, but its remote control service didn't start) is reported this way on purpose. The player needs a restart at the unit.
- **The room's source shows "Other".** The TV or receiver is on an input that isn't connected in Theater Assistant, e.g. a TV app. Connect that input, or ignore it.
- **What would it do?** Run `theater_assistant.plan` for the room and source. It returns the path and every input it would set, without touching anything.
- **Repairs** (Settings › Repairs) lists anything in the setup that needs a look: devices without a room, a TV without an area (so it makes no room), entities that no longer exist, and inputs with a name but nothing connected.
- **SofaBaton: "No cached structural snapshot".** The Sofabaton X integration hasn't read that hub yet. Theater Assistant refreshes the hub's cache once by itself; if that fails too (the hub is busy, or a Sofabaton X update changed its internals), select the hub in its Control Panel and press **Refresh all**.
- **SofaBaton: "hub_busy".** Another write to the hub is still running (creating devices takes about 40 s each). Wait for it to finish.
- **SofaBaton: a step does nothing.** Run **Check activities** in the panel's Remotes tab: it flags a missing delay (at least 0.5 s). Also check the activity was synced to the hub and the remote. The room's `last_run` shows every command that arrived, in order.
- **Debug logs:** in `configuration.yaml`, add `logger: logs: custom_components.theater_assistant: debug`.

## Not yet

- Sending IR through a SofaBaton hub (e.g. Xbox power). For now the hub sends it itself, as its own IR device in the activity.
- Releasing equipment automatically when a room changes source outside Theater Assistant (e.g. the TV remote switching input). It happens at the next watch or off. A room turned off outside Theater Assistant is handled (see [How room off works](#how-room-off-works)).
- Checking which input an activity picks for each device (the hub's snapshot doesn't say), or its button mapping.
- Editing the wiring from the sidebar panel (it's read-only for now).

## Support

- Repository: [github.com/heatvent/ha-theater-assistant](https://github.com/heatvent/ha-theater-assistant)
- Issues: [github.com/heatvent/ha-theater-assistant/issues](https://github.com/heatvent/ha-theater-assistant/issues)

## Credits

Written by heatvent, developed with [Claude Code](https://claude.com/claude-code).

## License

[MIT](LICENSE). Unofficial: not made or supported by Control4 (Snap One), SofaBaton, Sony or Amazon. Product names are trademarks of their owners and are used only to identify the devices it works with.
