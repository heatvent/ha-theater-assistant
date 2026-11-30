# Theater Assistant: SofaBaton virtual devices

Plan for making remotes plug and play. Status: built in 1.5.0–1.5.6 (2026-11-29) and in use on both of this house's hubs; the old automation files are gone. Kept as the design record with the pilot results. The [README](../README.md#remotes) describes how to set it up. Based on a pilot on the Living Room X1S hub on 2026-11-29 (§2).

## 1. Goal

Before 1.5, the link between a remote and a room lived in hand-written automations (`sofabaton_lr.yaml`, `sofabaton_theater.yaml`): Wi-Fi commands were matched by name and turned into `ta_<room>` calls. Nobody could see from the SofaBaton app what an activity did, and a new house needed those automations written by hand.

The plan turns it around:
- **Theater Assistant puts a virtual device on the hub for each piece of equipment it controls**: "LR Receiver", "LR TV", "Matrix → Living Room", and so on. Each has the commands a SofaBaton device normally has: Power On, Power Off, one per input, volume, keys.
- **The user builds activities in the SofaBaton app** with those devices, exactly as with IR devices: pick devices, pick an input for each. What an activity does is visible in the app.
- **Each command calls Theater Assistant directly over HTTP**, and Theater Assistant carries it out over IP with what it already does well: power confirmed, inputs read back and only switched when different, sound mode per input, and shared equipment kept on while another room or a music zone uses it.

The hub supplies the activity logic the user can see; Theater Assistant adds IP control of devices the SofaBaton can't reach (Sony receivers, the matrix, Bravia TVs) and the knowledge the hub doesn't have (what the other hub and music are using).

## 2. What the pilot showed

Two test Wi-Fi devices (a receiver and a matrix output) on the Living Room hub, with every command pointed at a logging webhook. Activities started and stopped from Home Assistant (`select.x1s_hub_activity`).

| Finding | Evidence |
|---|---|
| Power On / Power Off are sent once per transition, to every device, in the activity's order. | Off → activity: Power On to both; activity → Off: Power Off to both. |
| Switching between two activities that share devices sends **no power**, and **does send each device's input** for the new activity. | A → B: only the new inputs arrived. |
| Inputs are sent at every activity start and switch. | Every run sent them (once delays were set). |
| **The hub drops a command fired right after another one.** With 0 s between steps, one input was lost every time; with 2 s between steps, all four commands arrived in order. | Runs at 12:28 and 12:47 (receiver input missing) vs 12:59 (all arrived). |
| Commands must go **straight to Home Assistant** (an HA webhook). Through the Sofabaton X integration's own listener (port 8060), input commands were lost ("request timed out from 192.168.68.143"). | First pilot round; also the 11-28 "Power On but never the input" incidents that the LR fallback automation papers over. |
| The activity select reports the new activity **partway through** the sequence, before the last inputs. | 13:00:01.7 activity change, 13:00:02.5 last input. |
| The SofaBaton app lets you choose an input per device that has inputs (not, e.g., a Fire TV). The integration's `device_to_activity` action stores them the same way. | Control Panel: "TA Test Receiver (Input FIRE TV), TA Test Matrix (Out4 In1)", built both ways. |
| **0.5 s between steps is enough**: every command arrived, in step order, on 3 of 3 starts. | 13:22 runs. The Control Panel's delay field takes fractions. |
| A device can have **more than 10 commands**: `set_wifi_command` without a `command_id` adds one, and it fires. | 11th command "Key Back" reached Home Assistant. |
| A command whose address doesn't answer is **skipped**; the rest of the activity still runs on time. | Power On aimed at a closed port; the other three arrived. |
| The **physical remote** starts an activity with exactly the same commands. Quick presses all arrive (5 of 5); a held key repeats after 0.5 s, then about 10 per second, none lost. | 13:52, Living Room remote. |
| Commands sent with **no gap at all** are dropped (1 of 5 arrived); 0.1 s apart, all arrive. | `remote.send_command` from Home Assistant. |

Two rules follow, and the design depends on both:
1. **Every step of an activity needs a delay of at least 0.5 s.**
2. **Every virtual-device command calls Home Assistant directly**, never the integration's listener.

## 3. Virtual devices

One virtual device per Theater Assistant device, except a matrix, which gets **one per output** (an activity can set only one input per device, and a room uses one output). They're named after the Theater Assistant devices, e.g. "LR Receiver", "Matrix → LR".

| Device | Commands |
|---|---|
| TV (display) | Power On, Power Off, one per connected input. Volume Up/Down and Mute if the TV is the room's audio (Bar). |
| Receiver (processor) | Power On, Power Off, one per connected input, Volume Up, Volume Down, Mute. |
| Matrix output (switch) | Power On, Power Off (the matrix's power, shared), one per matrix input ("Theater Fire TV", "LR Fire TV", "Blu-ray"). |
| Source (Blu-ray, Fire TV) | Power On, Power Off; keys (Up, Down, Left, Right, OK, Back, Home, Menu, Play/Pause, Rewind, Fast Forward) where Home Assistant has a remote for it. |

Inputs are only the ones wired in Theater Assistant, named as in Theater Assistant ("FIRE TV" on the receiver becomes "Fire TV" if that's its label).

**Each command is an HTTP POST** to a Theater Assistant webhook (local only, random id per install), with a JSON body such as `{"device": "lr_receiver", "command": "input", "input": "fire_tv"}` or `{"device": "matrix", "output": "out_4", "command": "power_on"}`. The hub doesn't need to know anything else.

**How they're created:** with the Sofabaton X integration's actions:
- `create_wifi_device` (name, commands, which is Power On / Power Off, which are inputs);
- then `set_wifi_command` for each command, to set its URL and body (this needs the integration's **persistent cache** turned on; Theater Assistant checks and says so).

`create_wifi_device` takes up to 10 commands; more are added afterwards with `set_wifi_command` (no `command_id`), which the pilot confirmed works.

## 4. What Theater Assistant does with each command

| Command | Action |
|---|---|
| Power On | Turn the device on if it's off, and wait until it's ready (a TV until it reports inputs). Already on: nothing. |
| Input X | Make sure it's on; read the current input and switch only if different; then per-input extras (the receiver's sound mode). For a matrix output: route it. |
| Power Off | **Release**, not a blind off: turn it off unless another room or a music zone is using it (logged "kept, used by theater"). |
| Volume / Mute | To the device. A held key arrives about 10 times a second: each press is one step, and presses that arrive while one is still being sent are merged into the next. |
| Keys | To the device's remote entity. |

Commands are carried out as they arrive. Theater Assistant keeps working out each room's state from the devices (TV input → receiver input → matrix output → source), as now, so rooms, `media_player.ta_<room>`, the kiosk and the music hand-off keep working whoever drives the equipment.

**What it no longer needs:** per-hub automations, Wi-Fi command names, the activity → room table, and the "no input arrived" fallback.

**Hub parking stays**: when a room goes off by some other path (kiosk, music taking the room, TV remote), the hub is set to Powered Off, as today, so the remote starts cleanly next time.

## 5. Order of steps

The hub sends commands in the activity's order, so the order the user builds matters. Today's rules in the engine (TV on HDMI 3 before the receiver powers on; matrix routed before the source and receiver come on; Blu-ray wakes last) become the **recommended order**:

1. Matrix output: Power On, then its input.
2. TV: Power On, then its input.
3. Receiver: Power On, then its input.
4. Source: Power On.

with a delay of at least 0.5 s after every step (an 8-step activity takes about 4 s).

Theater Assistant also **checks each activity** (it can read activities through the integration, §6) and warns, per activity:
- a step without a delay, or under 0.5 s;
- a receiver or source powered on before the matrix output's input step;
- a Theater Assistant device powered by something other than its virtual device (e.g. an IR receiver device in the same activity), which would fight;
- a device used by two activities on two hubs with different inputs at the same time (informational).

## 6. Setup in Theater Assistant

A **Remotes** section on the integration page:

1. **Pick a hub** (from the Sofabaton X integration). If its persistent cache is off, say so and link to the Control Panel.
2. **Pick the devices to put on it**, ticked by default for the rooms near the remote. **Create on hub** makes the virtual devices and sets their commands. Re-running it updates them (names, inputs) without touching activities.
3. **Build activities in the SofaBaton app**, with the recommended order and delays shown right there.
4. **Activities** list, per hub: each activity with its devices and inputs as the hub stores them, the warnings from §5, and **Show plan**, the dry run of what it will do: "TV on, HDMI 3; matrix out 4 → LR Fire TV; receiver on, FIRE TV, AFD Movie; LR Fire TV on".

The sidebar panel's Equipment tab gains one line per device: "On hubs: Living Room X1S, Theater X1S".

## 7. Moving this house over

Per hub, one at a time, with the old setup kept until the new one is tested:
1. Create the virtual devices for that hub's rooms.
2. Build the activities in the app (Living Room: Fire TV, Theater Fire TV, Blu-ray; Theater: Fire TV, Xbox, Blu-ray, Plex PC; Theater + Bar).
3. Test each activity, switching between them, and off.
4. Remove the "Living Room HA" / "Theater HA" / "Bar HA" Wi-Fi devices from the hub, and `sofabaton_lr.yaml` / `sofabaton_theater.yaml` from Home Assistant.

The Xbox stays an IR device on the Theater hub (its power is an IR toggle); Theater Assistant already treats its power as the hub's.

## 8. Questions

Answered by the tests on 2026-11-29 (§2):
- **Shortest safe delay:** 0.5 s.
- **More than 10 commands:** yes, added with `set_wifi_command`.
- **Physical remote:** same commands as starting from Home Assistant; quick and held keys all arrive.
- **Home Assistant not answering:** that command is skipped, the rest of the activity carries on. Theater Assistant should still answer at once (200) and do the work afterwards, so a slow device never holds the hub.
- **Fast presses:** fine from the remote; only commands with no gap at all are dropped.

Still open:
- **Shorter than 0.5 s** (0.25 s) was not tried.
- **A slow reply** (an address that accepts the connection and never answers), as opposed to one that refuses it, was not tried.
- **Fire TV cubes**: they are Bluetooth devices on the hubs today (keys with no lag). Keep them as they are for keys, and add a virtual device only for power, so sharing and release are respected? Or keys over IP too?
- **The integration's format.** Reading activities uses the Sofabaton X export (`export_snapshot`, schema 4), a third-party format that can change; the check in §5 should fail softly when it does.
- **The integration's write actions** fail once on a device just created ("This device changed on the hub after you loaded it"); the second try works. Theater Assistant should retry once.

## 9. Not in this plan

- Building activities from Theater Assistant. The integration's `device_to_activity` action works (§2), so a later version could offer "create a starter activity" with the recommended order and delays; for now the user builds them in the app, where they can see them.
- IR devices on the hub (unchanged).
- Remotes other than SofaBaton. The same idea fits any hub that can call a URL per command; Theater Assistant's webhook is not SofaBaton-specific.
