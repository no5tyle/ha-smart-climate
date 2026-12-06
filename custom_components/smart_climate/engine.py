"""Smart Climate decision engine.

Pure Python with no Home Assistant imports, so the rules can be unit tested in
isolation. The Home Assistant layer gathers `Inputs` from entities, keeps the
`Settings` (comfort ranges and thresholds) and applies the returned `Decision`.

Rules are evaluated in priority order; the first that applies wins:

1. Missing indoor temperature            -> do nothing.
2. Night and the AC is off              -> leave it off (never start it at night).
3. Paid to import                        -> run hard: cool to the bottom of the range,
                                            or (heating, if enabled) heat to the middle.
                                            Allowed with windows open and in the evening.
4. A window is open                      -> switch off what we started.
5. Price spike                           -> fan only, unless far outside the range.
6. After the evening off time            -> switch off what we started; don't start.
7. Cheap power (spare solar, or cheap grid without draining the battery),
   once it's warmer outside than in      -> pre-cool to the bottom of the range, sooner
                                            when the price forecast shows an expensive
                                            period coming (or pre-heat, if enabled).
8. Cooler outside than in                -> switch off what we started: open up instead.
9. Night and the AC is cooling           -> cool to the night target.
10. Too warm (1 °C above the target)     -> cool to the target and hold it.
                                            Coasting (on battery or at peak price):
                                            only cool when above the range, just back
                                            inside it, then stop.
11. Too cold (heating, if enabled)       -> heat to just inside the range, then stop.
12. Otherwise                            -> switch off what we started.

Smart Climate is cooling-first. The comfort range is the limits; the target is where
the house normally sits. Only cheap power (spare solar, cheap grid, paid to import)
cools below the target, to the bottom of the range, storing cool for the evening.
Heating is off unless `heating_enabled` is set, and even then is
only chosen in heating season (today's forecast high at or below
`heat_season_max_c`) and never while it is warm outside (`no_heat_above_outdoor_c`).
Hot air from ducted vents is uncomfortable, so heating never aims above the
middle of the comfort range.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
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
    EVENING_OFF = "evening_off"
    PRE_COOL = "pre_cool"
    COOLER_OUTSIDE = "cooler_outside"
    NIGHT_HOLD = "night_hold"
    COASTING = "coasting"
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
    day_target_c: float = 23.0  # where the house normally sits (kept inside the range)
    night_target_c: float = 21.5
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
    cheap_price: float = 0.10  # $/kWh; grid power this cheap counts as cheap
    coast_battery_kw: float = 0.5  # battery discharge above this means coasting (smaller flows are balancing)
    lookahead_h: float = 3.0  # how far ahead to look for expensive prices (read by the HA layer)
    cooler_outside_c: float = 3.0  # outside this much cooler than inside: open up instead
    runaway_over_c: float = 1.5  # this far from the setpoint and not improving: running away
    runaway_minutes: float = 15.0  # ...after the AC has been running this long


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
    battery_kw: float = 0.0  # positive = discharging
    after_off_time: bool = False  # between the evening off time and sunrise
    price_ahead_max: float | None = None  # highest forecast import price in the lookahead window
    price_ahead_at: str | None = None  # when that price starts, e.g. "18:30"
    fan_mode: str | None = None  # the AC's fan speed now
    trend_c_per_h: float | None = None  # indoor temperature trend over the runaway window
    run_minutes: float | None = None  # how long Smart Climate's current run has been going
    curtailed: bool = False  # solar is being curtailed (e.g. PowerSync blocking export): power is free
    ac_kw: float | None = None  # what the AC is drawing now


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


FAN_AUTO, FAN_MEDIUM, FAN_HIGH, FAN_BOOST = "auto", "medium", "high", "focus"
STORE_COOL_RULES = {"paid_to_import", "pre_cool", "spare_solar"}


def decide(inputs: Inputs, settings: Settings | None = None) -> Decision:
    """Return the decision for one snapshot of inputs, with the fan speed chosen."""
    s = settings or Settings()
    d = _decide(inputs, s)
    if d.action != Action.RUN or d.mode not in (HvacMode.COOL, HvacMode.HEAT, HvacMode.HEAT_COOL):
        return d
    fan, why = choose_fan(inputs, s, d)
    return replace(d, fan=fan, details={**d.details, "fan_reason": why})


def choose_fan(i: Inputs, s: Settings, d: Decision) -> tuple[str, str]:
    """Fan speed for a run: as hard as the house needs, quieter at night and when coasting.

    Running away (well off the setpoint and not improving after the AC has had time)
    gets the boost fan, whatever else applies; it eases off once the house is clearly
    coming back.
    """
    t = i.indoor_c
    gap = (t - d.setpoint_c) if d.mode != HvacMode.HEAT else (d.setpoint_c - t)
    improving = i.trend_c_per_h is not None and (
        i.trend_c_per_h <= -0.2 if d.mode != HvacMode.HEAT else i.trend_c_per_h >= 0.2
    )
    settled_in = i.run_minutes is not None and i.run_minutes >= s.runaway_minutes
    if i.fan_mode == FAN_BOOST and i.owns_ac:
        clearly_back = gap <= s.runaway_over_c - 0.5 or (
            i.trend_c_per_h is not None
            and (i.trend_c_per_h <= -0.5 if d.mode != HvacMode.HEAT else i.trend_c_per_h >= 0.5)
        )
        if not clearly_back:
            return FAN_BOOST, f"Running away: {gap:.1f} °C off the setpoint, boost until it's clearly coming back"
    elif i.owns_ac and settled_in and gap > s.runaway_over_c and not improving:
        return FAN_BOOST, f"Running away: {gap:.1f} °C off the setpoint and not improving"

    quiet = i.night or bool(d.details.get("coasting"))
    if d.rule.value in STORE_COOL_RULES:
        return FAN_HIGH, "Storing cool on cheap power"
    if gap <= 0.5:
        return FAN_AUTO, "At the setpoint"
    if quiet:
        return FAN_MEDIUM, "Night: medium at most" if i.night else "Coasting: medium at most"
    return FAN_MEDIUM, f"Closing in: {gap:.1f} °C to go"


def _decide(i: Inputs, s: Settings) -> Decision:
    """The rules, in priority order (see the module docstring)."""

    low = s.night_min_c if i.night else s.day_min_c
    high = s.night_max_c if i.night else s.day_max_c
    mid = round((low + high) / 2)
    target = min(max(s.night_target_c if i.night else s.day_target_c, low), high)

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

    exporting_kw = -i.grid_kw
    # While solar is curtailed the solar reading only shows what's used and the battery
    # wobbles as it balances: the power is free whatever those readings say.
    spare = i.curtailed or (
        i.solar_kw > s.min_solar_kw
        and ((exporting_kw >= s.surplus_kw and (i.battery_pct or 0) >= s.battery_full_pct) or i.export_price < 0)
    )
    on_battery = not i.curtailed and i.battery_kw >= s.coast_battery_kw
    cheap = spare or (i.import_price <= s.cheap_price and not on_battery)
    expensive_ahead = i.price_ahead_max is not None and i.price_ahead_max >= s.peak_price
    coasting = not cheap and (on_battery or i.import_price >= s.peak_price)
    details = {
        "range": [low, high],
        "target": target,
        "effective_range": [low_e, high_e],
        "heat_allowed": heat_allowed,
        "hot_day": hot_day,
        "stretched": stretched,
        "spare_solar": spare,
        "cheap": cheap,
        "coasting": coasting,
        "expensive_ahead": expensive_ahead,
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

    # 5. Price spike. Don't start the AC for it in the evening.
    if i.price_spike or i.import_price >= s.spike_price:
        price = f"{_fmt(round(i.import_price * 100))} c/kWh"
        may_start = running or not i.after_off_time
        if t > high + s.spike_tolerance_c and may_start:
            return run(Rule.PRICE_SPIKE_TOO_HOT, f"Price spike ({price}), but too hot", HvacMode.COOL, high + 1)
        if t < low - s.spike_tolerance_c and heat_allowed and may_start:
            return run(Rule.PRICE_SPIKE_TOO_COLD, f"Price spike ({price}), but too cold", HvacMode.HEAT, low - 1)
        if running:
            return Decision(Action.FAN_ONLY, Rule.PRICE_SPIKE, f"Price spike ({price}): fan only", details=details)
        return Decision(Action.NONE, Rule.PRICE_SPIKE, f"Price spike ({price}): holding off", details=details)

    # 6. Evening: the sun is off the house; stop what we started and don't start again.
    if i.after_off_time:
        if i.owns_ac and i.hvac_mode != HvacMode.OFF:
            return Decision(Action.OFF, Rule.EVENING_OFF, "Evening: switching off", details=details)
        if running:
            return Decision(Action.NONE, Rule.EVENING_OFF, "Evening: leaving your run alone", details=details)
        return Decision(Action.NONE, Rule.EVENING_OFF, "Evening: not starting the AC", details=details)

    # 7. Cheap power: store cool in the house, sooner if an expensive period is coming.
    #    Only once it's warmer outside than in: before that the house isn't gaining heat.
    warming = i.outdoor_c is None or i.outdoor_c > t
    if cheap and not i.night:
        if i.curtailed:
            source = "curtailed solar"
        elif spare and i.export_price < 0:
            source = f"negative feed-in ({_fmt(round(i.export_price * 100, 1))} c/kWh)"
        elif spare:
            source = f"spare solar ({_fmt(round(exporting_kw, 1))} kW export)"
        else:
            source = f"cheap power ({_fmt(round(i.import_price * 100, 1))} c/kWh)"
        if not warming:
            pass  # cooling waits until it's warmer outside; pre-heating below is unaffected
        elif expensive_ahead and (hot_day or t >= mid) and t > low + 0.5:
            ahead = f"{_fmt(round(i.price_ahead_max * 100))} c/kWh" + (
                f" at {i.price_ahead_at}" if i.price_ahead_at else ""
            )
            return run(Rule.PRE_COOL, f"Pre-cooling on {source} before {ahead}", HvacMode.COOL, low, "high")
        elif spare and (hot_day or t >= mid + 1):
            return run(Rule.SPARE_SOLAR, f"Pre-cooling on {source}", HvacMode.COOL, low, "high")
        if spare and heat_allowed and t <= mid - 1:
            return run(Rule.SPARE_SOLAR, f"Pre-heating on {source}", HvacMode.HEAT, mid, "high")

    # 8. Cooler outside than in, house neither cold nor too hot: open up instead of running the AC.
    if i.outdoor_c is not None and i.outdoor_c <= t - s.cooler_outside_c and low < t <= high_e + 1:
        return stop_if_ours(Rule.COOLER_OUTSIDE, f"Cooler outside ({_fmt(i.outdoor_c)} °C) than in ({_fmt(t)} °C)")

    # 9. Night with the AC already running: let its thermostat hold the range.
    if i.night and i.hvac_mode in (HvacMode.COOL, HvacMode.HEAT, HvacMode.HEAT_COOL):
        reason = f"Night: holding {_fmt(target)} °C"
        if i.hvac_mode == HvacMode.COOL:
            return run(Rule.NIGHT_HOLD, reason, HvacMode.COOL, target)
        if not s.heating_enabled:
            return Decision(Action.NONE, Rule.NIGHT_HOLD, "Night: heating is yours, leaving it", details=details)
        if i.hvac_mode == HvacMode.HEAT:
            return run(Rule.NIGHT_HOLD, reason, HvacMode.HEAT, low_e + 1)
        return run(Rule.NIGHT_HOLD, reason, HvacMode.HEAT_COOL, round((low_e + high_e) / 2))

    note = " (peak price, low battery: range widened)" if stretched else ""
    cooling_ours = i.owns_ac and i.hvac_mode == HvacMode.COOL

    # 10. Too warm.
    if coasting:
        # Solar has faded (or power is dear): only cool when above the range, just back inside it.
        why = "on battery" if on_battery else "peak price"
        if t > high_e or (cooling_ours and t > high_e - s.hysteresis_c):
            return run(Rule.COOLING, f"Cooling just enough ({why}){note}", HvacMode.COOL, high_e - s.hysteresis_c)
        if cooling_ours:
            return Decision(Action.OFF, Rule.COASTING, f"Coasting ({why}) at {_fmt(t)} °C", details=details)
    elif t > min(target + s.hysteresis_c, high_e) or (cooling_ours and t > target - s.hysteresis_c):
        # Cool to the target and let the AC's thermostat hold it. A run that pre-cooled
        # below the target stops once the house is a degree under it, and drifts back up.
        return run(Rule.COOLING, f"Cooling to comfort{note}", HvacMode.COOL, target)

    # 11. Too cold, heating season only.
    if heat_allowed and (t < low_e or (i.owns_ac and i.hvac_mode == HvacMode.HEAT and t < low_e + s.hysteresis_c)):
        return run(Rule.HEATING, f"Heating to comfort{note}", HvacMode.HEAT, low_e + s.hysteresis_c)

    # 12. Comfortable.
    return stop_if_ours(Rule.COMFORTABLE, f"Comfortable at {_fmt(t)} °C")
