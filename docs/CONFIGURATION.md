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

4. **Add load** (repeatable, up to 100 loads; at least one required):
   - **name**;
   - **entity** (`switch`, `climate`, or `input_boolean`); type is read from the entity;
   - **disconnection order** (1 = first; positions are normalized to 1..N);
   - **power sensor** (optional, real per-load wattage);
   - **estimated power** (a positive estimate in W is required without a sensor. For
     `climate`, optional per-mode values `heat` / `cool` / `dry` / `fan_only` /
     `auto` / `heat_cool`, with `heat` fallback. Without a positive estimate or
     observation, automatic restoration is blocked);
   - **managed** (an excluded load is never shed; this does not command the appliance).

**No advanced parameter is requested initially.** Soglie, isteresi, timer,
ritardi, `notification_service`, ecc. stay default and are changed later.

**Settings menu (`options_flow`), after setup:** advanced parameters plus a
managed-load overview with expanded name/order/Managed blocks. Changing a
position moves the load and renumbers the others. Beneath the blocks, choose
Save all changes, Add a load, or Advanced settings for the selected load.
Advanced settings include entity, sensor and HVAC mode estimates, plus removal.
Changes stay in the flow draft until explicitly saved; cancelling discards them. At least one load must remain; duplicate entities are rejected.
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
| `hysteresis` | `50` W | maximum 10% of contracted power, default reduced for small contracts |
| `timer_yellow_seconds` | `100` s | 1–600 s, yellow persistence before shedding |
| `timer_red_seconds` | `10` s | 1–60 s, red persistence before shedding |
| `delay_between_switchoff` | `5` s | 1–60 s, minimum time between two disconnections |
| `delay_restore_seconds` | `60` s | 0–3600 s, final restore delay once conditions hold |
| `exponential_pause_base` | `5` s | 0–300 s, fixed initial pause, legacy key retained |
| `loop_interval_seconds` | `5` s | 1–30 s, evaluation interval |
| `max_power_age` | `60` s | maximum age of total power reports, 15–3600 s |
| `suspension_minutes` | `60` min | always active, 1–1440 minutes |
| `notification_service` | none | optional `notify` target |
| `startup_limit` | `4` cycles | stabilisation before acting (~20 s) |

Use whole numbers for all durations. A zero final restoration delay skips
only that delay. Power checks, the fixed pause, per-load suspension, queue
order and pending command checks still apply.

Threshold and final restoration timers use elapsed time from the first qualifying
sample. Switching can occur on the first evaluation at or after the deadline.
Gaps longer than two evaluation intervals reset timing and stabilization.
The moving average weights each valid normalized reading by its duration
within the last 20 seconds, including reports between controller evaluations.
The last value holds until the next report or the current evaluation.
For example, 15 seconds at 1000 W and 5 seconds at 4000 W give 1750 W.
During warm-up only elapsed history is used. The first reading supplies the
initial value. The window stays in RAM and resets on invalid or stale power.
The maximum report age uses Home
Assistant's `last_reported`, including reports that repeat the same value.
Choose an age longer than the sensor's usual reporting interval. Old hysteresis
settings outside the allowed range reset to the smaller of 50 W and 10%
of contracted power on upgrade, with a notification. When reducing contracted
power, correct incompatible hysteresis directly on the reconfiguration form.
New settings require a red delay no longer than the yellow delay. Legacy
timings outside the ranges remain unchanged and trigger a warning. A polling
interval longer than the red timer or maximum age also raises a warning.

The zone sensor reports `report_age_s`, `report_interval_s`, `max_power_age`,
`power_status`, `power_reliable`, `slow_reports` and `settings_warnings`.
The last 20 distinct report timestamps stay in memory. After at least ten
intervals, `report_interval_s` is the median interval. The deadline is the
shorter of the effective red timer and maximum report age. A median above
the deadline sets `slow_reports` for diagnostics only. A steady slow cadence
alone leaves `power_reliable` true and raises no notification or card warning.
`late_reports_pct` is the percentage of intervals exceeding both twice the
median and twice the configured control interval. With a 5-second loop the
minimum deadline is 10 seconds, even for meters reporting in bursts.
At 20% or more, `irregular_reports` triggers a warning during active management
with valid power. Cadence never changes switching timers. Repeated identical reports count as
fresh, so cadence cannot prove meter accuracy.
Invalid power always pauses control immediately. Persistent missing-power
warnings wait 120 seconds during initial acquisition and 30 seconds after
a working sensor disappears. Stale values trigger immediate warnings during
operation. Turning management off silences power warnings.

Entering either zone requires a strict greater-than comparison. Hysteresis
applies on the way down. Yellow tracks the moving average even during red
periods. In yellow, instantaneous consumption at or below the yellow threshold
prevents dispatch and the candidate countdown reads zero. If the average
remains yellow, elapsed time is retained and a rise can allow immediate
dispatch. A pending disconnection has the stricter reset rule described below. Each timer clears
when its own reading falls to the hysteresis boundary. Dispatch resets both.
The countdown uses the earlier active deadline and respects the interval
between commands. Without a candidate it reads zero. If the threshold expires
with no load to shed, a persistent warning asks for manual consumption reduction.

Frequent shedding protection is always active. Upgrades remove the old toggle
and preserve the configured duration. The controller counts confirmed
automatic restorations separately for each load. If it sheds the same load
again after two restorations in the preceding 30 minutes, it records the
suspension, resets that counter and skips the load during LIFO restoration.
Manual activation leaves the suspension deadline and recent automatic
restorations intact. A further disconnection during suspension keeps the
original deadline. The deadline survives restarts. Expiry
makes the load eligible for the usual checks and never forces a restart.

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
- **Unchanged:** `delay_between_switchoff`, `delay_restore_seconds`,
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
- Each cycle checks the whole queue for external activation in any zone.
  Active loads leave the queue with an `external` event and can be shed again.
- Shed-then-restore is **LIFO**; restore requires a fixed pause + available
  power ≥ expected load power + final delay. Available power is contracted
  power minus a fixed 50 W reserve and present consumption. The reserve applies
  in both modes. Losing it resets the final delay. Present power is the maximum of
  instantaneous consumption and moving average. Expected load power is the
  maximum of the configured estimate, latest positive reading and the peak
  confirmed over 30 running minutes. The peak uses the lower of adjacent
  distinct reports to reject isolated spikes. The window pauses while off
  and lives in RAM. The expected power at dispatch survives restart while
  queued. Individual readings older than 300 seconds are ignored and
  marked `measurement_stale`. The last positive observation expires 24 hours
  after its report, including time spent offline. Reports without a saved
  timestamp from earlier versions are ignored. Configured estimates remain
  valid. Neither age limit is configurable.
  Unavailable, disabled, suspended or unestimated loads retain their position
  and can be skipped temporarily. A blocked load triggers a warning after
  five minutes, except for scheduled suspension. An eligible load with
  insufficient power keeps precedence. A candidate change resets readiness.
- Total and individual power sensors must expose W, kW or MW; readings are
  converted to watts. Missing or unsupported units make a reading invalid.
- Yellow/red zones, invalid total power, master-switch changes and restart
  interrupt restoration readiness; a new continuous safe interval is required.
- A service call is a request, not success. Its target and intent are persisted
  before dispatch. Shed/restored accounting, events and notifications occur
  only once the entity reports the expected switch state or exact HVAC mode.
  This is **entity-state confirmation, not independent physical proof**.
- After each disconnection request, the next one requires a total meter report
  timestamped strictly after dispatch, even with immediate device feedback.
  The first disconnection still uses the configured timer. When the countdown
  expires before a fresh report arrives, `waiting_for_report` explains the wait.
- An unconfirmed command blocks all restorations. During continuous overload
  the next eligible load can be shed after the inter-load delay only if
  current power still exceeds the effective yellow threshold. A reading at or
  below it during a pending disconnection breaks continuity, including on the
  confirmation tick. Both instantaneous and smoothed readings must exceed it
  again to start a fresh yellow timer. Red timing stays independent. Each pending
  load is excluded until confirmation or supervised recovery, even after restart.
  After 30 seconds a persistent warning appears and the optional notification
  target receives an alert. The zone sensor exposes `pending_commands` and
  the oldest request as `pending_command`. Resolve one request at a time.
  Turn off the master, inspect the device and use **Configure → Resolve pending command**.
  Confirming accepts the known entity state without sending commands. A still-off
  load stays queued. Unknown/unavailable state cannot be acknowledged.
  The master stays off until explicitly enabled again.
- Measurements stay in memory between evaluations. Changes to observed load
  power alone are saved at most every five minutes and flushed at shutdown.
  Queue, command, event and mode changes trigger immediate atomic saves.
  A failed intent write prevents dispatch. Storage recovery allows automatic
  control to resume unless an uncertain command still needs confirmation.
  Check `storage_error`, `storage_locked` and `power_error` on the zone sensor.
  Unreadable state or ambiguous management flags, queue or commands stop
  control and prevent automatic overwrites. Inspect the notification and use
  a known-good Home Assistant backup or the guided recovery described below. Unusable event records
  are skipped individually. Damaged HVAC mode or suspension data blocks
  restoration for affected loads.
- Recorder omits the live `loads` array, instantaneous margin, zone timers,
  report age, median interval, late percentage, pending command details, cumulative event list and
  duplicate restoration seconds. These attributes remain available to cards
  and automations. Both countdown states and individual events retain normal
  history under the user's Recorder settings. Existing records are unchanged.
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
- **Stato Carico** (`<entry>_zone`) — `green` / `yellow` / `red` / `power_unavailable` /
  `startup` / `off`; attributes: `yellow_timer`, `red_timer`, `yellow_threshold`,
  `red_threshold`, `hysteresis`, `system_status`, `yellow_zone`, `mode`, `aggressive`.
- **Potenza Reale** (`<entry>_real_power`, `device_class=power`, W, `measurement`) —
  original signed reading, incl. PV export.
- **Potenza Media Mobile** (`<entry>_average_power`, `device_class=power`, W, `measurement`) —
  normalized moving average used for decisions.
- [**Carichi gestiti**](#dashboard-data) (`<entry>_managed_loads`) — enabled count and ordered load list.
- [**Margine disponibile**](#dashboard-data) (`<entry>_available_margin`) — distance to yellow in W.
- **Carichi Distaccati** (`<entry>_shed_devices`) — count + list of shed entities/devices.
- **Ultimo evento carichi** (`<entry>_last_event`) — translated enum `none`,
  `shed`, `restored`, `external`; attributes `device`, `disconnection_order`, `timestamp`,
  `reason`, and structured `events` (latest 20 records). This replaces the
  former multiline sensor text. Raw event identifiers remain stable.
- **Attesa soglia di distacco** (`<entry>_disconnection_countdown`) — remaining
  seconds until both the overload threshold and the inter-load delay allow
  another disconnection. A sustained overload retains the elapsed threshold
  time while the inter-load delay runs out. With an unconfirmed disconnection
  during continuous overload, the instantaneous check still applies.
- **Attesa ripristino** (`<entry>_restoration_countdown`) — seconds remaining in
  the current fixed pause or suspension or final continuous restore delay; **0 s** when no
  timed phase is active. It does not predict when sufficient power will return.
- **Stato ripristino** (`<entry>_restoration_status`) — translated explanation:
  idle, waiting for power, fixed pause or suspension, final countdown, unavailable load or
  readings, stabilization, or pending command. Attributes identify the next
  LIFO load and remaining seconds.
- **Dettaglio ultimo intervento** (`<entry>_intervention_detail`) — directly visible
  text with action, load, disconnection order, reason and local date/time. Italian
  when Home Assistant uses Italian, English otherwise. The existing latest-event
  enum and structured history remain available for automations.

Sensors report seconds on controller ticks (normally every five seconds).
The card formats hours, minutes and seconds and updates the displayed time
every second using the latest report. It sends no additional queries or commands.
**Checking…** at zero means the next controller decision is still pending.
A zero restore countdown must be read with **Stato ripristino**: it can mean
no queued load or an indefinite wait for available power, not permission to switch.

**Event** (`event`)
- **Eventi Carichi** (`<entry>_events`) — native event `shed` / `restored` / `external`
  (`device`, `priority`, `power`, `reason`). No MQTT. Names, status and event
labels are Italian for Italian UI users, otherwise English fallback. Entity
unique IDs are unchanged; newly created entity IDs follow translated names.

---

### Dashboard data

**Managed loads** (`<entry>_managed_loads`) counts enabled loads. Attributes
`total`, `on`, `shed` and `unavailable` count configured loads, enabled loads
reporting on, queued loads and missing feedback respectively. These categories
can overlap. Each item in `loads` has an optional `icon` override. A null or
missing value lets the card use the Home Assistant entity icon, then a domain
fallback. Clearing the icon in the load editor restores this behavior.

Example of one item in `loads`:

```yaml
loads:
  - entity_id: switch.water_heater
    name: Water heater
    icon: mdi:water-boiler
    priority: 1
    enabled: true
    entity_type: switch
    state: "off"
    shed_by_loadmanager: true
    suspended_seconds: 0
    measured_w: 0
    estimated_w: 1200
    power_w: 1200
    power_sensor: sensor.water_heater_power
```

The list includes disabled and unavailable devices. Feedback is `on`, `off`
or `unavailable`. Climate modes other than off count as on when available.
`measured_w` is a current reading, including zero, while `estimated_w` is
configured for the relevant mode. `power_w` includes the estimate, `last_positive_w` and
`recent_peak_w` as described above. The `restore_block` attribute identifies
loads skipped during restoration. Missing power values are null. A manual
restart of an appliance can appear as on while it is still queued until the
controller processes it. The list is ordered by priority even though restoration
starts with the last load shed.

**Available margin** (`<entry>_available_margin`) is the effective yellow
threshold minus smoothed power, in W. It can be negative. The attributes
`instantaneous_margin`, `yellow_threshold`, `red_threshold` and
`contracted_power` use watts. Instantaneous margin uses normalized power
(export counts as zero). Both margins follow aggressive mode. Missing total
power produces an unknown reading rather than zero.

The disconnection countdown identifies a candidate with `entity_id` and
`device`. The restoration status reports `expected_w`, `available_w` and
`missing_w` for the next eligible load. For example, with 3000 W contracted,
2100 W instantaneous and 2000 W smoothed, 850 W remain for restoration after the 50 W reserve.
A 1200 W load needs another 350 W. The card shows the deficit when power is
the blocking condition. The initial pause and the final delay are distinct phases.

The log stores up to 20 confirmed interventions, newest first. The card shows
the latest intervention when collapsed, five when expanded and up to 20 on
request. Expand a record for order and power. Upgrading retains stored records
and cannot recover older entries already discarded by the previous version.

## Diagnostics

The diagnostic download includes numeric settings, current power, zone,
meter cadence, anonymous per-load status and aggregate command and queue
counts. Names, entity IDs, notification targets, event history and timestamps
are omitted. Review the remaining values before attaching diagnostics to a
public issue. Live entity attributes retain their full detail.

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

## Recovering damaged data

A confirmed external restart ends a load's previous shedding cycle. It clears
blocks caused by invalid stored HVAC mode or frozen power. Existing suspension
deadlines and recent automatic restoration counts survive. Damaged suspension
records and ambiguous blocks from previous versions require confirmation.

1. Check the actual devices and any outstanding commands. If possible, back
   up Home Assistant before discarding data.
2. Open **Configure → Recover data**. This option appears only when recovery
   is needed. Resolve an outstanding command for that load first.
3. For an isolated block, select the affected load. Recovery ends that
   queued cycle and clears its damaged state. Other loads, valid suspension
   deadlines and event history remain intact.
4. For unreadable or ambiguous global state, only full recovery is available.
   This discards operational history, pending requests, queue, saved modes,
   observations and suspensions. It preserves configured settings and loads.
5. Confirm the scope explicitly. Recovery sends no device commands. Verify
   the device states before manually enabling management again.

Malformed settings pause the controller. **Configure** shows the fields
that require correction. Saved settings are preserved until you submit the
form. Damaged rows in a load list are corrected individually using the load editor. If the entire list structure is unreadable, the raw list editor remains available. Usable legacy durations outside today's selector ranges still produce
warnings, including a zero inter-load delay. The five-minute blocked-load
notification timer restarts after reload and is kept in memory only.

## Recovery after an unconfirmed command

1. Turn off **Automazione Carichi**.
2. Inspect the real device and `pending_command` on **Stato Carico** or diagnostics.
3. Open **Configure → Resolve pending command** and explicitly acknowledge.
4. If the expected state is present, accounting is confirmed. Otherwise the
   unresolved request is cleared without a success event or retry; an off load
   stays in the shed queue. An unavailable/missing state cannot be acknowledged.
5. Repeat for each remaining command. Re-enable the master only when ready; startup and restore readiness restart.

No reset/recovery action sends a command to a device. Entity feedback is not
independent physical proof; check the device before acknowledging.


## Upgrade to the new disconnection order

Version 0.1.0b3 uses config-entry version 2. Old numeric priorities are sorted
ascending and renumbered 1..N, including excluded loads. This intentionally
changes the beta's old highest-number-first behavior: inspect the order with
the master off before resuming management. Global settings, persistent queue,
saved climate modes and entity unique IDs remain intact. Historical events keep
their original numeric values; do not reinterpret them as the new order.

New event reasons are `red_threshold`, `yellow_threshold`, `power_available`;
older records without a reason show `unspecified`. Translation is applied by
the frontend to the latest-event state and its individual attributes, not to
arbitrary text inside the raw history list. The runtime diagnostic zone remains
`unavailable` for missing power; its display sensor now exposes the translatable
`power_unavailable` value instead of Home Assistant's reserved unavailable state.


## Upgrading and rolling back

Back up Home Assistant before installation. Starting with 0.2.0b4, loadManager migrates config entries
to version 3. It converts `delay_restore_minutes` in both settings and overrides
to `delay_restore_seconds` once. For example, 1.5 minutes becomes 90 seconds.
Fractional seconds round up. The separate suspension duration stays in minutes.

Earlier versions cannot read version 3 entries. Before a rollback, disable
automatic management and check the loads and outstanding commands. Restore
the previous integration, configuration and storage from the same backup.
Verify physical states and the queue before re-enabling automatic management.
