# Theater Assistant 1.1: the settings layout

Plan for SPEC §10 (the user's layout of 2026-11-27): rooms from HA areas, equipment that is an HA device or a label, control and monitoring set per function, and connections made from the input side. Status: plan, nothing built.

## 1. What doesn't change

- **The engine.** Paths, watch, release, the run log, and the trace from devices. 1.1 changes how the house is described and edited, not how it is run.
- **Entity ids.** `ta_<room>` stays, so the LR kiosk, SofaBaton and universal-player wiring keep working. A room keeps its `id` and gains an `area`; for a new room the id defaults to the area id.
- **The import.** 1.0 YAML still imports. Each old key maps onto the new model (§3), so this house can be re-imported as is, or in the new form.
- **Config entry data.** Subentry types stay `device` and `room` (shown as "Equipment" and "Room"), so no migration is needed for the entry made today.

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

## 4. The settings screens

All are subentry flows on the integration page. Each is a menu after the first save, so one part can be changed without walking every step.

**Room** (`Add room`)
1. Area (area selector). It is refused if another room has it.
2. Display and audio: equipment in that area listed first, then the rest.
3. Sources: a checklist pre-filled with every source the wiring can reach, and the default source.
4. (1.2) SofaBaton hub and activity mapping.

**Equipment** (`Add equipment`)
1. "HA device or label only?"
2. HA device: a device selector. The name, area and entities are filled from the device. Label: a name and an area.
3. Role: source, switch, processor or display. It is guessed from the device's entities: a media_player with `source_list` → processor or display; a select per output → switch.
4. Inputs and outputs:
   - inputs are prefilled from `source_list` or the select options; tick the ones in use and rename them;
   - outputs default to one ("HDMI out"), or one per output select for a matrix.
5. Power, Input, Volume, Transport: "Controlled by" and "Monitored by" for each, prefilled from the device.
6. Advanced (a collapsed section): warmup/settle, read-back, only-if-different / always-select, retries, wake-last, busy states, park/un-route, external users.

**Connections** are an Equipment menu item, kept separate so all equipment can be added first. Each input gets a "Fed by" picker listing every output in the house, as "Equipment › output", label-only equipment included. Saving checks the whole house (no output feeding two inputs, sources reachable), as today.

Validation stays the same and runs on every save. A change that breaks the house isn't saved, and the form says why.

## 4b. The integration page (user, 2026-11-27)

The user's feedback on 1.0.3: "did we rethink the layout of the integration or is it just a list of devices. I also don't understand the devices that don't belong to a sub-entry." Today the page shows 14 subentries in one flat list, plus four devices outside any subentry ("Living Room", "Theater", "Bar", "Theater Assistant"), none of them with an area.

Requirements:
1. **Room devices under their room.** Each room's entities (media player, AV status, activity) are added with `config_subentry_id` = that room's subentry, so the room's device sits under it. The room device gets the room's HA area. Entity ids don't change. The house-wide devices sensor moves under a "House" subentry, or stays at entry level if a House subentry turns out clumsier.
2. **Rooms and equipment as separate sections.** Separate subentry types, shown as "Rooms" and "Equipment".
3. **Equipment titles say what and where:** e.g. "LR Receiver · Living Room · fed by Matrix out 4". The title is updated whenever its connections change.
4. **Rooms show their paths.** The room subentry's reconfigure screen lists each source and its path, e.g. "Blu-ray: Blu-ray → Matrix out 4 → LR Receiver → LR TV".
5. **Optional, the user's favourite view:** a Theater Assistant sidebar panel showing rooms → equipment → wiring, with live on/in-use state. Read-only first; editing stays in the subentry screens.

Fits into the build order as: 1–3 with step 1 (model) and the room/equipment flows; 4 with the room flow; 5 after the screens, as its own release.

## 5. Build order

1. Model and import mapping (§2, §3), with tests that 1.0 YAML and 1.1 YAML give the same house. Re-import this house unchanged.
2. Engine use of monitored source power, and `control: none` for input.
3. Room flow.
4. Equipment flow: the device/label step, roles and ports.
5. Connections step.
6. Control/monitor steps and the advanced section.
7. Diagnostics export in the 1.1 form; README; release.

Steps 1–2 can be released on their own (1.1.0 with the model, UI still per-object), then the screens (1.1.x). The LR keeps working throughout.

## 6. Decided (user, 2026-11-27)

1. **Areas.** Theater TV → Theater. Both Fire TVs, the matrix and the Blu-ray → Media Closet (`media_rack`). Done in HA on 2026-11-27.
2. **Xbox power** stays manual (`control: none`) until a single IR command can be sent through the SofaBaton hub.
3. **Xbox monitoring.** The Xbox integration (entry "Heatvent") is the right one, but it has no console yet: all its entities belong to the account. `media_player.xboxone` is a Music Assistant player, not the console. The console appears once **Remote features** are enabled on the Xbox (Settings › Devices & connections › Remote features, with Power mode Sleep) and the integration is reloaded. That adds a console media player (on/off) and a remote that can also wake it. Xbox power monitoring, and maybe control, then use those entities. Until then the Xbox is `monitor: none`.
4. **The turntable** stays music-only: an external user of the Theater receiver, not a source.
