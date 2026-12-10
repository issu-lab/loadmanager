"""Constants. PROJECT NAME / DOMAIN NOT FINAL - placeholder."""

from __future__ import annotations

DOMAIN = "load_manager_draft"  # placeholder; final project name still to be decided

STORAGE_VERSION = 1
STORAGE_KEY = f"{DOMAIN}.state"

PLATFORMS = ["sensor", "switch", "event"]

# config keys
CONF_POWER_SENSOR = "power_sensor"
CONF_CONTRACTED_POWER = "contracted_power"
CONF_TIMER_RED_SECONDS = "timer_red_seconds"
CONF_TIMER_YELLOW_SECONDS = "timer_yellow_seconds"
CONF_DELAY_BETWEEN_SWITCHOFF = "delay_between_switchoff"
CONF_DELAY_RESTORE_MINUTES = "delay_restore_minutes"
CONF_EXPONENTIAL_PAUSE_BASE = "exponential_pause_base"
CONF_LOOP_INTERVAL_SECONDS = "loop_interval_seconds"
CONF_NOTIFICATION_SERVICE = "notification_service"
CONF_DEVICES = "devices"
CONF_YELLOW_FACTOR = "yellow_factor"
CONF_RED_FACTOR = "red_factor"
CONF_HYSTERESIS = "hysteresis"

DEFAULTS = {
    CONF_CONTRACTED_POWER: 3000,
    CONF_TIMER_RED_SECONDS: 10,
    CONF_TIMER_YELLOW_SECONDS: 100,
    CONF_DELAY_BETWEEN_SWITCHOFF: 5,
    CONF_DELAY_RESTORE_MINUTES: 1,
    CONF_EXPONENTIAL_PAUSE_BASE: 5,
    CONF_LOOP_INTERVAL_SECONDS: 5,
    CONF_YELLOW_FACTOR: 1.10,
    CONF_RED_FACTOR: 1.33,
    CONF_HYSTERESIS: 50.0,
}
