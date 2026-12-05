"""Smart Climate: energy-aware air conditioner control."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .controller import SmartClimateController

PLATFORMS: list[Platform] = [Platform.SWITCH, Platform.NUMBER, Platform.SENSOR, Platform.BUTTON, Platform.TIME]

type SmartClimateConfigEntry = ConfigEntry[SmartClimateController]


async def async_setup_entry(hass: HomeAssistant, entry: SmartClimateConfigEntry) -> bool:
    """Set up Smart Climate from a config entry."""
    controller = SmartClimateController(hass, entry)
    entry.runtime_data = controller
    # Entities restore the on/off switch and settings first, then control starts.
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    await controller.async_start()
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    hass.async_create_task(controller.async_evaluate())
    return True


async def async_unload_entry(hass: HomeAssistant, entry: SmartClimateConfigEntry) -> bool:
    """Unload a config entry."""
    await entry.runtime_data.async_stop()
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _async_reload(hass: HomeAssistant, entry: SmartClimateConfigEntry) -> None:
    """Reload when the options change."""
    await hass.config_entries.async_reload(entry.entry_id)
