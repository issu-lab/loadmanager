<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/issu-lab/loadmanager/main/assets/loadmanager-banner-dark.png">
  <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/issu-lab/loadmanager/main/assets/loadmanager-banner-light.png">
  <img src="https://raw.githubusercontent.com/issu-lab/loadmanager/main/assets/loadmanager-banner-light.png" alt="loadManager — Native Home Assistant load control" width="100%">
</picture>

<div align="center">

[![Status](https://img.shields.io/badge/status-stable-F800FF?style=flat-square)](#project-status)
[![Release](https://img.shields.io/github/v/release/issu-lab/loadmanager?style=flat-square&label=release)](https://github.com/issu-lab/loadmanager/releases)
[![Home Assistant](https://img.shields.io/badge/Home%20Assistant-2026.2.3%2B-41BDF5?style=flat-square&logo=homeassistant&logoColor=white)](https://www.home-assistant.io/)
[![Marketplace](https://img.shields.io/badge/Home%20Assistant-Marketplace-41BDF5?style=flat-square&logo=homeassistant&logoColor=white)](#installation-with-marketplace)
[![License](https://img.shields.io/badge/license-MIT-F800FF?style=flat-square)](LICENSE)

**Native Home Assistant integration for automatic electrical load shedding and restoration.**

</div>

loadManager monitors household power, disconnects configured non-essential loads
by priority during sustained overload and restores them when sufficient power
is available. It runs inside Home Assistant, without AppDaemon, MQTT or external
runtime packages. Configuration and diagnostics use native Home Assistant flows
and entities.

## Project Status

| Field | Current state |
|---|---|
| Maturity | 🟢 Stable — initial release |
| Used in my homelab | Supervised switch/climate and two-load yellow/red trials passed at Lodi |
| Recommended for production | Supervised adoption; see limitations below |
| Setup difficulty | 🟡 Intermediate; requires conservative device estimates and supervised testing |
| Documentation | README and configuration reference |
| Current version | `0.1.0` / GitHub tag `v0.1.0` |
| Home Assistant | Minimum packaged version `2026.2.3`; automated runtime tests on that version |
| Instances | One per Home Assistant |

> [!WARNING]
> This is the initial stable release, validated with supervised loads at Lodi.
> Validate your own installation and device feedback before relying on automation. It can switch real loads and is not certified electrical
> protection. The master starts **off** on a new installation. Never manage the
> same loads with both loadManager and the AppDaemon Load Manager.

## Why It Exists

Short consumption spikes and sustained overload need different responses.
loadManager combines instantaneous power, a four-sample moving average, persistence
timers and hysteresis to manage configured non-essential loads. It is the native
successor project to the separate [AppDaemon Load Manager](https://github.com/issu-lab/load-manager),
with independent configuration and stored state.

## Features

- Yellow/red thresholds derived from contracted power, with configurable timing.
- Priority-based shedding and LIFO restoration with available-power checks.
- `switch`, `climate` and `input_boolean` loads; HVAC mode restoration and per-mode estimates.
- W, kW and MW conversion; invalid total power pauses all switching.
- Persistent command intent and entity-state confirmation; no automatic retries.
- Conservative restore estimates using configured and observed active power.
- Master and aggressive switches; native sensors, events and diagnostics.
- Guided setup, editable loads, optional notifications and guarded pending-command recovery.
- Light/dark README banners and the transparent project-emblem integration icon.

## How It Works

A periodic controller reads the total power sensor. Yellow decisions use the
moving average; red decisions use instantaneous normalized consumption. Export
remains visible as a negative reading but counts as zero for control decisions.
After startup stabilization and a persistence timer, the active load with the lowest disconnection-order number is requested off. State and events are updated only after entity feedback.

Restoration checks the most recently shed load first. It requires a backoff,
available power for the expected load, and a continuous final delay. Both present
and averaged consumption are checked. Zero consumption while a load is off is
never treated as its expected running power.

A shed load has no automatic expiry: it stays queued until sufficient power
is available, even hours later. Both instantaneous and averaged power must leave
room for its conservative estimate, followed by the configured continuous delay.
If margin is lost, the final delay restarts. Stored shed loads survive a restart;
restoration requires management enabled, valid readings and confirmed commands.
Manually turning a shed load on removes it from the queue when observed.

No compatible/available power reading means no switching. An unconfirmed request
blocks further commands until feedback or explicit, supervised recovery.

Supervised Lodi trials on beta `0.1.0b3` confirmed Thermobagno was shed first
with a second physical load running, both for yellow and red thresholds, and
restored automatically in heating mode at 21 °C after power was freed. Consumption
and physical operation were confirmed. The new countdown and intervention-detail
sensors were also verified live on stable `0.1.0`: disconnection and restoration
countdowns decreased on controller ticks, idle waits returned to 0 s, the
restoration status distinguished waiting for power from countdown, and readable
intervention details updated after both actions. Heater consumption returned
to approximately 1570 W after restoration; these observations are HA state and
meter readings, separate from the earlier user-confirmed physical trials.

## Load editor and language

Managed loads are displayed in expanded blocks with name, disconnection order
and **Managed** enabled state. Order **1 is disconnected first**; changing a
position moves the load and renumbers all configured loads, including excluded
ones. Details, adding and removal return to the overview. Choose **Save all
changes** and apply to commit the whole draft; closing the dialog discards it.
The native form uses action selectors beneath the overview, not a custom table.
Up to 100 loads are supported. Pending commands or shed loads block editing.

Entity names, status labels and event labels follow the user's Home Assistant
language: Italian or English fallback. The latest-event sensor uses a translated
state with separate load/reason/time attributes; raw history remains structured.
Separate disconnection and restoration countdowns show **0 s** at rest. A restore
status explains waits for power, safety backoff and the final delay. A dedicated
latest-intervention detail sensor shows the action, load, order, reason and local
time directly in its state. Countdown updates follow controller ticks and do not
guarantee a physical switching instant.

Version 0.1.0 retains the beta 3 change to the old descending-priority convention. Existing entries
are normalized in ascending numeric order, then renumbered 1..N; review the new
order before enabling management after upgrading. Unique IDs, settings and the
persistent shed queue are retained. The stored event history is not rewritten.

## Installation with Marketplace


<!-- ha-marketplace:exclude-start -->

[![Open loadManager in your Home Assistant Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=issu-lab&repository=loadmanager&category=integration)

<!-- ha-marketplace:exclude-end -->

This release is distributed as a **custom repository**, not a default-catalog listing.

1. Open Home Assistant Marketplace, then **Custom repositories**.
2. Add `https://github.com/issu-lab/loadmanager` with category **Integration**.
3. Select stable release **`v0.1.0`**, rather than an unspecified development branch.
4. Download the integration and restart Home Assistant.
5. Open **Settings → Devices & services → Add integration → loadManager**.

Menu labels may vary with the installed Marketplace version. In installations
where the community store still has its former label, use its Custom repositories
menu; the repository URL and integration category are the same.

The integration uses its approved plug-and-lightning emblem inside a circle,
in Nodus Magenta `#F800FF` on a transparent background. It reuses the banner
emblem without redrawing, in `brand/icon.png` (256 px) and
`brand/icon@2x.png` (512 px). Home Assistant 2026.3 or newer loads these local brand images;
the 2026.2.3 runtime used by the automated tests does not verify their display.

### Manual installation

Download `loadmanager.zip` from the [stable release](https://github.com/issu-lab/loadmanager/releases/tag/v0.1.0).
Create `custom_components/loadmanager/` in your Home Assistant configuration and
extract the ZIP contents into that directory. Restart Home Assistant and add
loadManager from Devices & services. Do not extract into a second nested
`loadmanager/loadmanager/` directory.

### Previous beta installations

The integration domain is now `loadmanager`. The previous `loadpilot` beta is
not migrated automatically. If it was installed, disable its master and remove
its config entry before installing loadManager; back up the configuration and
reconfigure the loads under the new integration. Never run both integrations
against the same loads.

The legacy [AppDaemon/MQTT repository](https://github.com/issu-lab/load-manager)
is superseded by this native integration. Its Lodi deployment has been removed;
its source remains available for historical reference. Migration is manual.

## Configuration and First Use

1. Select the total **power** sensor (W, kW or MW), contracted watts and instance name.
2. Add at least one non-critical load, its priority and a conservative running-power estimate.
3. Review the created entities. **Automazione Carichi remains off** until enabled.
4. In Configure, review advanced settings and individual loads. Order 1 is shed first; configure HVAC estimates for the modes actually used.
5. Start with one supervised, non-critical load. Keep physical/manual override
   and the previous configuration available. Enable the master only when ready.

An `input_boolean` is a logical command target; its state is not physical proof
that an appliance switched. The same limitation applies to optimistic device
integrations. Review the device before allowing automatic restoration.

For all defaults, entities, notifications, recovery and migration steps, read
[Configuration and operation](docs/CONFIGURATION.md).

## Verification

The automated suite covers the pure motor, adapter doubles and an isolated
Home Assistant `2026.2.3` runtime with simulated states, services and storage.
It does not demonstrate physical device behavior, a real Marketplace install or
compatibility with every newer Home Assistant release.

```sh
python3 -m unittest discover -s tests -v
# Full runtime suite in an isolated virtual environment:
python3 -m pip install -r requirements-test.txt
python3 -m pytest tests -o asyncio_mode=auto -p no:cacheprovider --timeout=30
python3 scripts/validate_package.py
```

GitHub validation runs local package/unit checks, the isolated runtime suite,
Hassfest and Marketplace validation. A deterministic release ZIP contains only
files from `custom_components/loadmanager/`.

## Known Limitations and Safety

- Physical validation at Lodi covers separate switch/climate cycles and two-load
  trials with the heater alongside the room climate or water heater. Yellow/red
  shedding and heater restoration passed with user confirmation. Consecutive
  shedding of several loads, error conditions and extended operation remain unverified.
- State feedback is not independent proof of electrical switching.
- Estimates and recent measurements do not guarantee an appliance's maximum
  consumption or startup surge; choose conservative estimates.
- Unconfirmed commands deliberately block further actions. Turn the master off,
  inspect the device, then use **Configure → Resolve pending command**.
- No automatic migration from AppDaemon or the old draft domain.
- One instance only; editing loads is blocked while loads are shed or a command is pending.
- No certified protection, automatic emergency recovery, or guarantee against breaker trips.
- Physical screenshots and broader real-device acceptance remain pending; no mock interface is presented as proof.

## Remaining Work

- Validate each installation with non-critical loads under supervision.
- Observe natural cycles, delayed feedback, unavailable sensors and manual overrides.
- Verify delivery through the user's notification target and real Marketplace behavior.
- Confirm README banner theme switching on GitHub before changing other repositories.

## License

[MIT](LICENSE) — Copyright © 2026 iSSU Lab.

> [!TIP]
> **Free to use, welcome to build on.**
>
> You are welcome to use, modify and redistribute loadManager under the MIT
> license, including in your own projects. Retain the copyright and license
> notices as required by that license.
>
> **If you build on this project, please credit iSSU Lab and link to the
> [original repository](https://github.com/issu-lab/loadmanager).**
> This acknowledgment is appreciated, but is not an additional license condition.

<div align="center">

This project is part of the **iSSU Open Homelab ecosystem**.

<a href="https://github.com/issu-lab/Open-Homelab">
  <img src="https://raw.githubusercontent.com/issu-lab/loadmanager/main/assets/issu-open-homelab-badge.png"
       alt="Explore iSSU Open Homelab"
       width="480">
</a>

</div>
