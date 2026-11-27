# Theater Assistant 1.1: the settings layout

Plan for SPEC §10 (the user's layout of 2026-11-27): rooms from HA areas, equipment that is an HA device or a label, control and monitoring set per function, and connections made from the input side. Status: plan, nothing built.

## 1. What stays the same, and what moves

- **The engine.** Paths, watch, release, the run log, and the trace from devices. 1.1 changes how the house is described and edited, not how it is run.
- **Entity ids.** `ta_<room>` stays, so the LR kiosk, SofaBaton and universal-player wiring keep working. A room keeps its `id` and gains an `area`; for a new room the id defaults to the area id.
- **The import.** 1.0 YAML still imports. Each old key maps onto the new model (§3), so this house can be re-imported as is, or in the new form.
- **Config entry data** changes shape: one subentry per **area** (decided by the user, see §4). The entry made today is migrated on load (config entry version 1 → 2): its device and room subentries are regrouped into area subentries, with nothing to re-enter.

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

## 4. The integration page: one entry per area (user, 2026-11-27)

The user's feedback on 1.0.3: "did we rethink the layout of the integration or is it just a list of devices. I also don't understand the devices that don't belong to a sub-entry", and then "shouldn't devices be organized by room? it seems messy to comingle rooms and devices". Today the page shows 14 subentries in one flat list (11 devices and 3 rooms), plus four devices outside any subentry ("Living Room", "Theater", "Bar", "Theater Assistant"), none with an area.

HA has only one level of subentries, so equipment can't be nested under a room subentry. **Decided: one subentry per HA area**, holding everything in it. This house becomes four entries:

| Entry | Room part | Equipment in it |
|---|---|---|
| **Living Room** | display LR TV, audio LR receiver, sources | LR TV, LR receiver |
| **Theater** | display Theater TV, audio Theater receiver, sources | Theater TV, Theater receiver |
| **Bar** | display Bar TV (also the audio), sources | Bar TV |
| **Media Closet** | none (equipment only) | matrix, both Fire TVs, Blu-ray, Xbox, Plex PC |

Stored as subentry data:

```yaml
area: living_room
room:                      # absent for an equipment-only area like the Media Closet
  id: living_room          # fixes the ta_ entity ids; defaults to the area id
  display: lr_tv
  audio: lr_receiver
  sources: [lr_fire_tv, theater_fire_tv, blu_ray]
  default_source: lr_fire_tv
equipment: [ ...the §2 equipment items whose area this is... ]
```

The YAML import keeps the flat `rooms:` / `equipment:` lists of §2 and sorts the equipment into area subentries by each item's `area`. A 1.0 item without an area gets one from its HA device. One with neither (e.g. the Xbox and Plex PC in today's YAML, which have no `main` entity) goes into an "Unassigned" area entry, and the import names them in its warnings.

### 4.1 What the page shows

1. **Rooms hold their own devices.** Each room's entities (media player, AV status, activity) are added with `config_subentry_id` = its area's subentry, so the "Living Room" device sits inside the Living Room entry and gets the area. Entity ids don't change. The house-wide devices sensor stays at entry level, the one device outside an area.
2. **Entry titles** are the area name, plus a short note: "Theater · room · 2 devices", "Media Closet · 6 devices".
3. **Equipment names say what and where it's wired**, e.g. "LR Receiver · fed by Matrix out 4", in the area's menu and in the room's path list. They update whenever the wiring changes.
4. **A room shows its paths.** The area's room screen lists each source and its path, e.g. "Blu-ray: Blu-ray → Matrix out 4 → LR Receiver → LR TV".
5. **Optional, the user's favourite view:** a Theater Assistant sidebar panel showing areas → equipment → wiring, with live on/in-use state. Read-only first; editing stays in the area entries.

### 4.2 The screens

**Add area:** pick the HA area (area selector), refused if it already has an entry. Then a menu.

**The area menu** (opening an existing area entry):
- **Room settings** (offered for any area, optional): display and audio (this area's equipment first, then the rest), the source checklist pre-filled with every source the wiring can reach, and the default source. Later (1.2): the SofaBaton hub and activity mapping. "Remove room settings" turns it back into an equipment-only area.
- **Add equipment:**
  1. "HA device or label only?"
  2. HA device: a device selector; the name and entities are filled from the device, and the area defaults to this one. Label: just a name.
  3. Role: source, switch, processor or display, guessed from the device's entities.
  4. Inputs and outputs: inputs prefilled from `source_list` or the select options (tick and rename); outputs default to one, or one per output select for a matrix.
  5. Power, input, volume and transport: "Controlled by" and "Monitored by", prefilled from the device.
  6. Advanced (a collapsed section): warmup/settle, read-back, only-if-different / always-select, retries, wake-last, busy states, park/un-route, external users.
- **Edit `<equipment>`**, one item per piece of equipment: the same steps as a menu.
- **Connections:** for each input of this area's equipment, a "Fed by" picker listing every output in the house as "Area › Equipment › output", label-only equipment included.
- **Move `<equipment>` to another area.**

Validation is unchanged and runs on every save: no output feeds two inputs, every room's sources are reachable, every `from` exists. A change that breaks the house isn't saved, and the form says why.

## 5. Build order

1. Model and import mapping (§2, §3), with tests that 1.0 YAML and 1.1 YAML give the same house. Re-import this house unchanged.
2. Engine use of monitored source power, and `control: none` for input.
3. Area subentries: storage, the 1 → 2 migration, room devices inside their area (§4.1 items 1–2). Released as 1.1.0 together with steps 1–2. The edit screens are still one object per area, but the page is already organized by area.
4. The area menu: room settings with path lists (§4.1 item 4), and add/edit equipment with the device/label step, roles and ports.
5. Connections, and moving equipment between areas.
6. Control/monitor steps and the advanced section. Steps 4–6 come out as 1.1.x.
7. Diagnostics export in the 1.1 form; README.
8. The sidebar panel (§4.1 item 5), as its own release.

The LR keeps working throughout: entity ids and behaviour don't change.

## 6. Decided (user, 2026-11-27)

1. **Areas.** Theater TV → Theater. Both Fire TVs, the matrix and the Blu-ray → Media Closet (`media_rack`). Done in HA on 2026-11-27.
2. **Xbox power** stays manual (`control: none`) until a single IR command can be sent through the SofaBaton hub.
3. **Xbox monitoring.** The Xbox integration (entry "Heatvent") is the right one, but it has no console yet: all its entities belong to the account. `media_player.xboxone` is a Music Assistant player, not the console. The console appears once **Remote features** are enabled on the Xbox (Settings › Devices & connections › Remote features, with Power mode Sleep) and the integration is reloaded. That adds a console media player (on/off) and a remote that can also wake it. Xbox power monitoring, and maybe control, then use those entities. Until then the Xbox is `monitor: none`.
4. **The turntable** stays music-only: an external user of the Theater receiver, not a source.
5. **Where equipment lives.** All AV equipment is either in its own room or in the Media Closet ("Nothing in the server closet is related to audio / video"). The Xbox and Plex PC go in the Media Closet with the matrix, Fire TVs and Blu-ray. The Server Closet gets no Theater Assistant entry.
