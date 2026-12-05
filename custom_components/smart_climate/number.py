"""Number entities for Smart Climate's comfort ranges and thresholds."""

from __future__ import annotations

from dataclasses import asdict

from homeassistant.components.number import NumberMode, RestoreNumber
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import SmartClimateConfigEntry
from .const import NUMBER_SETTINGS
from .controller import SmartClimateController
from .entity import SmartClimateEntity

# Comfort ranges are everyday controls; thresholds are configuration.
EVERYDAY = {"day_min_c", "day_max_c", "night_min_c", "night_max_c", "day_target_c", "night_target_c"}


async def async_setup_entry(
    hass: HomeAssistant, entry: SmartClimateConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    controller = entry.runtime_data
    async_add_entities(SmartClimateNumber(controller, key) for key in NUMBER_SETTINGS)


class SmartClimateNumber(SmartClimateEntity, RestoreNumber):
    """One engine setting, kept across restarts."""

    _attr_mode = NumberMode.BOX

    def __init__(self, controller: SmartClimateController, key: str) -> None:
        super().__init__(controller, key)
        self._key = key
        low, high, step, unit, icon = NUMBER_SETTINGS[key]
        self._attr_native_min_value = low
        self._attr_native_max_value = high
        self._attr_native_step = step
        self._attr_native_unit_of_measurement = unit
        self._attr_icon = icon
        if key not in EVERYDAY:
            self._attr_entity_category = EntityCategory.CONFIG

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_number_data()
        if last is not None and last.native_value is not None:
            self.controller.settings = type(self.controller.settings)(
                **{**asdict(self.controller.settings), self._key: float(last.native_value)}
            )

    @property
    def native_value(self) -> float:
        return getattr(self.controller.settings, self._key)

    async def async_set_native_value(self, value: float) -> None:
        self.controller.set_setting(self._key, value)
        self.async_write_ha_state()
