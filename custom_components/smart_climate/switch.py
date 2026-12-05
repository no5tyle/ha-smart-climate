"""The switch that turns Smart Climate's control of the AC on and off."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from . import SmartClimateConfigEntry
from .entity import SmartClimateEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: SmartClimateConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    controller = entry.runtime_data
    async_add_entities(
        [
            SmartClimateSwitch(controller, "control"),
            SmartClimateHeatingSwitch(controller, "heating"),
            SmartClimateEveningSwitch(controller, "evening_off"),
        ]
    )


class SmartClimateSwitch(SmartClimateEntity, SwitchEntity, RestoreEntity):
    """On: Smart Climate controls the AC. Off: it only shows what it would do."""

    _attr_icon = "mdi:air-conditioner"

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        # Start off unless it was on before a restart.
        self.controller.enabled = last is not None and last.state == "on"

    @property
    def is_on(self) -> bool:
        return self.controller.enabled

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.controller.async_set_enabled(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.controller.async_set_enabled(False)


class SmartClimateHeatingSwitch(SmartClimateEntity, SwitchEntity, RestoreEntity):
    """On: Smart Climate may heat in heating season. Off (default): cooling only."""

    _attr_icon = "mdi:fire"
    _attr_entity_category = EntityCategory.CONFIG

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        self.controller.settings = replace(
            self.controller.settings, heating_enabled=last is not None and last.state == "on"
        )

    @property
    def is_on(self) -> bool:
        return self.controller.settings.heating_enabled

    async def async_turn_on(self, **kwargs: Any) -> None:
        self.controller.set_setting("heating_enabled", True)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        self.controller.set_setting("heating_enabled", False)
        self.async_write_ha_state()


class SmartClimateEveningSwitch(SmartClimateEntity, SwitchEntity, RestoreEntity):
    """On (default): switch the AC off at the evening off time and don't start it until sunrise."""

    _attr_icon = "mdi:weather-sunset-down"
    _attr_entity_category = EntityCategory.CONFIG

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        self.controller.evening_off = last is None or last.state != "off"

    @property
    def is_on(self) -> bool:
        return self.controller.evening_off

    async def async_turn_on(self, **kwargs: Any) -> None:
        self.controller.set_evening_off(True)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        self.controller.set_evening_off(False)
        self.async_write_ha_state()
