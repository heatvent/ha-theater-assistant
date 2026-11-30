# Theater Assistant 1.1: the settings layout

Plan for SPEC §10 (the user's layout of 2026-11-27): rooms from HA areas, equipment that is an HA device or a label, control and monitoring set per function, and connections made from the input side. Status: built in 1.1–1.2 (2026-11-27); kept as the design record. The [README](../README.md) describes how it works today.

## 1. What stays the same, and what moves

- **The engine.** Paths, watch, release, the run log, and the trace from devices. 1.1 changes how the house is described and edited, not how it is run.
- **Entity ids.** `ta_<room>` stays, so the LR kiosk, SofaBaton and universal-player wiring keep working. A room keeps its `id` and gains an `area`; for a new room the id defaults to the area id.
- **The import.** 1.0 YAML still imports. Each old key maps onto the new model (§3), so this house can be re-imported as is, or in the new form.
- **Config entry data** changes shape: one subentry per **device**, and rooms are worked out from the devices (decided by the user, see §4). The entry made today is migrated on load (config entry version 1 → 2): each room subentry is folded into overrides on its display device, with nothing to re-enter.

## 2. The model in 1.1

```yaml
rooms:
  - area: living_room            # HA area id; name comes from the area
    id: living_room              # optional, defaults to the area id; fixes the ta_ entity ids
    display: lr_tv
    audio: lr_receiver
    sources: [lr_fire_tv, theater_fire_tv, blu_ray]
    default_source: lr_fire_tv

equipment:                       # "devices:" is still accepted
  - id: theater_receiver
    name: Theater Receiver
    ha_device: 5f0c...           # HA device id; or `label: true` for label-only
    area: media_rack             # defaults to the HA device's area
    role: processor
    power:
      control: {by: ha}          # ha | sofabaton | none
      monitor: {by: ha}          # ha (entity/template) | assumed | none
      never_power: false
    input:
      control: {by: ha}          # select_source / select_option
      monitor: {by: ha, readback: {...}}   # 1.0's input_readback
    volume:    {control: {by: ha}, monitor: {by: ha}}
    transport: {control: {by: ha}, monitor: {by: none}}
    inputs:
      fire_tv: {label: Fire TV, select: FIRE TV, readback: "extInput:mediaBox", from: matrix.out_3}
      retro:   {label: Turntable, select: RETRO HIFI, from: turntable}
    outputs: {hdmi_out: {label: HDMI out}}
    advanced: {warmup: 15, only_if_different: true, ...}

  - id: xbox
    name: Xbox
    ha_device: <xbox console device>
    role: source
    power:
      control:
        by: sofabaton
        action: {...}            # see question 2
      monitor: {by: ha, entity: media_player.xboxone}   # see question 3

  - id: plex_pc
    name: Plex PC (troubleshooting)
    ha_device: <HASS.Agent device>
    role: source
    power: {never_power: true, monitor: {by: ha, entity: binary_sensor.plex_pc}}

  - id: turntable
    name: Turntable
    label: true                  # HA never controls or monitors it
    area: theater
    role: source
```

What the new fields change in the engine:
- **Monitored power** (`monitor.by: ha`) is used for the source too. The plan waits for the Xbox to really be on, and when a room traces to a monitored source that is off, the room shows `degraded` ("Xbox is off") rather than `on`.
- **`assumed`** is today's `trusted: false`. **`none`** shows "manual" in the plan and "unknown" in the devices sensor, like the Xbox and Plex PC in 1.0.2.
- **Control `none` for input**, e.g. a TV whose input can't be set from HA: the step shows "manual: set HDMI 3", and the run carries on.
- **Label-only equipment** has ports and takes part in paths, but is never powered, selected or read.

## 3. 1.0 keys → 1.1

| 1.0 | 1.1 |
|---|---|
| `devices:` | `equipment:` (both accepted) |
| `entities: {main: ...}` | from `ha_device`, still overridable |
| `power.controller: ha / none / sofabaton` | `power.control.by` |
| `power.state` (template) | `power.monitor` (`by: ha`, template) |
| `power.trusted: false` | `power.monitor.by: assumed` |
| `power.never_power` | unchanged |
| `inputs.<p>.source` / `option` | `inputs.<p>.select` (`option` for a matrix still works) |
| `input_readback` | `input.monitor.readback` |
| room `id` + `name` | `area` (+ optional `id`); `name` from the area |

The diagnostics export writes the 1.1 form, so export → import round-trips.

## 4. The integration page: a list of devices, rooms worked out (user, 2026-11-27)

The user, after first choosing one entry per area: "I was originally thinking you have rooms and devices go in rooms. If you turn the room off all devices in the room get turned off as well as any upstream devices in other rooms that were solely being used for the room being turned off. If we can do this in home assistant, can we have a list of devices. The settings for each devices is what room is it in and what other device are connected to its inputs and outputs so that HA would know the connections and be able to apply similar logic to C4."

This replaces the one-entry-per-area layout.

### 4.1 Devices are the only thing configured

- **The page is a flat list of devices, one subentry each.** There are no room or area subentries. Multi-room activities (Theater + Bar) stay a subentry type of their own.
- **Each device's settings:**
  - its **room** (HA area): taken from the HA device's area, editable, required for a label-only device;
  - **what is connected to its inputs** ("Fed by" pickers). The outputs side shows what each output feeds, read-only, since every cable is entered once, at its input;
  - control and monitor per function, and the advanced section (§2).
- **Titles say what, where and wiring:** "LR Receiver · Living Room · fed by Matrix out 4". They update whenever the area or the wiring changes.

### 4.2 Rooms are worked out

- **A room is an HA area that has a display in it.** Living Room, Theater and Bar have one; the Media Closet has none, so it isn't a room.
  - The room's id is the area id, so the entity ids stay `ta_living_room`, `ta_theater`, `ta_bar`.
- **Audio:** the nearest processor (receiver) feeding the display; if there is none, the display itself (the Bar TV). Can be overridden on the display.
- **Sources:** every source the wiring can reach from the display. Overrides on the display device:
  - `default_source`;
  - `hidden_sources` (left out of the room's list);
  - later, the SofaBaton hub and activity mapping.
- **The room's entities** (media player, AV status, activity) and its device are attached to the **display's subentry** (`config_subentry_id`) and get the area. So the room shows up under the TV in the list.
  - Removing or moving the display removes the room, and the validation says so first.

### 4.3 Room off: the Control4 rule

Turning a room off:
1. turns off **every device located in the room**, not only the ones on its current path;
2. plus every device elsewhere (the Media Closet) on the room's path that no other room is using.

The exceptions stay as they are:
- never_power (the Plex PC) and always_on;
- a device with an active external user (a receiver kept on for music or the turntable);
- a device in the room that **another room is using** right now. No device in this house does that, but the rule keeps it safe.

New test: a device in the room but not on its current path is turned off (e.g. a second source in the Living Room).

In this house, the results match 1.0.

### 4.4 Problems, and how they're handled

1. **Two displays in one area** (e.g. a TV and a projector). One area = one room would be ambiguous. A display gets an optional **room** override:
   - with two displays in an area, one of them must name a different room id, or be marked "not a room" (a second picture of the same room);
   - until then, validation refuses the save and names both.
   - This house has one display per area, so nothing to set.
2. **Room entities on a device subentry.** HA allows it: `async_add_entities(..., config_subentry_id=...)` takes any subentry of the entry. The room's device is a Theater Assistant device of its own, not the TV's device; it is linked to the TV device with `via_device`. A device can't belong to two subentries, so the TV's own integration device isn't touched.
3. **Changing the display's area** renames the room. The entity ids would change, which breaks dashboards and automations. So the room id is stored on the display the first time the room appears, and kept after that. A rename only happens by choice ("Rename room").
4. **"Everything in the room off" vs. shared equipment:** a device sitting in one room but serving another (none in this house) is kept on while that other room uses it (§4.3).
5. **A display without area:** it isn't a room until it has one. Validation warns, so a TV that is missing its area doesn't silently drop its room.

### 4.5 The screens

- **Add device:** "HA device or label only?" → device selector (name, area and entities filled in) or a name and area → role, guessed → inputs and outputs, prefilled from `source_list` or select options (tick and rename) → saved.
- **The device's menu:**
  - Basics (name, room);
  - Connections ("Fed by" per input, listing "Device › output" for every device);
  - Power / Input / Volume / Transport (controlled by and monitored by);
  - Room overrides (displays only: default source, hidden sources, audio, room id);
  - Advanced (collapsed).
- **The room view:** the display's menu has "Room" with each source and its path, e.g. "Blu-ray: Blu-ray → Matrix out 4 → LR Receiver → LR TV".
- **Validation** runs on every save, as today: no output feeds two inputs, every `from` exists, one room per display (§4.4).
- **Later:** the sidebar panel (rooms → devices → wiring, live state), read-only first.

## 5. Build order

1. Model and import mapping (§2, §3). Rooms become optional in the YAML: worked out when absent, read as overrides on the display when present. Tests that 1.0 YAML and 1.1 YAML give the same house. Re-import this house unchanged.
2. Engine:
   - monitored source power;
   - input control `none`;
   - the room-off rule (§4.3) with its new test.
3. Storage as one subentry per device, rooms worked out (§4.2), the 1 → 2 migration, and room entities on the display's subentry. Released as **1.1.0** with steps 1–2. Editing is still one object per device, but the page already shows the device list with titles.
4. The device menu:
   - basics and connections;
   - control/monitor;
   - room overrides with the path list.
5. Add device (HA device or label, roles, ports) and the advanced section. Steps 4–5 come out as 1.1.x.
6. Diagnostics export in the 1.1 form; README.
7. The sidebar panel, as its own release.

The LR keeps working throughout: its entity ids and behaviour don't change.

## 6. Decided (user, 2026-11-27)

1. **Areas.** Theater TV → Theater. Both Fire TVs, the matrix and the Blu-ray → Media Closet (`media_rack`). Done in HA on 2026-11-27.
2. **Xbox power** stays manual (`control: none`) until a single IR command can be sent through the SofaBaton hub.
3. **Xbox monitoring.** The Xbox integration (entry "Heatvent") is the right one, but it has no console yet: all its entities belong to the account. `media_player.xboxone` is a Music Assistant player, not the console. The console appears once **Remote features** are enabled on the Xbox (Settings › Devices & connections › Remote features, with Power mode Sleep) and the integration is reloaded. That adds a console media player (on/off) and a remote that can also wake it. Xbox power monitoring, and maybe control, then use those entities. Until then the Xbox is `monitor: none`.
4. **The turntable** stays music-only: an external user of the Theater receiver, not a source.
5. **Where equipment lives.** All AV equipment is either in its own room or in the Media Closet ("Nothing in the server closet is related to audio / video"). The Xbox and Plex PC go in the Media Closet with the matrix, Fire TVs and Blu-ray. The Server Closet gets no Theater Assistant entry.
