"""Sensors that explain what Smart Climate is doing and why."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import SmartClimateConfigEntry
from .engine import Rule
from .entity import SmartClimateEntity
from .plan import Kind


async def async_setup_entry(
    hass: HomeAssistant, entry: SmartClimateConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    c = entry.runtime_data
    async_add_entities(
        [ReasonSensor(c, "reason"), RuleSensor(c, "rule"), HoldSensor(c, "paused_until"), PlanSensor(c, "plan")]
    )


class ReasonSensor(SmartClimateEntity, SensorEntity):
    """A readable explanation, with every input and the full decision as attributes."""

    _attr_icon = "mdi:message-text"

    @property
    def native_value(self) -> str | None:
        c = self.controller
        if c.on_hold and c.hold_until:
            local = c.hold_until.astimezone()
            return f"Manual change: paused until {local:%H:%M}"
        d = c.last_decision
        if d is None:
            return None
        text = d.reason
        if d.mode and d.setpoint_c is not None and d.action.value == "run":
            text += f" ({d.mode.value} to {d.setpoint_c:g} °C)"
        if not c.enabled:
            text = f"Off. Would do: {text}"
        return text[:255]

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return self.controller.snapshot()


class RuleSensor(SmartClimateEntity, SensorEntity):
    """Which rule applies, for automations and history graphs."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [r.value for r in Rule]
    _attr_icon = "mdi:format-list-numbered"

    @property
    def native_value(self) -> str | None:
        d = self.controller.last_decision
        return d.rule.value if d else None


class HoldSensor(SmartClimateEntity, SensorEntity):
    """When a manual-override pause ends (unknown when not paused)."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_icon = "mdi:hand-back-right"

    @property
    def native_value(self) -> datetime | None:
        c = self.controller
        return c.hold_until if c.on_hold else None


class PlanSensor(SmartClimateEntity, SensorEntity):
    """The next day's plan from the price and weather forecasts; drives the Smart Climate card."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [k.value for k in Kind]
    _attr_icon = "mdi:timeline-clock-outline"
    # The full plan is large and changes every few minutes: keep it out of the database.
    _unrecorded_attributes = frozenset({"windows", "slots"})

    @property
    def native_value(self) -> str | None:
        windows = self.controller.plan_windows
        return windows[0]["kind"] if windows else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        c = self.controller
        windows = c.plan_windows
        return {
            "generated_at": c.plan_generated.isoformat() if c.plan_generated else None,
            "now": windows[0] if windows else None,
            "next": windows[1] if len(windows) > 1 else None,
            "windows": windows,
            "slots": c.plan_rows,
        }
