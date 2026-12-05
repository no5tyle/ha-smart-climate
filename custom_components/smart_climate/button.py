"""Button to end a manual-override pause early."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import SmartClimateConfigEntry
from .entity import SmartClimateEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: SmartClimateConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    async_add_entities([ResumeButton(entry.runtime_data, "resume")])


class ResumeButton(SmartClimateEntity, ButtonEntity):
    """Resume control now instead of waiting out the pause."""

    _attr_icon = "mdi:play"

    async def async_press(self) -> None:
        await self.controller.async_resume()
