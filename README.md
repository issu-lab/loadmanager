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

**English** · [Italiano](README.it.md)

**Native Home Assistant integration for automatic electrical load shedding and restoration.**

</div>

loadManager monitors household power, disconnects configured non-essential loads
by priority during sustained overload and restores them when sufficient power
is available. It runs inside Home Assistant, without AppDaemon, MQTT or external
runtime packages. Configuration and diagnostics use native Home Assistant flows
and entities.

[Installation](#installation-with-marketplace) · [Dashboard cards](#dashboard-cards) · [Configuration](docs/CONFIGURATION.md) · [Troubleshooting](#design-choices-that-affect-your-loads-in-the-020-beta)

## Dashboard cards

The development build includes a full card and two compact layouts. These examples use simulated readings. The stable `0.1.0` release predates the cards.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/issu-lab/loadmanager/main/assets/compact-en-dark.png">
  <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/issu-lab/loadmanager/main/assets/compact-en-light.png">
  <img src="https://raw.githubusercontent.com/issu-lab/loadmanager/main/assets/compact-en-light.png" alt="Compact and Power summary cards in normal operation, before shedding, waiting for restoration and during overload" width="816">
</picture>

The dot shows the **power zone**. The background and icon show **what loadManager is doing**. Both compact layouts use a 10% tint and a thin border when attention is needed.

| Card | Meaning |
|---|---|
| Default | Normal operation |
| Yellow · lightning | A load may be shed or a switch-off command is awaiting feedback |
| Orange · lightning or hourglass | A load was shed or is waiting to restart |
| Red · warning | No load can be shed during an overload, or a sensor, command or integration needs attention |
| Grey · pause | Automatic management is off |

In the third row, **1,210 W** is the margin to yellow. Restoration uses a stricter limit. With a 3,000 W contract and 1,947 W already in use, the 50 W reserve leaves 1,003 W for a 1,303 W heater. It still needs **300 W**. Tap the card to inspect the reason with the default popup action.

## Project Status

| Field | Current state |
|---|---|
| Maturity | 🟢 Stable — initial release |
| Physical validation | Supervised switch, climate and two-load trials on earlier versions |
| Recommended for production | Supervised adoption; see limitations below |
| Setup difficulty | 🟡 Intermediate; requires conservative device estimates and supervised testing |
| Documentation | README and configuration reference |
| Stable version | `0.1.0` / GitHub tag `v0.1.0` |
| Development version | `0.2.0b13` · supervised beta testing pending |
| Home Assistant | Minimum packaged version `2026.2.3`; automated runtime tests on that version |
| Instances | One per Home Assistant |

> [!WARNING]
> The card and new sensors in 0.2.0b13 are awaiting supervised field tests.
> Validate your own installation and device feedback before relying on automation. It can switch real loads and is not certified electrical
> protection. The master starts **off** on a new installation. Never manage the
> same loads with both loadManager and the AppDaemon Load Manager.

## Design choices that affect your loads in the 0.2.0 beta

> [!IMPORTANT]
> **A load can stay off indefinitely.** A countdown of zero does not mean
> power will return immediately. Check **Restoration status**, the pending
> command and the available watts before intervening.

| What you might see | Why it happens and what to check |
|---|---|
| A threshold is reached exactly | A new yellow or red condition starts only **above** its threshold. Hysteresis can keep an existing zone active at equality. |
| Yellow remains visible after demand falls | The **20-second time-weighted average** counts each reading for the time it remains current. A burst of updates has little weight if it lasts only milliseconds. At or below the instantaneous yellow threshold, yellow shedding waits. A matured timer can act on the next rise if the average stayed yellow. Red protection runs independently. |
| A short spike triggers the first disconnection | **The red timer counts elapsed seconds from the first evaluation in the red zone.** If a Shelly EM reports every 15 seconds and the red delay is 5 seconds, loadManager can shed the first load after 5 seconds even if demand fell after 2 seconds. Until the meter reports the drop, Home Assistant still shows the high reading. This can happen with any meter whose reporting interval exceeds the red delay. |
| A load waits despite a positive dashboard margin | **Restoration reserves 50 W below contracted power.** A 3000 W contract allows a projected total of up to 2950 W throughout the final delay. The main dashboard estimate remains relative to yellow. |
| A command is still awaiting confirmation | **All automatic restorations pause.** Retrying or adding another load with uncertain feedback could increase demand. Check the device, turn management off and use **Configure → Resolve pending command**. No automatic retry occurs. |
| Another disconnection occurs before feedback arrives | **Each further disconnection requires a new total meter report after the previous request**, even if the device has already confirmed. During continuous overload, the inter-load delay still applies and instantaneous demand must still exceed yellow. A return to or below yellow during a pending disconnection breaks continuity and resets yellow timing. |
| A smaller load could fit but remains off | The most recently shed eligible load keeps its place even when capacity is insufficient. Temporarily unavailable, disabled, suspended or unestimated loads are skipped without losing their place. |
| A load has no usable power estimate | Zero watts is not a running-power budget. New loads need a positive estimate or a power sensor. Existing loads remain configured and can still be shed. Without a usable estimate or observation, automatic restoration waits. |
| A manually restarted load is shed again | Manual activation ends the old cycle and preserves the original suspension deadline. After two automatic restorations in 30 minutes, another shed suspends automatic restoration for that load. Protection is always on. Only its duration is adjustable (default 60 minutes). |
| Switching stops before a meter warning appears | Missing or stale total power pauses control immediately. The default age limit is 60 seconds. Initial acquisition allows 120 seconds before notification and a missing working meter allows 30 seconds. Stale readings during operation trigger an immediate warning. |
| The meter shows slow or irregular reports | **A steady 15-second meter produces no cadence warning.** Slow reporting stays in diagnostics. After ten intervals, a warning appears if at least 20% of intervals exceed both twice the median and twice the control interval (10 seconds by default). Home Assistant counts repeated reports of the same value as fresh. Check the meter independently if its readings look frozen. |

**Before recovering data**, inspect the actual devices and back up Home Assistant.
Full recovery overwrites damaged operational data, including the queue and
pending commands. It keeps configured loads and settings, sends no commands
and leaves management off. [Recovery instructions](docs/CONFIGURATION.md#recovering-damaged-data)

**What is stored** — Detailed load lists and cumulative event history remain available live. Recorder omits these changing attributes to limit database growth. Both countdown states retain their normal history.

**After a restart**, the confirmed peak window and five-minute blocked-load
warning timer start over in memory. Frozen estimates for queued loads and
valid suspension deadlines survive. Existing usable durations outside the
current selector limits raise a warning instead of changing silently.

## Why It Exists

Short consumption spikes and sustained overload need different responses.
loadManager combines instantaneous power, a 20-second time-weighted moving average, persistence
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
The timers run independently. A red excursion preserves elapsed yellow time
while the average remains high. The first timer to expire can trigger shedding.
After startup stabilization and a persistence timer, the active load with the lowest disconnection-order number is requested off. State and events are updated only after entity feedback.

Restoration checks the most recently shed eligible load first. It requires a fixed pause,
available power for the expected load, and a continuous final delay. Both present
and averaged consumption must leave room for the expected load plus 50 W. Zero consumption while a load is off is
never treated as its expected running power. The estimate includes a confirmed
peak over 30 minutes of operation. Unavailable loads keep their queue position
while other eligible loads can return. Insufficient capacity for an eligible
load holds the queue.

Choose loads that tolerate an interruption and unattended restart. A storage
water heater with suitable controls may be appropriate. Avoid irons, washing
machines and appliances that could restart unexpectedly or lose a cycle.

A shed load has no automatic expiry: it stays queued until sufficient power
is available, even hours later. Both instantaneous and averaged power must leave
room for its conservative estimate, followed by the configured continuous delay.
If margin is lost, the final delay restarts. Stored shed loads survive a restart;
restoration requires management enabled, valid readings and confirmed commands.
Every cycle checks the full queue. A load turned on externally leaves the
queue and can be shed again. The log distinguishes external activation from
automatic restoration. Manual activation preserves the original suspension
deadline and recent automatic restoration count.

**Advanced settings** include a maximum age for total power reports (60 seconds
by default). Missing or stale power pauses switching. Frequent shedding protection
is always active and suspends restoration of a single load for 60 minutes
when it is shed again after two automatic restorations in the last 30 minutes.
Other eligible loads can still return. Only the suspension duration can be
changed in Advanced settings (1–1440 minutes). Upgrades retain the duration
and remove the old off switch.

Pending commands survive restarts. An unconfirmed request blocks restoration.
During sustained overload, loadManager can shed the next eligible load once
the inter-load delay has passed and a new meter report still exceeds the
effective yellow threshold. A reading at or below that threshold during a
pending disconnection cancels the yellow timer. A late confirmation alone
cannot trigger another disconnection. The red timer remains independent.
loadManager never retries an unresolved command.
After 30 seconds it warns in Home Assistant and through the configured
notification target. Failed storage writes pause automatic actions.

**After upgrading from 0.1.0 or a beta**, verify the total power sensor, contracted power, thresholds, timers, shedding order and load estimates before relying on automatic management. Check the two switches and any existing restoration queue even if the upgrade completed without errors.
The card flags loads with neither a sensor nor a positive estimate.
The diagnostic download omits device names, entity IDs, timestamps and
event history. Review remaining power readings and settings before sharing.

Check the total meter's usual reporting interval.
A missing or stale report pauses control immediately. The zone sensor shows
report age and cadence. Regular slow reporting alone raises no alert. The default
maximum age remains 60 seconds. Invalid hysteresis resets to 50 W or 10% of contracted
power, whichever is lower.

Individual load readings expire after five minutes. The latest positive
observation is valid for 24 hours from the sensor report. Versions before 0.2.0b8
stored no observation date, so those observations are ignored on upgrade.
Check your configured estimates, especially for loads without regular reports.
Power already saved for a queued load remains valid for that cycle.

When data is damaged, open **Configure → Recover data**. Check the affected
devices and read the scope before confirming. Full recovery clears the
operational history, queue, suspensions and pending commands. Configuration
is preserved. Recovery leaves automatic management off until you enable it.
See the [configuration reference](docs/CONFIGURATION.md) for timer limits,
recovery and Recorder exclusions.

Supervised trials on `0.1.0b3` confirmed priority-based shedding at both
thresholds and automatic restoration of the previous climate mode. On stable
`0.1.0`, countdowns, restoration phases and intervention details were verified
against entity feedback and meter readings.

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
status explains waits for power, the fixed pause and the final delay. A dedicated
latest-intervention detail sensor shows the action, load, order, reason and local
time directly in its state. The card updates active countdowns locally every
second. At zero it shows **Checking…** until the controller reports the next state.

**Upgrading from versions before 0.2.0b4** migrates the final restoration delay from minutes to
seconds automatically. Back up Home Assistant before upgrading. The default is
60 seconds. A value of zero allows restoration at the first eligible check
after the fixed pause and all other safeguards. Frequent shedding suspension
remains in minutes. Enter whole numbers for all durations.

Version 0.1.0 retains the beta 3 change to the old descending-priority convention. Existing entries
are normalized in ascending numeric order, then renumbered 1..N; review the new
order before enabling management after upgrading. Unique IDs, settings and the
persistent shed queue are retained. The stored event history is not rewritten.

### Choosing a load icon

Starting in `0.2.0b13`, open **Configure → Managed loads**, select a load and choose **Advanced settings for selected load**. Use **Load icon** to find a symbol such as `mdi:water-boiler` for a heater connected to a smart plug. Confirm the details, then choose **Save all changes**.

The icon applies to every loadManager card displaying that load. Its priority number stays visible. Clear the field and save to restore the entity icon. If the entity has no icon, the card uses a generic symbol. The original entity and other cards stay unchanged.

## Adding a dashboard card

Full card with managed loads expanded. Simulated readings.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/issu-lab/loadmanager/main/assets/full-en-dark.png">
  <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/issu-lab/loadmanager/main/assets/full-en-light.png">
  <img src="https://raw.githubusercontent.com/issu-lab/loadmanager/main/assets/full-en-light.png" alt="Full card showing available margin, smoothed power, load priorities and installed version" width="404">
</picture>

The development build bundles the card and editor with the integration. The stable 0.1.0
download linked below does not include them. Back up your Home Assistant
configuration and storage before testing an upgrade. Install the beta in
`custom_components/loadmanager/`, restart Home Assistant and refresh the browser
or companion app. No separate frontend installation or resource entry is required.

1. Open a dashboard in edit mode and choose **Add card → loadManager**.
2. Select the loadManager device. A single device is detected automatically.
3. Choose a title and layout. The full card lets you hide loads, controls and
   history independently. The compact card opens a popup by default. Choose
   inline expansion or enter a local dashboard view path for navigation.
4. For a dashboard overview, select **Power summary**. Set the minimum height
   (90 px by default, adjustable from 80 to 200 px). The card can grow if the
   available width or font size requires wrapping. Tap and hold actions can
   open a popup, expand the card or navigate to a local view. A long press
   defaults to the tap action.
5. Save the card. Configure loads, priorities and thresholds in the integration.

To open a dedicated view on tap and show a popup on a half-second press,
add a full card to the destination view first. Replace the sample path below
with your view's local path.

```yaml
type: custom:loadmanager-card
compact: power
height: 90
action: navigate
path: /dashboard/loads
hold_action: popup
```

The power summary displays instantaneous consumption, zone, the power bar,
available margin and smoothed power. Use the existing compact layout
(`compact: true`) for a short status message with intervention details.

The editor and card follow the Home Assistant UI language (Italian or English).
On the full card, tap **Available margin** or **Smoothed power** for a short
explanation. Expand **Managed loads** to see each entity icon and its shedding
priority (1 goes first). Tap a row with a chevron for power readings. The footer
shows the installed loadManager version reported by the zone sensor.

The card resolves entities from the selected device and their registry keys.
Renaming a dashboard entity does not require editing YAML. When replacing a
controlled appliance, update its entity reference in the integration.

Example for a single instance, with controls hidden:

```yaml
type: custom:loadmanager-card
show_controls: false
```

Hiding controls only affects this card. Home Assistant permissions still apply.
The switches reflect confirmed states. Only turning off automatic management
asks for confirmation, as it also pauses restoration.

The managed loads sensor exposes configured loads in shedding order. Physical
feedback, inclusion in management and queue membership are independent.
The available margin sensor reports the distance to the effective yellow
threshold. In the red zone the card replaces a positive estimate with
**Overload**. The sensor retains its numeric value. With no available load
the disconnection countdown reads zero and the card flags the overload.
**Restoration uses a different budget.** Expand a waiting load to
compare its expected watts with the remaining contracted capacity after the 50 W reserve. See the
[entity reference and example](docs/CONFIGURATION.md#dashboard-data) for details.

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
remains available for historical reference. Migration to the native integration
is manual.

## Configuration and First Use

1. Select the total **power** sensor (W, kW or MW), contracted watts and instance name.
2. Add at least one non-critical load, its priority and a positive running-power estimate or a power sensor. A conservative estimate is recommended even with a sensor.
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

Open `tests/card.html` in a browser to exercise the bundled card with synthetic states and intercepted service calls. The page sets `document.body.dataset.result` to `pass` on success.

GitHub validation runs local package/unit checks, the isolated runtime suite,
a storage round trip on the current Home Assistant release, Hassfest and Marketplace validation. A deterministic release ZIP includes
the contents of `custom_components/loadmanager/` and the MIT license.

## Known Limitations and Safety

- Physical tests covered individual switches, climate devices and two simultaneous
  loads. Consecutive shedding of several loads, error conditions and extended
  operation remain unverified.
- State feedback is not independent proof of electrical switching.
- Estimates and recent measurements do not guarantee an appliance's maximum
  consumption or startup surge; choose conservative estimates.
- To resolve an unconfirmed command manually, turn the master off,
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
