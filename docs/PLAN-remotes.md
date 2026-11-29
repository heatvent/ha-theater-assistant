# Theater Assistant: SofaBaton virtual devices

Plan for making remotes plug and play. Status: plan, nothing built. Based on a pilot on the Living Room X1S hub on 2026-11-29 (§2).

## 1. Goal

Today the link between a remote and a room lives in hand-written automations (`sofabaton_lr.yaml`, `sofabaton_theater.yaml`): Wi-Fi commands are matched by name and turned into `ta_<room>` calls. Nobody can see from the SofaBaton app what an activity does, and a new house needs those automations written by hand.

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
| The SofaBaton app lets you choose an input per device that has inputs (not, e.g., a Fire TV). Building the activity in the app stores it correctly; the integration's `device_to_activity` action lost the first device's input when a second device was added. | User; Control Panel shows "TA Test Receiver (Input FIRE TV), TA Test Matrix (Out4 In1)". |

Two rules follow, and the design depends on both:
1. **Every step of an activity needs a delay** (2 s worked; the shortest safe value is not tested).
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

`create_wifi_device` allows 10 commands. That fits a TV, a receiver and a matrix output; a source with keys needs more (§8).

## 4. What Theater Assistant does with each command

| Command | Action |
|---|---|
| Power On | Turn the device on if it's off, and wait until it's ready (a TV until it reports inputs). Already on: nothing. |
| Input X | Make sure it's on; read the current input and switch only if different; then per-input extras (the receiver's sound mode). For a matrix output: route it. |
| Power Off | **Release**, not a blind off: turn it off unless another room or a music zone is using it (logged "kept, used by theater"). |
| Volume / Mute | To the device. |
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

with a delay after every step.

Theater Assistant also **checks each activity** (it can read activities through the integration, §6) and warns, per activity:
- a step without a delay (or under the tested minimum);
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

## 8. Open questions (test before building)

- **Shortest safe delay** between steps (2 s worked; try 1 s and 0.5 s). Long activities add up: 8 steps × 2 s = 16 s.
- **More than 10 commands** on a device: does `set_wifi_command` without a `command_id` add an 11th to a `create_wifi_device` device, and does it stay usable as an input?
- **Physical remote** starting an activity sends the same commands as starting it from Home Assistant (expected, not tested).
- **What the hub does on an HTTP error or a slow reply.** Theater Assistant must answer at once (200) and do the work afterwards.
- **Fire TV cubes**: they are Bluetooth devices on the hubs today (keys with no lag). Keep them as they are for keys, and add a virtual device only for power, so sharing and release are respected? Or keys over IP too?
- **Volume buttons**: bound to the virtual receiver's Volume Up/Down. Is the 2 s rule only for activity steps, or do quick volume presses get dropped too?
- **The integration's format.** Reading activities uses the Sofabaton X export (`export_snapshot`, schema 4), a third-party format that can change; the check in §5 should fail softly when it does.

## 9. Not in this plan

- Building activities from Theater Assistant (the integration's `device_to_activity` action lost inputs in the pilot).
- IR devices on the hub (unchanged).
- Remotes other than SofaBaton. The same idea fits any hub that can call a URL per command; Theater Assistant's webhook is not SofaBaton-specific.
