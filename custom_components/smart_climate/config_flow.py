"""Setup and options screens for Smart Climate."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import selector

from .const import (
    CONF_AC_ENERGY,
    CONF_AC_POWER,
    CONF_BATTERY,
    CONF_BATTERY_INVERT,
    CONF_BATTERY_POWER,
    CONF_CLIMATE,
    CONF_CURTAILMENT,
    CONF_EXPORT_FORECAST,
    CONF_EXPORT_PRICE,
    CONF_GRID_INVERT,
    CONF_GRID_POWER,
    CONF_IMPORT_PRICE,
    CONF_INDOOR_TEMP,
    CONF_INTERVAL_MINUTES,
    CONF_MANUAL_HOLD_MINUTES,
    CONF_NIGHT,
    CONF_NOTIFY,
    CONF_OUTDOOR_TEMP,
    CONF_PRICE_FORECAST,
    CONF_PRICE_SPIKE,
    CONF_SOLAR_FORECAST,
    CONF_SOLAR_POTENTIAL,
    CONF_SOLAR_POWER,
    CONF_WEATHER,
    CONF_WINDOW_DELAY_SECONDS,
    CONF_WINDOWS,
    DEFAULT_INTERVAL_MINUTES,
    DEFAULT_MANUAL_HOLD_MINUTES,
    DEFAULT_WINDOW_DELAY_SECONDS,
    DOMAIN,
)

SENSOR = selector.EntitySelector(selector.EntitySelectorConfig(domain="sensor"))
ON_OFF_DOMAINS = ["binary_sensor", "input_boolean", "switch"]


def _notify_services(hass: HomeAssistant) -> list[str]:
    return sorted(f"notify.{name}" for name in hass.services.async_services_for_domain("notify"))


def _schema(hass: HomeAssistant, values: dict[str, Any]) -> vol.Schema:
    """The form, pre-filled with `values`."""

    def opt(key: str) -> vol.Optional:
        return (
            vol.Optional(key, description={"suggested_value": values[key]})
            if values.get(key) not in (None, "", [])
            else vol.Optional(key)
        )

    return vol.Schema(
        {
            vol.Required(CONF_CLIMATE, default=values.get(CONF_CLIMATE, vol.UNDEFINED)): selector.EntitySelector(
                selector.EntitySelectorConfig(domain="climate")
            ),
            opt(CONF_INDOOR_TEMP): SENSOR,
            opt(CONF_IMPORT_PRICE): SENSOR,
            opt(CONF_EXPORT_PRICE): SENSOR,
            opt(CONF_PRICE_FORECAST): SENSOR,
            opt(CONF_EXPORT_FORECAST): SENSOR,
            opt(CONF_PRICE_SPIKE): selector.EntitySelector(selector.EntitySelectorConfig(domain="binary_sensor")),
            opt(CONF_GRID_POWER): SENSOR,
            vol.Optional(CONF_GRID_INVERT, default=values.get(CONF_GRID_INVERT, False)): selector.BooleanSelector(),
            opt(CONF_SOLAR_POWER): SENSOR,
            opt(CONF_BATTERY): SENSOR,
            opt(CONF_BATTERY_POWER): SENSOR,
            opt(CONF_CURTAILMENT): selector.EntitySelector(),
            opt(CONF_AC_POWER): SENSOR,
            opt(CONF_AC_ENERGY): SENSOR,
            opt(CONF_SOLAR_POTENTIAL): SENSOR,
            opt(CONF_SOLAR_FORECAST): SENSOR,
            vol.Optional(
                CONF_BATTERY_INVERT, default=values.get(CONF_BATTERY_INVERT, False)
            ): selector.BooleanSelector(),
            opt(CONF_WINDOWS): selector.EntitySelector(
                selector.EntitySelectorConfig(domain=ON_OFF_DOMAINS, multiple=True)
            ),
            opt(CONF_NIGHT): selector.EntitySelector(
                selector.EntitySelectorConfig(domain=ON_OFF_DOMAINS, multiple=True)
            ),
            opt(CONF_WEATHER): selector.EntitySelector(selector.EntitySelectorConfig(domain="weather")),
            opt(CONF_OUTDOOR_TEMP): SENSOR,
            opt(CONF_NOTIFY): selector.SelectSelector(
                selector.SelectSelectorConfig(options=_notify_services(hass), custom_value=True)
            ),
            vol.Optional(
                CONF_MANUAL_HOLD_MINUTES, default=values.get(CONF_MANUAL_HOLD_MINUTES, DEFAULT_MANUAL_HOLD_MINUTES)
            ): selector.NumberSelector(
                selector.NumberSelectorConfig(min=5, max=720, step=5, unit_of_measurement="min", mode="box")
            ),
            vol.Optional(
                CONF_INTERVAL_MINUTES, default=values.get(CONF_INTERVAL_MINUTES, DEFAULT_INTERVAL_MINUTES)
            ): selector.NumberSelector(
                selector.NumberSelectorConfig(min=1, max=30, step=1, unit_of_measurement="min", mode="box")
            ),
            vol.Optional(
                CONF_WINDOW_DELAY_SECONDS, default=values.get(CONF_WINDOW_DELAY_SECONDS, DEFAULT_WINDOW_DELAY_SECONDS)
            ): selector.NumberSelector(
                selector.NumberSelectorConfig(min=0, max=600, step=10, unit_of_measurement="s", mode="box")
            ),
        }
    )


def _clean(user_input: dict[str, Any]) -> dict[str, Any]:
    """Drop empty optional fields and make numbers whole."""
    out = {k: v for k, v in user_input.items() if v not in (None, "", [])}
    for key in (CONF_MANUAL_HOLD_MINUTES, CONF_INTERVAL_MINUTES, CONF_WINDOW_DELAY_SECONDS):
        if key in out:
            out[key] = int(out[key])
    return out


class SmartClimateConfigFlow(ConfigFlow, domain=DOMAIN):
    """Set up Smart Climate for one air conditioner."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            await self.async_set_unique_id(user_input[CONF_CLIMATE])
            self._abort_if_unique_id_configured()
            climate = self.hass.states.get(user_input[CONF_CLIMATE])
            title = f"Smart Climate {climate.name}" if climate else "Smart Climate"
            return self.async_create_entry(title=title, data={}, options=_clean(user_input))
        return self.async_show_form(step_id="user", data_schema=_schema(self.hass, {}), errors=errors)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return SmartClimateOptionsFlow()


class SmartClimateOptionsFlow(OptionsFlow):
    """Change the entities and timings after setup."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=_clean(user_input))
        current = {**self.config_entry.data, **self.config_entry.options}
        return self.async_show_form(step_id="init", data_schema=_schema(self.hass, current))
