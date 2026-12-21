"""Diagnostics."""

from __future__ import annotations

from homeassistant.core import HomeAssistant

from .controller import LoadManagerController


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry) -> dict:
    controller: LoadManagerController = entry.runtime_data
    return {
        "config": {k: v for k, v in controller.config.items() if k != "notification_service"},
        "zone": controller.zone,
        "pending_command": controller.pending_command,
        "pending_commands": list(controller.pending_commands.values()),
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
        "restore_blocks": dict(controller.restore_blocks),
        "settings_warnings": controller.settings_warnings,
        "frozen_power": dict(controller.frozen_power),
        "suspended_until": dict(controller.suspended),
        "observed_power": dict(controller.observed_power),
        "is_active": controller.is_active,
        "aggressive": controller.aggressive,
        "mode": controller.mode,
        "saved_climate_modes": dict(controller.saved_climate_modes),
        "real_power": controller.real_power,
        "average_power": controller.average_power,
        "devices_switched_off": controller.devices_switched_off,
        "devices": [
            {
                "name": d.name,
                "entity_id": d.entity_id,
                "entity_type": d.entity_type,
                "priority": d.priority,
                "power_sensor": d.power_sensor,
                "estimated_power": d.estimated_power,
            }
            for d in controller.devices
        ],
        "restore": controller.restore_logic.as_dict(),
        "events": controller.event_log.as_list(),
    }
