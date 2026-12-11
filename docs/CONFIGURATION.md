# loadManager configuration and operation

[Back to README](../README.md)

## Guided Setup

**Screen 1 — essentials only** (everything else stays default):

1. **Name** — instance name.
2. **Power sensor** (`power_sensor`) — total household power sensor in watts
   (`sensor`, `device_class: power`, W/kW/MW); current consumption minus PV
   export where available. Required.
3. **Contracted power** (`contracted_power`) — contracted power in watts.
   Required. Default `3000`.

**Then, still in the initial setup, before saving — at least one load:**

4. **Add load** (repeatable, add as many as needed; at least one required):
   - **name**;
   - **entity** (`switch`, `climate`, or `input_boolean`); type is read from the entity;
   - **priority** (higher number = shed first; ties broken deterministically);
   - **power sensor** (optional, real per-load wattage);
   - **estimated power** (optional fallback in W when no per-load sensor; for
     `climate`, optional per-mode values `heat` / `cool` / `dry` / `fan_only` /
     `auto` / `heat_cool`, with `heat` fallback. Without a positive estimate or
     observation, automatic restoration is blocked);
   - **enabled** (a disabled load is never shed).

**No advanced parameter is requested initially.** Soglie, isteresi, timer,
ritardi, `notification_service`, ecc. stay default and are changed later.

**Settings menu (`options_flow`), after setup:** advanced parameters plus a
managed-load menu to add, edit and remove individual loads, including HVAC
mode estimates. At least one load must remain; duplicate entities are rejected.
Load-list changes are blocked while a load is shed or a command awaits feedback.
Global-setting edits preserve the load list and other existing options.
`reconfigure` changes name, total power sensor and contracted power, including
previous options overrides. **Aggressive mode adds no field** — it is a switch.
**No second instance.**

---

## Default Settings

Initial-only essentials are `name`, `power_sensor`, `contracted_power`.

| Setting | Default | Purpose |
|---|---:|---|
| `contracted_power` | `3000` W | contracted power; thresholds are derived |
| `yellow_factor` | `1.10` | yellow threshold = `contracted_power × yellow_factor` |
| `red_factor` | `1.33` | red threshold = `contracted_power × red_factor` |
| `hysteresis` | `50` W | anti-flicker around thresholds |
| `timer_yellow_seconds` | `100` s | yellow persistence before shedding |
| `timer_red_seconds` | `10` s | red persistence before shedding |
| `delay_between_switchoff` | `5` s | minimum time between two disconnections |
| `delay_restore_minutes` | `1` min | final restore delay once conditions hold |
| `exponential_pause_base` | `5` s | backoff base `base × 2^(n-1)`, cap `900` s |
| `loop_interval_seconds` | `5` s | evaluation interval (timer step) |
| `notification_service` | none | optional `notify` target |
| `startup_limit` | `4` cycles | stabilisation before acting (~20 s) |

Timers are in seconds and advance by `loop_interval_seconds`; minimum effective
timer is **1 cycle**. Constants not exposed: moving-average size `4`; zone
ordering; restoration safety.

**Contracted-power examples** (generic; not tied to any specific installation):

| `contracted_power` | Yellow (normal) | Red (normal) | Yellow (aggressive) | Red (aggressive) |
|---:|---:|---:|---:|---:|
| `2000` W | `2200` | `2660` | `2100` | `2300` |
| `2500` W | `2750` | `3325` | `2625` | `2875` |
| `3000` W | `3300` | `3990` | `3150` | `3450` |

---

## Aggressive Mode

A native **`switch`** (`Modalita Aggressiva`, default **off**, persistent). No
extra configuration. Effective **only while the automation master switch is on**.

**Normal mode** = exactly the behaviour described above.

**Aggressive mode (Variant T+S), derived from your NORMAL values:**

- **Soglie:** default `yellow_factor` `1.10→1.05`, `red_factor` `1.33→1.15`.
  Custom normal factors lower than these caps stay unchanged; aggressive mode
  never raises a threshold.
- **Intervention timing ÷3 with safety floor** (`clamp(normal/3, FLOOR, normal)`):
  `timer_yellow_seconds` ÷3, `timer_red_seconds` ÷3, min **1 cycle**, never `0`,
  never above normal.
- **Unchanged:** `delay_between_switchoff`, `delay_restore_minutes`,
  `exponential_pause_base`, `hysteresis`, `loop_interval_seconds`,
  `contracted_power`, `startup_limit`, `priority`, `enabled`, **restoration**,
  **fail-safe**, master switch.

Aggressive mode means **shed earlier; restore no faster**. It reduces the risk
of contract overload but **does not eliminate false positives on real transient
peaks** and is **not certified protection**.

---

## Safety and Fail-Safe

- If `power_sensor` is `unknown`, `unavailable`, non-numeric, `nan`, `inf`, or
  missing: the sample is **not** added to the average; history and timers are
  cleared; `ready_since` is cleared; startup restarts; zone becomes
  **`unavailable`**; **nothing is shed and nothing is restored**.
- If the sensor goes offline **during a peak**, true power cannot be known; the
  system pauses safely. Physical protection (breaker) remains the last defence.
- A load already powered on manually is removed from the shed list without action.
- Shed-then-restore is **LIFO**; restore requires exponential pause + available
  power ≥ expected load power + final delay. Present power is the maximum of
  instantaneous consumption and moving average. Expected load power is the
  maximum of configured estimate and the latest positive reading while on,
  persisted across restarts. Zero consumption while off is never an estimate.
  Unknown/unavailable or disabled loads are not automatically restored.
- Total and individual power sensors must expose W, kW or MW; readings are
  converted to watts. Missing or unsupported units make a reading invalid.
- Yellow/red zones, invalid total power, master-switch changes and restart
  interrupt restoration readiness; a new continuous safe interval is required.
- A service call is a request, not success. Its target and intent are persisted
  before dispatch. Shed/restored accounting, events and notifications occur
  only once the entity reports the expected switch state or exact HVAC mode.
  This is **entity-state confirmation, not independent physical proof**.
- While a command remains unconfirmed, all further switching is blocked, even
  after restart. Service errors are treated as ambiguous; there is no automatic
  resend. Inspect `pending_command` on the zone sensor or diagnostics. Turn off the
  master, inspect the device and use **Configure → Resolve pending command**.
  Confirming accepts the known entity state without sending commands. A still-off
  load stays queued. Unknown/unavailable state cannot be acknowledged.
  The master stays off until explicitly enabled again.
- Concurrent scheduled cycles cannot dispatch duplicate commands.
- Restoration timing is **not** shortened in aggressive mode.
- **Not certified electrical protection.**

---

## Entities

One device per instance. Native platforms:

**Switch** (`switch`) — `unique_id` shown; `entity_id` is generated from the name
- **Automazione Carichi** (`<entry>_automation`) — master `is_active`, initially off, persistent.
- **Modalita Aggressiva** (`<entry>_aggressive`) — aggressive mode, persistent.

**Sensor** (`sensor`)
- **Stato Carico** (`<entry>_zone`) — `green` / `yellow` / `red` / `unavailable` /
  `startup` / `off`; attributes: `yellow_timer`, `red_timer`, `yellow_threshold`,
  `red_threshold`, `hysteresis`, `system_status`, `yellow_zone`, `mode`, `aggressive`.
- **Potenza Reale** (`<entry>_real_power`, `device_class=power`, W, `measurement`) —
  original signed reading, incl. PV export.
- **Potenza Media Mobile** (`<entry>_average_power`, `device_class=power`, W, `measurement`) —
  normalized moving average used for decisions.
- **Carichi Distaccati** (`<entry>_shed_devices`) — count + list of shed entities/devices.
- **Registro Eventi** (`<entry>_last_event`) — formatted latest events + `events` attribute
  (latest 5 shed/restoration events).

**Event** (`event`)
- **Eventi Carichi** (`<entry>_events`) — native event `shed` / `restored`
  (`device`, `priority`, `power`). No MQTT.

---

## Diagnostics

`diagnostics.py` exposes: configured `power_sensor`, `contracted_power`, timers,
factors, `hysteresis`, `loop_interval`, `delay_*`, `exponential_pause_base`,
current `zone`, `mode`, `is_active`, `aggressive`, `pending_command`,
last observed per-load power, `real_power`,
`average_power`, `devices_switched_off`, managed `devices` (name, entity,
type, priority, power sensor, estimated power, enabled), `restore` backoff
state, `saved_climate_modes`, event history. Secrets (e.g. notification target)
are excluded. (Draft: `repairs` not yet implemented.)

---

## Migration from the AppDaemon Load Manager

The native version replaces AppDaemon + MQTT; it does **not** reuse AppDaemon
state. Nothing about an existing AppDaemon setup is required at runtime.

- Reconfigure `power_sensor`, `contracted_power`, and re-add the same managed
  loads (names, entities, `priority`, optional per-load `power_sensor`,
  `estimated_power`, `enabled`) in the guided setup.
- Re-enter advanced parameters in the settings menu if you had changed the
  native/AppDaemon defaults.
- **Not migrated automatically:** MQTT-discovered entities
  (`appdaemon/gestione_energia/*`), `climate_states.json`, in-memory shed list,
  event history; review dashboards/automations pointing at MQTT entities and
  repoint them to the native entities above. Keep only one system active for a
  given load set during cutover.

---


## Notifications

Select an existing `notify` entity in advanced settings. loadManager calls
`notify.send_message` with the selected entity and one combined title/message,
so a target does not need optional title support. Legacy stored `notify.*`
service identifiers remain supported. Delivery failures are logged and do not
undo confirmed load accounting. No outbound notification is sent during setup.

## Recovery after an unconfirmed command

1. Turn off **Automazione Carichi**.
2. Inspect the real device and `pending_command` on **Stato Carico** or diagnostics.
3. Open **Configure → Resolve pending command** and explicitly acknowledge.
4. If the expected state is present, accounting is confirmed. Otherwise the
   unresolved request is cleared without a success event or retry; an off load
   stays in the shed queue. An unavailable/missing state cannot be acknowledged.
5. Re-enable the master only when ready; startup and restore readiness restart.

No reset/recovery action sends a command to a device. Entity feedback is not
independent physical proof; check the device before acknowledging.
