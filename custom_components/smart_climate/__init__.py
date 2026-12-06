"""Smart Climate: energy-aware air conditioner control."""

from __future__ import annotations

import logging
from pathlib import Path

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType
from homeassistant.loader import async_get_integration

from .const import DOMAIN
from .controller import SmartClimateController

_LOGGER = logging.getLogger(__name__)

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
FRONTEND_URL = "/smart_climate/frontend"

PLATFORMS: list[Platform] = [Platform.SWITCH, Platform.NUMBER, Platform.SENSOR, Platform.BUTTON, Platform.TIME]

type SmartClimateConfigEntry = ConfigEntry[SmartClimateController]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Serve the Smart Climate card and load it on every dashboard."""
    if hass.http is None:  # no web server (tests)
        return True
    from homeassistant.components.frontend import add_extra_js_url
    from homeassistant.components.http import StaticPathConfig

    integration = await async_get_integration(hass, DOMAIN)
    await hass.http.async_register_static_paths(
        [StaticPathConfig(FRONTEND_URL, str(Path(__file__).parent / "frontend"), False)]
    )
    try:
        add_extra_js_url(hass, f"{FRONTEND_URL}/smart-climate-card.js?v={integration.version}")
    except KeyError:  # frontend not loaded
        _LOGGER.debug("Frontend not loaded; the Smart Climate card won't be available")
    return True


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
