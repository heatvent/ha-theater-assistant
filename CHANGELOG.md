# Changelog

## 1.8.2 - 2026-12-08

- **Remote keys work while the matrix doesn't answer.** With the matrix's network control offline, a watch can't confirm its route, so the room's path can't be read and it had no source: keys from the kiosk (`remote.ta_<room>`) were dropped (Living Room, 2026-12-06). Now, when the path can't be read, the room's keys go to the source its latest watch asked for, until the room is turned off. `source_device` / `source_remote` on the room entities show it too.

## 1.8.1 - 2026-12-01

- **The unused-off sweep no longer turns off a Fire TV someone is watching.** With the matrix's network control offline, Theater Assistant can't read which input feeds a room. When someone watched the Theater from another remote (Control4), its trace stopped at the receiver, so the Theater Fire TV looked unused and was turned off every 6 minutes (2026-11-30, 21:06–22:42). Now a room that is on but whose path can't be read counts as using every device it could reach, so nothing it might be watching is released or swept. The same applies to room off, hub Power Off and outlet cut-off.

## 1.8.0 - 2026-11-30

- **Devices on a switched outlet.** A device's `power` can name an `outlet` (a smart plug or power-strip channel). Theater Assistant turns the outlet on first and waits for the device to answer (`outlet_boot`, 60 s) before its usual power on, and turns the outlet off once the device has been off with nothing using it for `outlet_off_delay` (120 s). These runs are in Diagnostics (`house_runs`). For rarely used equipment, such as a Blu-ray player, that should draw nothing in standby.

## 1.7.2 - 2026-11-30

- **A hub the Sofabaton X integration hasn't read yet is refreshed by itself.** Creating a remote's devices or checking its activities used to stop with "No cached structural snapshot" and ask you to press Refresh all in the Sofabaton X Control Panel. Theater Assistant now runs that refresh for the hub once and carries on; the message only appears if the refresh doesn't work (the hub is busy, or a Sofabaton X update changed its internals, since it has no action for this).

## 1.7.1 - 2026-11-29

- **No Watch/Listen menu when the receiver wakes over HDMI.** With the Fire TV's Power On first in the activity, the Fire TV wakes the receiver before the TV is up. For a few seconds after that the receiver's API can report another input, though it is already on FIRE TV, so Theater Assistant selected FIRE TV again and the Sony opened its Watch/Listen menu (Living Room, 21:21). Now, when a device came on less than 30 s ago and its read-back disagrees, the input is read again for up to 6 s before anything is selected. The run shows `settled` (it was right) or `differs` (it is then selected), with what was read.

## 1.7.0 - 2026-11-29

- **Shared equipment nobody uses is turned off.** A matrix or a source that has been on for 5 minutes with no room and no music using it is released, e.g. the matrix that a Blu-ray going half-on then to standby woke over HDMI (seen 2026-11-29, 18:37). Only switches and sources Theater Assistant powers; `unused_off: false` in a device's `power` opts out. Checked every minute, and never while a room is starting or stopping or a hub command is running. The runs are in Diagnostics as `house_runs`.

## 1.6.1 - 2026-11-29

- **Outside-off cleanup after a quick restart of the room.** Theater Assistant ignores a TV reporting off for 60 s after it turned the room off itself (the TV can report late). That window now ends as soon as the room comes back on, so turning it off with the TV remote right after is cleaned up. Found live: Powered Off, a watch, then the TV remote within a minute left the receiver, Fire TV and matrix on.
- **Volume 0 always unmutes** (when the device can mute). A TV that has just come on may not report its mute state yet, so 1.6.0's check missed the Bar TV.

## 1.6.0 - 2026-11-29

- **A room turned off outside Theater Assistant is cleaned up.** When the TV's own remote or Control4 turns a room off, Theater Assistant now notices the TV staying off for 30 s and releases what the room used, like a room off: a Fire TV or the matrix no longer stays on (seen 2026-11-29 in the Theater). Anything another room or a music zone uses stays on. A TV that goes unavailable doesn't count.
- **Remotes in backups.** `export_config`, `import_config` and Diagnostics now include the remotes (`set_remote`), so a restored setup keeps its hubs.
- **Remotes tab in the sidebar panel.** Each SofaBaton hub with its rooms and devices, and **Check activities**: reads the hub's activities and shows their start and off steps with delays, flagging Theater Assistant commands with no delay between them, and devices not on the hub yet.
- **Clearer hub errors.** "No cached structural snapshot" now says to press Refresh all for that hub in the Sofabaton X Control Panel.
- **Volume 0 unmutes.** A TV that was muted is unmuted after Volume 0, so Volume Up works (the Bar TV started muted and at 0).

## 1.5.6 - 2026-11-29

- **A source's hub Power Off is no longer lost when it comes before the route change.** On an activity switch the hub can send the old source's Power Off (Theater FTV Power) before the step that moves the room to the new source (the matrix to the Blu-ray). TA kept the source on because a room still used it, and nothing checked again, so the Theater Fire TV stayed on. A kept hub Power Off is now retried after each later command from that hub for 30 s, and released once no room uses the device. A Power On or input for it in that window cancels it.

## 1.5.5 - 2026-11-29

- **"Volume 0" on hub devices.** Every virtual device with volume (receivers, a TV that is its room's audio) gets a Volume 0 command: an activity can start a room silent with a step in the SofaBaton app, e.g. the Bar in Theater/Bar. It runs in the activity's order, once the device is ready. Run `create_hub_devices` again to add it to devices already on a hub.

## 1.5.4 - 2026-11-29

- **A hub's Power On is sent in the background**, so the hub's next command runs at once. A Fire TV's turn_on goes over ADB and took about 2.8 s, holding up the whole start when it came first.
- **Power On isn't sent twice.** A device told to turn on less than its warmup ago that doesn't report "on" yet (a Bravia TV a few seconds late) is waited for instead of being sent Power On again. Once it has come up, a later Power On (it was turned off again) is sent as usual.

## 1.5.3 - 2026-11-29

- **Faster hub starts.** A hub's Power On is now sent and the next command runs straight away, so devices boot together instead of one after another. The device's next step (its input) is what waits for it to be ready, so the order still holds: the TV is on HDMI 3 before the receiver's Power On runs. A device with a settle time (the matrix) still gets it before it is routed, counted from when Power On was sent. In the activity, put the source's Power On right after the matrix input, so it boots alongside the TV. Living Room Fire TV took 16 s on 1.5.2.

## 1.5.2 - 2026-11-29

- **Hub commands run in the activity's order.** Power On and input commands from one hub now run one at a time, each after the last has finished (a TV once it is ready), like Watch. Before, they ran as they arrived: in the first live run the Living Room receiver came on and switched input while the TV was still starting, against the "TV on HDMI 3 before the receiver" rule that keeps the Sony Watch/Listen menu away. A Power Off batch waits for a start still running. Volume, mute and keys don't wait.

## 1.5.1 - 2026-11-29

- **`create_hub_devices` never takes over another kind of device.** Only an IP device of the same name counts as one to update; if the hub has an IR or Bluetooth device with a virtual device's name (a hub's Bluetooth "Living Room Fire TV"), nothing is created and the error names it.
- **`set_remote` has `names`**: another name on the hub for a device (device id, or device.output for a matrix output), e.g. `{lr_fire_tv: LR Fire TV Power}`.

## 1.5.0 - 2026-11-29

- **SofaBaton remotes, first version** (docs/PLAN-remotes.md). Theater Assistant can put a virtual device on a SofaBaton hub for each piece of equipment a remote's rooms use, and carry out their commands. You build activities in the SofaBaton app with those devices, so what each activity does is visible there.
  - `theater_assistant.set_remote`: a remote is a Sofabaton X hub plus the rooms it runs.
  - `theater_assistant.create_hub_devices`: creates the virtual devices on that hub (one per matrix output), with every command calling Theater Assistant's webhook directly (not the Sofabaton X listener). Running it again updates them; activities are left alone. Needs the Sofabaton X persistent cache on.
  - **Commands:** Power On (and wait until ready); an input (power on if needed, switch only if different, then the input's sound mode); Power Off as a **release**, so a device another room or a music zone uses stays on (Power Offs from one hub are released together, and a room whose TV got Power Off doesn't keep anything on); volume and mute (a held key queues at most 3 steps); keys for Fire TV sources.
  - A receiver input or power-on from a hub takes the receiver from music, like Watch.
  - Commands from one hub show as a "hub" run in its rooms' last run.
  - **Build activities with a delay of at least 0.5 s after every step**: the hub drops a command sent right after another.
- The receiver music takeover in Watch is now a shared step (no change in behaviour).

## 1.4.3 - 2026-11-29

- **The matrix re-routes before the source and receiver come on.** When a watch has to change a switch's route (the matrix output still on another room's cube), the source it picks and the device behind that output now wait for the route. Before, all devices came up together. The cube woke the Living Room receiver by CEC 3 s before the matrix switched, and the late switch reached an already-on receiver as a new source, popping the Sony's Watch/Listen menu. A route that is already right adds no wait. A wait that would deadlock (the switch already waiting on that device) is skipped.

## 1.4.2 - 2026-11-28

- **A device turned off by something else during or right after a watch is turned back on.** The cause seen live: Amp Zone Player powering its receiver down about 5 s after TA unjoined the receiver's zone, while the input stayed the same, which left the Theater with a TV and no sound.
  - At the end of a watch, every device of the path that Home Assistant powers is checked again.
  - For 60 seconds after the watch, the first time one of them goes off (while the room is on, not starting or stopping), it's powered on again, rerouted and given its sound mode. This shows as a "kept on" run.
  - Room off, music taking the room, and a new watch end the guard.

## 1.4.1 - 2026-11-27

- **The turntable takes the Theater again.** Template users (`active`) now take a room with "Turn the TV off when music takes the audio" when they turn true, after the same 3 seconds, as music players do. 1.4.0 only watched music players.
- **Paused or grouped music is taken on Watch.** A music player holds the receiver while playing, paused, or idle but still in a group: Watch turns it off, and room off keeps the receiver on. Only starting to play takes the room. A lone idle player doesn't hold (MA players sit idle while their receiver is off).
- **Sound mode read-back.** Home Assistant re-reads the receiver (`homeassistant.update_entity`) before "already" and after sending, since songpal's `sound_mode` lags. A mode that still didn't take after a second send is logged as **not applied**, not "sent again".
- **Activities go off together.** When music takes one room of a running multi-room activity, its other rooms go off too (activity setting **Go off together**, on by default).
- `media_player.ta_<room>` supports play/pause (forwarded to the source's player), and shows play, pause and skip only when that player supports them.
- `remote.ta_<room>`: for a source with manual power, `no_remote` reads "<source> power is manual and it has no remote in Home Assistant".
- Hub parking: a room that is starting keeps the shared hub only if it uses the current activity.
- **Watch no longer stops the whole house's music.** A grouped music player is unjoined (the group plays on), a group leader with members is left playing (logged "left playing"), and only a lone player is turned off or stopped.
  - **Music on this receiver** no longer offers Music Assistant's own players: stopping one stops the shared stream in every room. Pick the zone player (e.g. Amp Zone Player) only. The example house lists only those.
- **Room off covers what the last watch turned on,** even when something else changed the path since (the turntable moving the receiver's input left the Theater Fire TV on). Devices another room or music uses are still kept.

## 1.4.0 - 2026-11-27

- **SofaBaton hub sync.** A room's hub activity select is set to "Powered Off" when the room is turned off, when music takes it, or when its TV is seen off for 15 seconds. Never while the room is starting, and not when it is already Powered Off, unavailable or unknown.
  - A hub shared by two rooms: the room that borrows it lists the activities it uses (Room setting **This room uses the hub only in these activities**). The hub is parked only when no room that is on still uses its current activity.
  - The step is in the room's last run.
- **Sound mode when watching** (receiver settings): a sound mode per input.
  - Set after the input is routed, and sent once more if it didn't show up.
  - Set again when the receiver comes on by itself, unless music is playing on it.
- **Room remote:** `remote.ta_<room>` sends keys to the remote of the source the room is watching, and does nothing (logging why) for a source Home Assistant doesn't control.
  - `media_player.ta_<room>` shows `source_device`, `source_remote` and `audio_entity`.
- **Multi-room activities:** a start volume per room, besides muted.
- The example house: the Bar shares the Theater's hub in "Theater/Bar Fire TV", and the Blu-ray has its remote.

## 1.3.0 - 2026-11-27

- **Music can take a room back.** A TV's Room settings gain "Turn the TV off when music takes the audio" and the room's SofaBaton hub activity select.
  - When one of the receiver's music players starts playing while the room is on, and keeps playing for 3 seconds, the TV side turns off: the TV, its sources, and whatever else no other room needs.
  - The receiver stays with the music, and the hub is set to "Powered Off".
  - The run is logged as "taken by <player>".
- **Music on this receiver:** a receiver lists the music players that play through it, e.g. its Music Assistant players and its Amp Zone Player zone.
  - Watching TV turns a playing one off, or stops it if it can't be turned off.
  - Room off keeps the receiver on while one plays.
  - A player counts as using the receiver only while it plays or buffers.
- `external_users` accept `{id, player}`. Other uses, such as a turntable, keep their `active` template and `on_take` actions.

## 1.2.0 - 2026-11-27

- **Sidebar panel** (admins only, read-only):
  - **Rooms:** state, what it's watching, the path, problems, a dry-run **Show plan** per source, and the last run step by step.
  - **Equipment:** room, power, control and monitoring, inputs and outputs, and who is using it.
  - **Wiring:** a diagram with the paths in use highlighted live.
- **Device settings gain three sections:**
  - **Room** (TVs): default source, and hidden sources.
  - **Used by music** (receivers): pick the speakers player.
  - **Power:** turned on and off by Home Assistant, a SofaBaton hub (an IR command to a hub device), by hand or never; plus an "on/off shown by" entity.
- **Multi-room activities** are their own entries: add and edit them on the page. Existing ones move over on load.
- **What a device is** is guessed first from its integration (Bravia → TV, Songpal or Denon → receiver, Fire TV, Blu-ray or Xbox → source, gofanco → matrix).
- TVs are no longer offered as "fed by" (they have no outputs). Wiring that goes round in a loop is refused.
- **New `theater_assistant.export_config`** returns the whole setup as YAML.
- **Repairs notices:** devices without a room, a TV without an area, missing entities, and named inputs with nothing connected.

## 1.1.6 - 2026-11-27

- **Adding a device reads it.** Theater Assistant reads the HA device's model, its inputs (a TV's or receiver's input list, a matrix's options) and its outputs (one per matrix output, else one "HDMI out"), and guesses what it is.
  - A device that is off and has never reported its inputs is turned on to read them, then turned back off.
  - A second page lets you give inputs and outputs friendly names, or leave an input out.
- **Inputs are remembered:** each device's input list is kept whenever it is on, so the settings page shows every input even while a TV is off.
- **Friendly names** appear in every dropdown, e.g. "Living Room Receiver › From matrix (FIRE TV)". A folded "Names" section in the settings renames them.
- The device's model is saved with it.
- **README rewritten:** install, adding devices, the settings page, rooms, watch and room off, music, actions, the full config reference, and troubleshooting.

## 1.1.5 - 2026-11-27

- **Device settings are one page:** name, what it is and room (area), then two sections.
  - **Inputs:** one dropdown per input, named as the device names it (its source list, or a matrix's options), listing every other device's outputs.
  - **Outputs:** one dropdown per output, listing every other device's inputs, e.g. set the matrix's out 1 to "Bar TV › HDMI 3".
  - A cable can be set from either end; the other device is updated too.
  - A TV is an endpoint: inputs only.
- A device that lists its inputs only while on (Sony TVs) shows a hint and an "Add an input" field.

## 1.1.4 - 2026-11-27

- **The integration page is just the list of devices.**
  - Theater Assistant no longer makes devices of its own. The "Theater Assistant (House)" device and the per-room devices are removed.
  - The room entities keep their names and ids, sit under their TV's entry, and get the room's area.
  - The house-wide devices sensor stays, without a device.
- Each device's entry is titled with just its name. Its room and connections are in its settings.

## 1.1.3 - 2026-11-27

- **Settings screens instead of YAML.**
  - **Add device:** pick the Home Assistant device and what it is (TV, receiver, matrix, source). Its entities and room (area) come from the device. A device HA can't control can be added with just a name and a room.
  - **Device settings** is a menu:
    - **Room & name:** for a TV, it shows its room and each source's path.
    - **Connections:** one dropdown per input, named as the device names it (e.g. "HDMI 3 (eARC/ARC)"). Pick the device feeding it, or "Not connected". It also shows what this device feeds.
- Every save is checked against the whole house, and the form says what's wrong (e.g. one output plugged into two inputs).

## 1.1.2 - 2026-11-27

- Moving a room device under its display uses the device's single subentry (`config_subentry_id`), as HA 2026.11 expects, instead of the deprecated `config_entries_subentries`.

## 1.1.1 - 2026-11-27

- The room device links to its TV with `via_device_id`; 1.1.0 used `via_device`, which HA 2026.11 warns about.
- A room device that existed before 1.1 is moved into its display's entry explicitly, instead of HA moving it silently, which HA 2026.11 also warns about.
- An import updates existing devices in place instead of removing and re-adding them, so the room entities aren't recreated.

## 1.1.0 - 2026-11-27

- **A list of devices.** The integration page has one entry per device; each says which room (HA area) it is in and what feeds its inputs. Titles read like "Living Room Receiver · Living Room · fed by HDMI Matrix out 4".
- **Rooms are worked out:** a room is an area with a display. Audio is the receiver feeding the display, or the display itself; sources are everything the wiring reaches. Overrides live on the display (`room:`). The room's entities sit under its display, and its device gets the area.
- **Room off follows the Control4 rule:** everything located in the room goes off, plus whatever elsewhere on its path no other room uses. never_power, always_on and active external users are still kept.
- A room watching a source that reports off shows `degraded`.
- `input: {control: {by: none}}` makes input selection a manual step; `power: {control, monitor}` is accepted.
- 1.0 entries are migrated on load: each room moves onto its display. 1.0 YAML with `rooms:` still imports.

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
