"""Smart Climate decision engine.

Pure Python with no Home Assistant imports, so the rules can be unit tested in
isolation. The Home Assistant layer gathers `Inputs` from entities, keeps the
`Settings` (comfort ranges and thresholds) and applies the returned `Decision`.

Rules are evaluated in priority order; the first that applies wins:

1. Missing indoor temperature            -> do nothing.
2. Night and the AC is off              -> leave it off (never start it at night).
3. Paid to import                        -> run hard: cool to the bottom of the range,
                                            or (heating, if enabled) heat to the middle.
                                            Allowed with windows open.
4. A window is open                      -> switch off what we started.
5. Price spike                           -> fan only, unless far outside the range.
6. Spare solar                           -> pre-cool (or pre-heat, if heating is enabled).
7. Night and the AC is cooling           -> cool to the bottom of the night range.
8. Too warm                              -> cool to the bottom of the range, then stop.
9. Too cold (heating, if enabled)        -> heat to just inside the range, then stop.
10. Otherwise                            -> switch off what we started.

Smart Climate is cooling-first: whenever it cools, it aims for the bottom of the
comfort range. Heating is off unless `heating_enabled` is set, and even then is
only chosen in heating season (today's forecast high at or below
`heat_season_max_c`) and never while it is warm outside (`no_heat_above_outdoor_c`).
Hot air from ducted vents is uncomfortable, so heating never aims above the
middle of the comfort range.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum


class HvacMode(StrEnum):
    """HVAC modes, matching Home Assistant's climate states."""

    OFF = "off"
    COOL = "cool"
    HEAT = "heat"
    HEAT_COOL = "heat_cool"
    DRY = "dry"
    FAN_ONLY = "fan_only"


class Action(StrEnum):
    """What the controller should do with the AC."""

    NONE = "none"  # leave the AC as it is
    RUN = "run"  # set mode, setpoint and fan speed
    FAN_ONLY = "fan_only"
    OFF = "off"


class Rule(StrEnum):
    """Which rule produced the decision (exposed as a sensor in HA)."""

    NO_TEMPERATURE = "no_temperature"
    NIGHT_OFF = "night_off"
    PAID_TO_IMPORT = "paid_to_import"
    WINDOW_OPEN = "window_open"
    PRICE_SPIKE = "price_spike"
    PRICE_SPIKE_TOO_HOT = "price_spike_too_hot"
    PRICE_SPIKE_TOO_COLD = "price_spike_too_cold"
    SPARE_SOLAR = "spare_solar"
    NIGHT_HOLD = "night_hold"
    COOLING = "cooling"
    HEATING = "heating"
    COMFORTABLE = "comfortable"


@dataclass(frozen=True)
class Settings:
    """User-adjustable settings. Defaults match the original AC Auto automation."""

    day_min_c: float = 21.0
    day_max_c: float = 25.0
    night_min_c: float = 19.0
    night_max_c: float = 24.0
    spike_price: float = 0.60  # $/kWh
    peak_price: float = 0.35  # $/kWh; with a low battery, the range widens
    surplus_kw: float = 3.0  # export needed to count as spare solar
    battery_full_pct: float = 90.0
    battery_low_pct: float = 30.0
    heating_enabled: bool = False  # cooling-first: never heat unless switched on
    hot_day_c: float = 30.0  # forecast high that makes pre-cooling worthwhile
    heat_season_max_c: float = 20.0  # forecast high at or below which heating is allowed
    no_heat_above_outdoor_c: float = 22.0  # never heat while it is this warm outside
    hysteresis_c: float = 1.0
    spike_tolerance_c: float = 2.0  # how far outside the range before ignoring a spike
    min_solar_kw: float = 0.5  # below this the sun isn't really up


@dataclass(frozen=True)
class Inputs:
    """A snapshot of everything the engine looks at."""

    indoor_c: float | None
    hvac_mode: HvacMode = HvacMode.OFF
    import_price: float = 0.30  # $/kWh, negative means you are paid to import
    export_price: float = 0.05  # $/kWh, negative means exporting costs money
    grid_kw: float = 0.0  # positive = importing, negative = exporting
    solar_kw: float = 0.0
    battery_pct: float | None = None
    price_spike: bool = False  # the retailer's own spike flag
    window_open: bool = False
    night: bool = False
    forecast_high_c: float | None = None
    outdoor_c: float | None = None
    owns_ac: bool = False  # True when Smart Climate started the current run


@dataclass(frozen=True)
class Decision:
    """What to do, and why."""

    action: Action
    rule: Rule
    reason: str
    mode: HvacMode | None = None
    setpoint_c: float | None = None
    fan: str | None = None
    details: dict = field(default_factory=dict, compare=False)


def _fmt(value: float) -> str:
    """Format a temperature or price without trailing .0."""
    return f"{value:g}"


def decide(inputs: Inputs, settings: Settings | None = None) -> Decision:
    """Return the decision for one snapshot of inputs."""
    s = settings or Settings()
    i = inputs

    low = s.night_min_c if i.night else s.day_min_c
    high = s.night_max_c if i.night else s.day_max_c
    mid = round((low + high) / 2)

    # Peak price with a low battery: tolerate a degree more each way.
    stretched = i.import_price >= s.peak_price and i.battery_pct is not None and i.battery_pct < s.battery_low_pct
    low_e = low - 1 if stretched else low
    high_e = high + 1 if stretched else high

    hot_day = i.forecast_high_c is not None and i.forecast_high_c >= s.hot_day_c
    heat_allowed = (
        s.heating_enabled
        and i.forecast_high_c is not None
        and i.forecast_high_c <= s.heat_season_max_c
        and (i.outdoor_c is None or i.outdoor_c < s.no_heat_above_outdoor_c)
    )
    running = i.hvac_mode not in (HvacMode.OFF, HvacMode.FAN_ONLY)
    details = {
        "range": [low, high],
        "effective_range": [low_e, high_e],
        "heat_allowed": heat_allowed,
        "hot_day": hot_day,
        "stretched": stretched,
    }

    def stop_if_ours(rule: Rule, reason: str) -> Decision:
        if i.owns_ac and i.hvac_mode != HvacMode.OFF:
            return Decision(Action.OFF, rule, reason, details=details)
        return Decision(Action.NONE, rule, reason, details=details)

    def run(rule: Rule, reason: str, mode: HvacMode, setpoint: float, fan: str = "auto") -> Decision:
        return Decision(Action.RUN, rule, reason, mode, float(setpoint), fan, details)

    t = i.indoor_c
    if t is None:
        return Decision(Action.NONE, Rule.NO_TEMPERATURE, "No indoor temperature", details=details)

    if i.night and i.hvac_mode == HvacMode.OFF:
        return Decision(Action.NONE, Rule.NIGHT_OFF, "Night: AC is off, leaving it off", details=details)

    # Heat only when it's heating season and the room is below the middle of the range.
    wants_heat = heat_allowed and t < mid

    # 3. Paid to import: extra load either earns money from the grid or soaks up
    #    exports that would cost money. Allowed even with windows open.
    if i.import_price < 0 and (i.grid_kw > 0.05 or i.export_price <= 0):
        price = f"{_fmt(round(i.import_price * 100, 1))} c/kWh"
        suffix = ", windows open" if i.window_open else ""
        if wants_heat:
            return run(Rule.PAID_TO_IMPORT, f"Paid to use power ({price}){suffix}", HvacMode.HEAT, mid, "high")
        return run(Rule.PAID_TO_IMPORT, f"Paid to use power ({price}){suffix}", HvacMode.COOL, low, "high")

    # 4. Windows open: don't waste energy, but only stop what we started.
    if i.window_open:
        return stop_if_ours(Rule.WINDOW_OPEN, "Window open")

    # 5. Price spike.
    if i.price_spike or i.import_price >= s.spike_price:
        price = f"{_fmt(round(i.import_price * 100))} c/kWh"
        if t > high + s.spike_tolerance_c:
            return run(Rule.PRICE_SPIKE_TOO_HOT, f"Price spike ({price}), but too hot", HvacMode.COOL, high + 1)
        if t < low - s.spike_tolerance_c and heat_allowed:
            return run(Rule.PRICE_SPIKE_TOO_COLD, f"Price spike ({price}), but too cold", HvacMode.HEAT, low - 1)
        if running:
            return Decision(Action.FAN_ONLY, Rule.PRICE_SPIKE, f"Price spike ({price}): fan only", details=details)
        return Decision(Action.NONE, Rule.PRICE_SPIKE, f"Price spike ({price}): holding off", details=details)

    # 6. Spare solar: battery nearly full and exporting plenty, or paying to export.
    exporting_kw = -i.grid_kw
    spare = i.solar_kw > s.min_solar_kw and (
        (exporting_kw >= s.surplus_kw and (i.battery_pct or 0) >= s.battery_full_pct) or i.export_price < 0
    )
    if spare and not i.night:
        if hot_day or t >= mid + 1:
            return run(
                Rule.SPARE_SOLAR,
                f"Pre-cooling on spare solar ({_fmt(round(exporting_kw, 1))} kW export)",
                HvacMode.COOL,
                low,
                "high",
            )
        if heat_allowed and t <= mid - 1:
            return run(
                Rule.SPARE_SOLAR,
                f"Pre-heating on spare solar ({_fmt(round(exporting_kw, 1))} kW export)",
                HvacMode.HEAT,
                mid,
                "high",
            )

    # 7. Night with the AC already running: let its thermostat hold the range.
    if i.night and i.hvac_mode in (HvacMode.COOL, HvacMode.HEAT, HvacMode.HEAT_COOL):
        reason = f"Night: holding {_fmt(low)}–{_fmt(high)} °C"
        if i.hvac_mode == HvacMode.COOL:
            return run(Rule.NIGHT_HOLD, reason, HvacMode.COOL, low)
        if not s.heating_enabled:
            return Decision(Action.NONE, Rule.NIGHT_HOLD, "Night: heating is yours, leaving it", details=details)
        if i.hvac_mode == HvacMode.HEAT:
            return run(Rule.NIGHT_HOLD, reason, HvacMode.HEAT, low_e + 1)
        return run(Rule.NIGHT_HOLD, reason, HvacMode.HEAT_COOL, round((low_e + high_e) / 2))

    note = " (peak price, low battery: range widened)" if stretched else ""

    # 8. Too warm: cool to the bottom of the range, and keep our run going until it gets there.
    #    The bottom is the normal one even when the range is widened: widening only delays the start.
    if t > high_e or (i.owns_ac and i.hvac_mode == HvacMode.COOL and t > low):
        return run(Rule.COOLING, f"Cooling to comfort{note}", HvacMode.COOL, low)

    # 9. Too cold, heating season only.
    if heat_allowed and (t < low_e or (i.owns_ac and i.hvac_mode == HvacMode.HEAT and t < low_e + s.hysteresis_c)):
        return run(Rule.HEATING, f"Heating to comfort{note}", HvacMode.HEAT, low_e + s.hysteresis_c)

    # 10. Comfortable.
    return stop_if_ours(Rule.COMFORTABLE, f"Comfortable at {_fmt(t)} °C")
