# Load Manager

## Next steps — local project

- Review this native integration after the local workspace reorganization,
  separately from the public AppDaemon Load Manager. This authorizes analysis,
  not installation or switching real loads.
- Decide the final name and destination before renaming or moving the draft.
- Repeat Home Assistant runtime checks in an isolated test environment before
  installation; the current local checkpoint does not verify physical devices.

This folder has its own local Git repository on `main`, without a remote. The
workspace Git excludes `tmp`; this project's Git independently tracks its source
and documentation. Caches, credentials and runtime data remain excluded.

The workspace entry point is [AGENTS.md](../../../AGENTS.md); the project
continues to use its provisional name and domain until an explicit decision.

**Native Home Assistant integration for automatic electrical load shedding and restoration.**

> **Draft / temporary project. Final name not decided.** The integration domain
> `load_manager_draft` is a placeholder and will change. This README documents the
> current code, not a published release. No AppDaemon. No MQTT. No external
> requirements.
>
> **Naming candidates (on hold, to be decided later; nothing renamed yet):**
> 1. **PeakPilot** — explicit peak-shaving + "Pilot"; `peak-pilot` / `peak_pilot`.
> 2. **PowerPilot** — short, concrete power + "Pilot"; `power-pilot` / `power_pilot`.
> 3. **LoadPilot** — simple; `load-pilot` / `load_pilot`.
> See project history for rationale; placeholder `load_manager_draft` stays until then.

Load Manager watches total household power and, when consumption stays above
safe thresholds, disconnects configured loads by priority, restoring them when
sufficient power is available again. It is a native custom integration
(`custom_components/<domain>`), modeled on the native `energy-report` pattern.

---

## Project Status

| Field | Current state |
|---|---|
| **Maturity** | 🟡 Draft / active development |
| **Production use** | ❌ Not recommended yet |
| **Recommended for production** | ❌ No (test on a separate instance first) |
| **Setup difficulty** | 🟢 Beginner (minimal setup) + 🔴 advanced options |
| **Documentation** | 🟡 This file |
| **Current version** | `0.0.0-draft` |
| **Minimum Home Assistant** | tested on Home Assistant 2026.2.3 (see Development) |
| **Local tests** | 32 pure-core tests pass at this checkpoint; 4 runtime tests recorded previously, not rerun here |
| **AppDaemon** | ❌ not required |
| **MQTT** | ❌ not required |
| **External requirements** | `requirements: []` |
| **Instances** | **single instance** per Home Assistant |

> [!IMPORTANT]
> Load Manager can automatically turn real loads off and on. **It is not a
> replacement for certified electrical protection, circuit breakers or
> load-control hardware.** Never use it to control safety-critical equipment.
> Test every device carefully on a separate instance with non-critical loads
> before any real use, and keep a manual override available.

---

## Why It Exists

A contracted power limit can be exceeded by ordinary household use. Reacting to
every short spike is noisy; ignoring sustained overload risks breaker trips.
Load Manager combines instantaneous power, a moving average, configurable
persistence timers and device priorities to shed non-essential loads early and
restore them safely once power is available, without requiring a second
automation runtime or an MQTT broker.

Photovoltaic export is handled correctly: negative readings remain visible for
monitoring but are normalized to zero for load-control decisions.

---

## Home Assistant Integration and Device

- Native `custom_components` integration; `config_flow`; **no AppDaemon, no
  MQTT, no YAML, no `apps.yaml`**.
- One Home Assistant **device** per instance; native **entities** with
  `unique_id`, device registry, translations, icons and diagnostics.
- **Single instance:** a second instance is aborted.
- `iot_class: calculated`; `integration_type: device`.
- Consumes existing Home Assistant entities (`sensor`, `switch`, `climate`,
  `input_boolean`). Does not talk to hardware, MQTT brokers, cloud APIs or
  electricity providers directly.
- Persistent state in Home Assistant **`.storage`** (`Store`), not custom files.

---

## Features

- ⚡ **Three-zone control:** green / yellow / red with hysteresis.
- 📊 **Moving-average filter** (4 valid samples) on normalized power.
- 🔴 **Faster reaction** to critical instantaneous peaks (red zone uses instantaneous power).
- 🟡 **Persistence timer** before shedding on yellow; shorter timer on red.
- 🔌 **Priority-based disconnection** (higher priority shed first).
- 🔁 **LIFO restoration** with exponential backoff + final delay + power check.
- 🌡️ Supports `switch`, `climate`, `input_boolean`.
- 🔥 **Climate mode preserved** across shed/restore (`off` → previous HVAC mode; per-mode estimated power).
- 🔥 **Aggressive mode switch** (see below).
- 💾 **Persistent** state across restarts (`Store`): active flag, aggressive flag, shed list, climate modes, backoff, event history.
- 📱 Optional **notification** on shed / restore.
- 📣 **Native event** entity + `hass` events instead of MQTT event history.
- 🛡️ **Fail-safe:** invalid power reading → pause without switching.
- 🩺 **Diagnostics.**
- 🧩 **Minimal setup** + **advanced settings menu** afterwards.

---

## Installation

### Native custom integration (manual)

1. Copy `custom_components/<domain>` into your Home Assistant `custom_components`
   directory (or install via HACS when published).
2. Restart Home Assistant.
3. **Settings → Devices & Services → Add Integration** → search the integration.
4. Complete the guided setup below.

No AppDaemon, no MQTT broker, no extra Python packages, no YAML required.

> Keep a backup and test on a non-production instance first.

---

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
     `climate`, optional per-mode values `heat` / `cool` / `dry` / … with `heat`
     fallback; `0` = does not count);
   - **enabled** (a disabled load is never shed).

**No advanced parameter is requested initially.** Soglie, isteresi, timer,
ritardi, `notification_service`, ecc. stay default and are changed later.

**Settings menu (`options_flow`) + `reconfigure`, after setup:** all advanced
parameters (see Default Settings). **Aggressive mode adds no field** — it is a
switch. **No second instance.**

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

- **Soglie:** `yellow_factor` `1.10→1.05`, `red_factor` `1.33→1.15`.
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
  power ≥ load power + final delay.
- Restoration timing is **not** shortened in aggressive mode.
- **Not certified electrical protection.**

---

## Entities

One device per instance. Native platforms:

**Switch** (`switch`) — `unique_id` shown; `entity_id` is generated from the name
- **Automazione Carichi** (`<entry>_automation`) — master `is_active`, persistent.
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
current `zone`, `mode`, `is_active`, `aggressive`, `real_power`,
`average_power`, `devices_switched_off`, managed `devices` (name, entity,
type, priority, power sensor, estimated power, enabled), `restore` backoff
state, `saved_climate_modes`, event history. Secrets (e.g. notification target)
are excluded. (Draft: `repairs` not yet implemented.)

---

## Migration (from the AppDaemon Load Manager)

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

## Development

Pure-core unit tests (no Home Assistant needed):

```shell
python3 -m unittest discover -s tests -v
```

Runtime tests (`pytest-homeassistant-custom-component`, temp target):

```shell
python3 -m pytest tests -o asyncio_mode=auto
```

Syntax / JSON:

```shell
python3 -m compileall custom_components tests
python3 -m json.tool custom_components/<domain>/manifest.json
```

`hassfest`, `ruff`, HACS validation and a `docs/ARCHITECTURE.md` are **not yet**
included (draft).

**Verification status:** logic is a faithful port of the source load-manager
v2.2 plus a fail-safe `unavailable` patch; pure logic is **differentially
tested** against the original; runtime smoke-tested on Home Assistant 2026.2.3.
Not production-validated.

---

## Known Limitations

- **Draft:** final name/domain, `hassfest`, `ruff`, translations (`it`),
  `repairs`, brand assets, HACS packaging are pending.
- Device-list entry uses initial-flow steps (not a single dynamic screen, not
  `config_subentries`, yet); no per-device options editor yet.
- Aggressive-parameter validation (`aggressive < normal`, `>0`, floors) is
  enforced in code; not all paths are surfaced as form errors.
- `notify` uses `notify` entity services; no `it`/multi-language notifications.
- Red zone uses instantaneous normalized power; transient real spikes can shed.
- Not certified protection; test on a separate instance with non-critical loads.
- Single instance per Home Assistant.

---

## License

Released under the MIT License (see `LICENSE`). **Draft:** final project name
not decided; `LICENSE` file to be added before publishing. (Independent
re-implementation; not affiliated with any hardware or appliance vendor.)
