"""The switch that turns Smart Climate's control of the AC on and off."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from . import SmartClimateConfigEntry
from .entity import SmartClimateEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: SmartClimateConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    async_add_entities([SmartClimateSwitch(entry.runtime_data, "control")])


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
