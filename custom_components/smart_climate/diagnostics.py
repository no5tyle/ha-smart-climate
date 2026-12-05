"""Diagnostics download for Smart Climate."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant

from . import SmartClimateConfigEntry


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: SmartClimateConfigEntry) -> dict[str, Any]:
    """Configuration, latest inputs, decision and command tracking."""
    c = entry.runtime_data
    climate = hass.states.get(c.climate_id)
    return {
        "options": {**entry.data, **entry.options},
        "controller": c.snapshot(),
        "climate_state": climate.as_dict() if climate else None,
    }
