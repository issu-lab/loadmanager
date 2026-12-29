# loadManager roadmap

## 0.2.0b13 — Supervised acceptance

- [ ] Select, replace and clear an individual load icon in Home Assistant and confirm the fallback on a phone.

- [ ] Verify the installed version, translated margin and consumption labels,
  icon priorities and compact status colors in both themes after a frontend refresh.

- [ ] Back up configuration and persistent storage. Verify the upgrade from
  0.1.0, 0.2.0b1, 0.2.0b3, 0.2.0b6, 0.2.0b7, 0.2.0b8, 0.2.0b9, 0.2.0b10, 0.2.0b11 and 0.2.0b12, existing identities, recovery procedure and a single card registration
  after reloads and restarts.
- [ ] Verify steady 15-second reporting without warnings, burst reporting,
  the 20-second weighted average, the 50 W restoration reserve and card deficit, the wait for a new report between disconnections, and irregular
  and stale meter warnings under supervision.
- [ ] Verify migrated restoration seconds, inter-load timing, countdown
  synchronization after phone sleep and zero-delay behavior with simulated loads.
- [ ] Verify device selection, renamed entities, section visibility, compact
  actions and popup behavior on phone, tablet and desktop in Home Assistant.
  Check both languages, light and dark themes, and control feedback.
- [ ] With supervision, compare device feedback with the displayed priority,
  canceled peaks, multi-load shedding, aggressive mode, manual overrides,
  LIFO restoration, power deficit, interrupted delays and restart with a
  queued load. Check absent readings and unconfirmed commands safely.
- [ ] Check the total sensor reporting cadence, stale-reading warning and
  automatic recovery. Use simulated loads to verify late confirmations,
  the 30-second alert, per-load suspension across restart and recovery
  with multiple pending commands before any supervised appliance tests.
- [ ] Verify alternating thresholds, skipped loads returning to the queue,
  original suspension deadlines after manual activation and overload warnings
  without an eligible load. Compare Recorder growth and both countdown histories.
- [ ] On a test instance, verify guided recovery, manual reactivation and
  invalid settings correction. Verify the stale-load notice, irregular
  reporting and a late confirmation inside the yellow hysteresis band.
- [ ] Verify yellow expiry during a sudden demand drop and a subsequent rise,
  listener cleanup after renaming entities and warnings on older unestimated loads.
- [ ] Verify the log, the latest five records and the full 20-event history.

## Stable 1.0.0

- [ ] Resolve beta findings and confirm acceptance before release.
- [ ] Capture sanitized screenshots of the final card in normal operation,
  overload, restoration and compact layout.
- [ ] Verify the public repository and actual releases before any social post.
  Check Power Control against its current documentation before comparing features.
