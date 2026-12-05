"""The evening off time."""

from __future__ import annotations

from datetime import time

from homeassistant.components.time import TimeEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from . import SmartClimateConfigEntry
from .entity import SmartClimateEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: SmartClimateConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    async_add_entities([OffTime(entry.runtime_data, "off_time")])


class OffTime(SmartClimateEntity, TimeEntity, RestoreEntity):
    """When the AC is switched off for the evening, whoever started it."""

    _attr_icon = "mdi:clock-end"

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None and last.state not in ("unknown", "unavailable"):
            try:
                self.controller.off_time = time.fromisoformat(last.state)
            except ValueError:
                pass

    @property
    def native_value(self) -> time:
        return self.controller.off_time

    async def async_set_value(self, value: time) -> None:
        self.controller.set_off_time(value)
        self.async_write_ha_state()
