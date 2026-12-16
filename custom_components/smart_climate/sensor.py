"""Sensors that explain what Smart Climate is doing and why."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import UnitOfPower
from homeassistant.core import HomeAssistant, State, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util import dt as dt_util

from . import SmartClimateConfigEntry
from .acload import house_load_without_ac, planned_load, power_now
from .const import (
    CONF_AC_POWER,
    CONF_BATTERY_INVERT,
    CONF_BATTERY_POWER,
    CONF_GRID_INVERT,
    CONF_GRID_POWER,
    CONF_SOLAR_POWER,
)
from .controller import METER_STALE_MINUTES
from .engine import Rule
from .entity import SmartClimateEntity
from .plan import Kind
from .readings import is_stale, power_kw

HOUSE_LOAD_INTERVAL = timedelta(seconds=30)  # the power meters change every few seconds
PLANNED_INTERVAL = timedelta(minutes=5)  # roll the planned windows on even with Control off


async def async_setup_entry(
    hass: HomeAssistant, entry: SmartClimateConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    c = entry.runtime_data
    entities: list[SensorEntity] = [
        ReasonSensor(c, "reason"),
        RuleSensor(c, "rule"),
        HoldSensor(c, "paused_until"),
        PlanSensor(c, "plan"),
        PlannedAcPowerSensor(c, "planned_ac_power"),
    ]
    if c.options.get(CONF_GRID_POWER):
        entities.append(HouseLoadWithoutAcSensor(c, "house_load_without_ac"))
    async_add_entities(entities)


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


class PlannedAcPowerSensor(SmartClimateEntity, SensorEntity):
    """The AC's planned draw: kW now, and a `planned_load` attribute for a battery optimiser.

    `planned_load` is a list of {start, end, power_kw} windows from now to 48 hours
    ahead, the format PowerSync's "planned EV load" setting reads. The plan's periods
    come first, at what the AC was learned to draw in each kind; past the plan's end,
    the AC's typical draw for the hour.
    """

    _attr_device_class = SensorDeviceClass.POWER
    _attr_native_unit_of_measurement = UnitOfPower.KILO_WATT
    _attr_suggested_display_precision = 2
    _attr_icon = "mdi:air-conditioner"
    _unrecorded_attributes = frozenset({"planned_load"})

    def __init__(self, controller, key: str) -> None:
        super().__init__(controller, key)
        self._windows: list[dict] = []

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(async_track_time_interval(self.hass, self._on_interval, PLANNED_INTERVAL))

    @callback
    def _on_interval(self, _now: datetime) -> None:
        self.async_write_ha_state()

    @callback
    def async_write_ha_state(self) -> None:
        self._windows = self._planned()
        super().async_write_ha_state()

    def _planned(self) -> list[dict]:
        c = self.controller
        house = c.house
        cool_kw = house.model.cool_kw if house.model else None
        # With Control off the plan isn't what the AC will do: typical draw only.
        rows = c.plan_rows if c.enabled else []
        return planned_load(rows, house.ac_load, cool_kw, dt_util.utcnow(), lambda t: dt_util.as_local(t).hour)

    @property
    def native_value(self) -> float | None:
        return power_now(self._windows, dt_util.utcnow())

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"planned_load": self._windows, "learned": self.controller.house.ac_load_status}


class HouseLoadWithoutAcSensor(SmartClimateEntity, SensorEntity):
    """The house's load (solar + grid import + battery discharge) less the AC's draw now.

    For a battery optimiser that learns its load forecast from history, so the AC
    isn't counted twice once its planned draw is added back. Unavailable while the
    AC meter has dropped out and the AC may be running.
    """

    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfPower.KILO_WATT
    _attr_suggested_display_precision = 2
    _attr_icon = "mdi:home-lightning-bolt-outline"

    def __init__(self, controller, key: str) -> None:
        super().__init__(controller, key)
        self._value: float | None = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(async_track_time_interval(self.hass, self._on_interval, HOUSE_LOAD_INTERVAL))
        self._value = self._compute()

    @callback
    def _on_interval(self, _now: datetime) -> None:
        self.async_write_ha_state()

    @callback
    def async_write_ha_state(self) -> None:
        self._value = self._compute()
        super().async_write_ha_state()

    def _read(self, key: str, invert_key: str | None = None) -> float | None:
        """A configured power sensor in kW: 0 when not configured, None when it has no reading."""
        o = self.controller.options
        if not (entity_id := o.get(key)):
            return 0.0
        state = self.hass.states.get(entity_id)
        if state is None:
            return None
        return power_kw(state.state, _unit(state), bool(o.get(invert_key)) if invert_key else False)

    def _compute(self) -> float | None:
        o = self.controller.options
        ac_kw: float | None = 0.0
        if ac_id := o.get(CONF_AC_POWER):
            meter = self.hass.states.get(ac_id)
            ac_kw = power_kw(meter.state, _unit(meter)) if meter else None
            if meter is not None and is_stale(
                getattr(meter, "last_reported", None) or meter.last_updated, dt_util.utcnow(), METER_STALE_MINUTES
            ):
                ac_kw = None  # the meter dropped out and kept its last reading
        climate = self.hass.states.get(self.controller.climate_id)
        ac_off = climate is not None and climate.state == "off"
        return house_load_without_ac(
            self._read(CONF_SOLAR_POWER),
            self._read(CONF_GRID_POWER, CONF_GRID_INVERT),
            self._read(CONF_BATTERY_POWER, CONF_BATTERY_INVERT),
            ac_kw,
            ac_off,
        )

    @property
    def available(self) -> bool:
        return self._value is not None

    @property
    def native_value(self) -> float | None:
        return self._value


def _unit(state: State) -> str | None:
    return state.attributes.get("unit_of_measurement")
