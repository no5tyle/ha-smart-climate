"""Constants for Smart Climate."""

from __future__ import annotations

DOMAIN = "smart_climate"

# Entities chosen in the setup screen
CONF_CLIMATE = "climate_entity"
CONF_INDOOR_TEMP = "indoor_temperature_entity"
CONF_IMPORT_PRICE = "import_price_entity"
CONF_EXPORT_PRICE = "export_price_entity"
CONF_PRICE_SPIKE = "price_spike_entity"
CONF_GRID_POWER = "grid_power_entity"
CONF_GRID_INVERT = "grid_power_invert"
CONF_SOLAR_POWER = "solar_power_entity"
CONF_BATTERY = "battery_level_entity"
CONF_BATTERY_POWER = "battery_power_entity"
CONF_CURTAILMENT = "curtailment_entity"
CONF_AC_POWER = "ac_power_entity"
CONF_AC_ENERGY = "ac_energy_entity"
CONF_SOLAR_POTENTIAL = "solar_potential_entity"
CONF_SOLAR_FORECAST = "solar_forecast_entity"
CONF_BATTERY_INVERT = "battery_power_invert"
CONF_PRICE_FORECAST = "price_forecast_entity"
CONF_EXPORT_FORECAST = "export_forecast_entity"
CONF_WINDOWS = "window_entities"
CONF_NIGHT = "night_entities"
CONF_WEATHER = "weather_entity"
CONF_OUTDOOR_TEMP = "outdoor_temperature_entity"
CONF_NOTIFY = "notify_service"
CONF_MANUAL_HOLD_MINUTES = "manual_hold_minutes"
CONF_INTERVAL_MINUTES = "update_interval_minutes"
CONF_WINDOW_DELAY_SECONDS = "window_delay_seconds"

DEFAULT_MANUAL_HOLD_MINUTES = 120
DEFAULT_INTERVAL_MINUTES = 5
DEFAULT_WINDOW_DELAY_SECONDS = 60
# An open window must block a planned run this long before asking to close up (the
# 5-minute check interval means the reminder comes about 5 minutes in).
WINDOW_BLOCK_NOTIFY_SECONDS = 240

# How often to refresh the daily forecast
FORECAST_REFRESH_MINUTES = 30
# Wait this long after an input changes before deciding, to batch bursts of updates
DEBOUNCE_SECONDS = 3

# Settings exposed as number entities: key -> (min, max, step, unit, icon)
NUMBER_SETTINGS: dict[str, tuple[float, float, float, str, str]] = {
    "day_min_c": (16, 30, 0.5, "°C", "mdi:thermometer-low"),
    "day_max_c": (16, 30, 0.5, "°C", "mdi:thermometer-high"),
    "night_min_c": (16, 30, 0.5, "°C", "mdi:thermometer-low"),
    "night_max_c": (16, 30, 0.5, "°C", "mdi:thermometer-high"),
    "day_target_c": (16, 30, 0.5, "°C", "mdi:thermostat"),
    "night_target_c": (16, 30, 0.5, "°C", "mdi:thermostat"),
    "spike_price": (0.1, 5, 0.05, "$/kWh", "mdi:cash-alert"),
    "surplus_kw": (0.5, 15, 0.5, "kW", "mdi:solar-power"),
    "cool_day_c": (10, 40, 0.5, "°C", "mdi:weather-cloudy"),
    "heat_season_max_c": (5, 30, 0.5, "°C", "mdi:sun-snowflake-variant"),
    "no_heat_above_outdoor_c": (5, 35, 0.5, "°C", "mdi:thermometer-off"),
    "cheap_price": (-1, 1, 0.01, "$/kWh", "mdi:cash-check"),
    "lookahead_h": (0.5, 12, 0.5, "h", "mdi:clock-fast"),
    "cooler_outside_c": (1, 10, 0.5, "°C", "mdi:window-open-variant"),
    "runaway_over_c": (0.5, 5, 0.5, "°C", "mdi:thermometer-alert"),
    "runaway_minutes": (5, 60, 5, "min", "mdi:timer-sand"),
}

DEFAULT_OFF_TIME = "18:00"

# Rules that send a phone notification when Smart Climate switches into them
NOTIFY_RULES = {"paid_to_import", "pre_cool", "price_spike", "price_spike_too_hot", "price_spike_too_cold"}

STORAGE_VERSION = 1
