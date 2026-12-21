"""Diagnostics."""

from __future__ import annotations

from homeassistant.core import HomeAssistant

from .controller import LoadManagerController
from .validation import has_estimate


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry) -> dict:
    controller: LoadManagerController = entry.runtime_data
    # Export an allowlist. Never serialize the raw config, names, IDs or history.
    keys = ("contracted_power", "yellow_factor", "red_factor", "hysteresis",
            "loop_interval_seconds", "timer_red_seconds", "timer_yellow_seconds",
            "delay_between_switchoff", "delay_restore_seconds", "exponential_pause_base",
            "max_power_age", "suspension_minutes", "startup_limit")
    return {
        "config": {k: v for k in keys if type(v := controller.config.get(k)) in (int, float)},
        "zone": controller.zone,
        "pending_commands": len(controller.pending_commands),
        "storage_error": controller.storage_error,
        "power_error": controller.power_error,
        "power_status": controller.power_status,
        "report_interval_s": controller.report_interval,
        "report_age_s": controller.report_age,
        "late_reports_pct": controller.late_percent,
        "irregular_reports": controller.irregular_reports,
        "invalid_settings": controller.config_errors,
        "slow_reports": controller.slow_reports,
        "storage_locked": controller.storage_locked,
        "blocked_loads": len(controller.restore_blocks),
        "settings_warnings": controller.settings_warnings,
        "suspended_loads": len(controller.suspended),
        "is_active": controller.is_active,
        "aggressive": controller.aggressive,
        "mode": controller.mode,
        "real_power": controller.real_power,
        "average_power": controller.average_power,
        "shed_count": len(controller.devices_switched_off),
        "devices": [
            {
                "entity_type": d.entity_id.partition(".")[0],
                "priority": d.priority,
                "enabled": d.enabled,
                "has_sensor": bool(d.power_sensor),
                "has_estimate": has_estimate(d.estimated_power),
                "queued": d.entity_id in controller.devices_switched_off,
                "pending": d.entity_id in controller.pending_commands,
                "blocked": d.entity_id in controller.restore_blocks,
            }
            for d in controller.devices
        ],
    }
