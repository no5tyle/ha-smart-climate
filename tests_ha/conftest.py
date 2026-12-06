"""Fixtures for running Smart Climate inside Home Assistant's test harness."""

from __future__ import annotations

import time

import pytest
from homeassistant.core import HomeAssistant, SupportsResponse
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service

from custom_components.smart_climate.const import (
    CONF_BATTERY,
    CONF_CLIMATE,
    CONF_EXPORT_PRICE,
    CONF_GRID_POWER,
    CONF_IMPORT_PRICE,
    CONF_NIGHT,
    CONF_NOTIFY,
    CONF_PRICE_SPIKE,
    CONF_SOLAR_POWER,
    CONF_WEATHER,
    CONF_WINDOW_DELAY_SECONDS,
    CONF_WINDOWS,
    DOMAIN,
)

CLIMATE = "climate.ac"
OPTIONS = {
    CONF_CLIMATE: CLIMATE,
    CONF_IMPORT_PRICE: "sensor.import_price",
    CONF_EXPORT_PRICE: "sensor.export_price",
    CONF_PRICE_SPIKE: "binary_sensor.price_spike",
    CONF_GRID_POWER: "sensor.grid_power",
    CONF_SOLAR_POWER: "sensor.solar_power",
    CONF_BATTERY: "sensor.battery",
    CONF_WINDOWS: ["binary_sensor.window"],
    CONF_NIGHT: ["input_boolean.night_mode"],
    CONF_WEATHER: "weather.home",
    CONF_NOTIFY: "notify.phone",
    CONF_WINDOW_DELAY_SECONDS: 0,
}


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Load integrations from custom_components."""
    return


# Midday in Strathalbyn, so the evening rule only applies where a test asks for it.
MIDDAY = "2026-12-06T12:00:00+10:30"


@pytest.fixture(autouse=True)
async def strathalbyn_midday(hass: HomeAssistant, freezer):
    await hass.config.async_set_time_zone("Australia/Adelaide")
    hass.config.latitude, hass.config.longitude = -35.26, 138.89
    freezer.move_to(MIDDAY)


def set_ac(
    hass: HomeAssistant,
    mode: str = "off",
    temp: float = 23.0,
    setpoint: float | None = 22.0,
    fan="auto",
    rested: bool = True,
):
    """Set the AC; by default it has been in this mode long enough for the compressor to rest."""
    old = hass.states.get(CLIMATE)
    changed = old is None or old.state != mode
    hass.states.async_set(
        CLIMATE,
        mode,
        {
            "current_temperature": temp,
            "temperature": setpoint,
            "fan_mode": fan,
            "fan_modes": ["auto", "low", "medium", "high"],
            "hvac_modes": ["off", "cool", "heat", "heat_cool", "dry", "fan_only"],
            "friendly_name": "AC",
        },
        timestamp=(time.time() - 3600) if (rested and changed) else None,
    )


def set_house(
    hass: HomeAssistant,
    price=0.30,
    feed_in=0.08,
    grid_kw=0.0,
    solar_kw=0.0,
    battery=60,
    window="off",
    night="off",
    spike="off",
):
    hass.states.async_set("sensor.import_price", str(price), {"unit_of_measurement": "$/kWh"})
    hass.states.async_set("sensor.export_price", str(feed_in), {"unit_of_measurement": "$/kWh"})
    hass.states.async_set("sensor.grid_power", str(grid_kw), {"unit_of_measurement": "kW"})
    hass.states.async_set("sensor.solar_power", str(solar_kw), {"unit_of_measurement": "kW"})
    hass.states.async_set("sensor.battery", str(battery), {"unit_of_measurement": "%"})
    hass.states.async_set("binary_sensor.window", window, {"friendly_name": "Kitchen Window"})
    hass.states.async_set("input_boolean.night_mode", night)
    hass.states.async_set("binary_sensor.price_spike", spike)
    hass.states.async_set("weather.home", "sunny", {"temperature": 24})


@pytest.fixture
def forecast_high():
    """Today's forecast high used by the mocked weather service; tests can change it."""
    return {"value": 25.0}


@pytest.fixture
def services(hass: HomeAssistant, forecast_high):
    """Mock the services Smart Climate calls and return the recorded calls."""
    from homeassistant.util import dt as dt_util

    calls = {
        "set_hvac_mode": async_mock_service(hass, "climate", "set_hvac_mode"),
        "set_temperature": async_mock_service(hass, "climate", "set_temperature"),
        "set_fan_mode": async_mock_service(hass, "climate", "set_fan_mode"),
        "notify": async_mock_service(hass, "notify", "phone"),
    }

    async def _forecast(call):
        today = dt_util.now().replace(hour=12).isoformat()
        return {"weather.home": {"forecast": [{"datetime": today, "temperature": forecast_high["value"]}]}}

    hass.services.async_register("weather", "get_forecasts", _forecast, supports_response=SupportsResponse.ONLY)
    return calls


async def setup_entry(hass: HomeAssistant, enabled: bool = False) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, title="Smart Climate AC", data={}, options=OPTIONS, unique_id=CLIMATE)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    if enabled:
        await hass.services.async_call(
            "switch", "turn_on", {"entity_id": "switch.smart_climate_ac_control"}, blocking=True
        )
        await hass.async_block_till_done()
    return entry
