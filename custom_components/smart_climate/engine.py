"""Smart Climate decision engine.

Pure Python with no Home Assistant imports, so the rules can be unit tested in
isolation. The Home Assistant layer gathers `Inputs` from entities, keeps the
`Settings` (comfort ranges and thresholds) and applies the returned `Decision`.

Rules are evaluated in priority order; the first that applies wins:

1. Missing indoor temperature            -> do nothing.
2. Night and the AC is off              -> leave it off (never start it at night).
3. Paid to import                        -> run hard: cool to the bottom of the range,
                                            or (heating, if enabled) heat to the middle.
                                            No cooling on a cool day.
                                            Allowed with windows open and in the evening.
4. A window is open                      -> switch off what we started, and say what
                                            the window is stopping (for a reminder to
                                            close it). A blocked cooling run with the
                                            house above the target runs fan only.
5. Price spike                           -> fan only, unless far outside the range.
6. After the evening off time            -> switch off what we started; don't start.
7. Cheap power (spare solar, or cheap grid without draining the battery),
   once it's warmer outside than in,
   not on a cool day                     -> pre-cool to the bottom of the range, sooner
                                            when the price forecast shows an expensive
                                            period coming (or pre-heat, if enabled).
8. Cooler outside than in, house not
   above the day maximum                -> switch off what we started: open up instead.
9. Night and the AC is cooling           -> cool to the night target.
10. Too warm (1 °C above the target)     -> cool to the target and hold it.
                                            Coasting (on battery or at peak price)
                                            or a cool day (forecast high below 24 °C):
                                            only cool when above the range, just back
                                            inside it, then stop. On a hot day
                                            a run of ours coasting is left on at
                                            the top of the range instead of off.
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
    MIN_RUN = "min_run"  # wants the AC off, but the run is too short to stop yet
    MIN_OFF = "min_off"  # wants the AC on, but the compressor is still resting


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
    cool_day_c: float = 24.0  # forecast high below this is a cool day: cool only above the range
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
    min_run_minutes: float = 15.0  # once started, run at least this long (protects the compressor)
    min_off_minutes: float = 10.0  # once stopped, rest at least this long
    precool_hold_minutes: float = 15.0  # keep a pre-cool going this long after cheap power stops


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
    off_minutes: float | None = None  # how long the compressor has been off (None: long enough / unknown)
    import_price_now: float | None = None  # the latest 5-minute price; import_price is smoothed
    store_cool_minutes_ago: float | None = None  # since our run last stored cool on cheap power (None: not lately)
    window_open_minutes: float | None = None  # how long a window has been open (None: shut or unknown)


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
    d = _min_times(inputs, s, _decide(inputs, s))
    if d.action != Action.RUN or d.mode not in (HvacMode.COOL, HvacMode.HEAT, HvacMode.HEAT_COOL):
        return d
    fan, why = choose_fan(inputs, s, d)
    return replace(d, fan=fan, details={**d.details, "fan_reason": why})


# Rules allowed to stop a run early: an open window, the evening off time and price spikes.
STOP_EARLY_RULES = {Rule.WINDOW_OPEN, Rule.EVENING_OFF, Rule.PRICE_SPIKE, Rule.NO_TEMPERATURE}


def _window_open_before_run(i: Inputs, d: Decision) -> bool:
    """The window was already open when our run started (a paid run allowed with windows open).

    Only a window opened during the run cuts it short; otherwise the run gets its minimum
    time, so a price flickering around zero can't start and stop it every 5 minutes.
    """
    return (
        d.rule == Rule.WINDOW_OPEN
        and i.window_open_minutes is not None
        and i.run_minutes is not None
        and i.window_open_minutes > i.run_minutes
    )


def _min_times(i: Inputs, s: Settings, d: Decision) -> Decision:
    """Stop the AC short-cycling: a run lasts a minimum time, and so does a rest."""
    running = i.hvac_mode not in (HvacMode.OFF, HvacMode.FAN_ONLY)
    stopping = d.action in (Action.OFF, Action.FAN_ONLY)
    if (
        stopping
        and running
        and i.owns_ac
        and i.run_minutes is not None
        and i.run_minutes < s.min_run_minutes
        and (d.rule not in STOP_EARLY_RULES or _window_open_before_run(i, d))
    ):
        reason = f"Finishing a minimum run ({i.run_minutes:.0f} of {s.min_run_minutes:g} min), then: {d.reason}"
        return Decision(Action.NONE, Rule.MIN_RUN, reason, details={**d.details, "wanted": d.rule.value})
    starting = d.action == Action.RUN and d.mode not in (None, HvacMode.FAN_ONLY) and not running
    if starting and i.off_minutes is not None and i.off_minutes < s.min_off_minutes:
        reason = f"Resting the compressor ({i.off_minutes:.0f} of {s.min_off_minutes:g} min), then: {d.reason}"
        return Decision(Action.NONE, Rule.MIN_OFF, reason, details={**d.details, "wanted": d.rule.value})
    return d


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


def window_blocks(i: Inputs, s: Settings) -> dict | None:
    """What Smart Climate would run if the windows were shut, or None if nothing.

    Only a cooling or heating run counts. When outside is cooler, or the house is
    comfortable, an open window isn't in the way, so there's nothing to ask for.
    A run someone else has going isn't blocked: Smart Climate leaves it alone.
    """
    if not i.window_open:
        return None
    alt = _decide(replace(i, window_open=False), s)
    if alt.action != Action.RUN or alt.mode not in (HvacMode.COOL, HvacMode.HEAT, HvacMode.HEAT_COOL):
        return None
    if i.hvac_mode == alt.mode and not i.owns_ac:
        return None
    return {"rule": alt.rule.value, "reason": alt.reason, "mode": alt.mode.value, "setpoint_c": alt.setpoint_c}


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
    # Cool day: no cheap-power or paid cooling (it only makes the house cold), and comfort
    # cooling only once the house is above the range.
    cool_day = i.forecast_high_c is not None and i.forecast_high_c < s.cool_day_c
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
    # Battery power sold to the grid isn't spare solar: only count what the panels export.
    solar_export_kw = exporting_kw - max(i.battery_kw, 0.0)
    spare = i.curtailed or (
        i.solar_kw > s.min_solar_kw
        and ((solar_export_kw >= s.surplus_kw and (i.battery_pct or 0) >= s.battery_full_pct) or i.export_price < 0)
    )
    # Only battery power the house itself uses counts: discharge that goes out to the grid
    # (e.g. PowerSync selling at a good price) isn't drained any further by running the AC.
    battery_to_house_kw = i.battery_kw - max(exporting_kw, 0.0)
    on_battery = not i.curtailed and battery_to_house_kw >= s.coast_battery_kw
    cheap = spare or (i.import_price <= s.cheap_price and not on_battery)
    expensive_ahead = i.price_ahead_max is not None and i.price_ahead_max >= s.peak_price
    coasting = not cheap and (on_battery or i.import_price >= s.peak_price)
    details = {
        "range": [low, high],
        "target": target,
        "effective_range": [low_e, high_e],
        "heat_allowed": heat_allowed,
        "hot_day": hot_day,
        "cool_day": cool_day,
        "stretched": stretched,
        "spare_solar": spare,
        "cheap": cheap,
        "coasting": coasting,
        "expensive_ahead": expensive_ahead,
    }

    cooling_ours_now = i.owns_ac and i.hvac_mode == HvacMode.COOL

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
    # Being paid is acted on straight away (the latest 5-minute price); everything
    # else uses the smoothed price so a jumpy market doesn't flip decisions.
    paid = i.import_price if i.import_price_now is None else i.import_price_now
    # Not when the house is already at or below the bottom of the range: in cool mode the
    # AC has nothing to do, and it would only run its fan.
    if paid < 0 and (i.grid_kw > 0.05 or i.export_price <= 0) and (wants_heat or (t > low and not cool_day)):
        price = f"{_fmt(round(paid * 100, 1))} c/kWh"
        suffix = ", windows open" if i.window_open else ""
        if wants_heat:
            return run(Rule.PAID_TO_IMPORT, f"Paid to use power ({price}){suffix}", HvacMode.HEAT, mid, "high")
        return run(Rule.PAID_TO_IMPORT, f"Paid to use power ({price}){suffix}", HvacMode.COOL, low, "high")

    # 4. Windows open: don't waste energy, but only stop what we started.
    #    Note what the window is stopping, so the HA layer can ask for the windows shut.
    #    If that's a cooling run and the house is above the target, at least move the air:
    #    fan only, until the windows shut or the run is no longer wanted.
    if i.window_open:
        blocked = window_blocks(i, s)
        if blocked and blocked["mode"] == HvacMode.COOL and t > target and (i.owns_ac or not running):
            d = Decision(
                Action.FAN_ONLY, Rule.WINDOW_OPEN, f"Window open, fan only: {blocked['reason']}", details=details
            )
        else:
            reason = f"Window open, holding off: {blocked['reason']}" if blocked else "Window open"
            d = stop_if_ours(Rule.WINDOW_OPEN, reason)
        if blocked:
            d.details["blocked"] = blocked
        return d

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
    # A pre-cool we started carries on for a while after the cheap power stops, so
    # curtailment or a negative feed-in that flickers on and off doesn't flip the
    # setpoint between pre-cooling and comfort every few minutes.
    if (
        not cheap
        and not i.night
        and not cool_day
        and warming
        and cooling_ours_now
        and i.store_cool_minutes_ago is not None
        and i.store_cool_minutes_ago < s.precool_hold_minutes
        and t > low + 0.5
    ):
        return Decision(
            Action.RUN,
            Rule.PRE_COOL,
            f"Still pre-cooling: cheap power stopped {i.store_cool_minutes_ago:.0f} min ago",
            HvacMode.COOL,
            float(low),
            "high",
            {**details, "held": True},
        )
    if cheap and not i.night:
        if i.curtailed:
            source = "curtailed solar"
        elif spare and i.export_price < 0:
            source = f"negative feed-in ({_fmt(round(i.export_price * 100, 1))} c/kWh)"
        elif spare:
            source = f"spare solar ({_fmt(round(exporting_kw, 1))} kW export)"
        else:
            source = f"cheap power ({_fmt(round(i.import_price * 100, 1))} c/kWh)"
        if not warming or cool_day:
            pass  # no storing cool on a cool day, or before it's warmer outside; pre-heating is unaffected
        elif expensive_ahead and (hot_day or t >= mid) and t > low + 0.5:
            ahead = f"{_fmt(round(i.price_ahead_max * 100))} c/kWh" + (
                f" at {i.price_ahead_at}" if i.price_ahead_at else ""
            )
            return run(Rule.PRE_COOL, f"Pre-cooling on {source} before {ahead}", HvacMode.COOL, low, "high")
        elif spare and (hot_day or t >= mid + 1):
            return run(Rule.SPARE_SOLAR, f"Pre-cooling on {source}", HvacMode.COOL, low, "high")
        if spare and heat_allowed and t <= mid - 1:
            return run(Rule.SPARE_SOLAR, f"Pre-heating on {source}", HvacMode.HEAT, mid, "high")

    # 8. Cooler outside than in, house neither cold nor above the day maximum: open up
    #    instead of running the AC. Above the maximum, cool as usual.
    #    When windows are closed and the sun is heating the house (strong solar
    #    output >= 1.5 kW), don't shut the AC off and fight the user.
    solar_heating_closed = (not i.window_open) and i.solar_kw >= 1.5
    if (
        i.outdoor_c is not None
        and i.outdoor_c <= t - s.cooler_outside_c
        and low < t <= high
        and not solar_heating_closed
    ):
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
    if coasting or cool_day:
        # Solar has faded, power is dear, or it's a cool day: only cool when above the range,
        # just back inside it.
        why = "on battery" if on_battery else "peak price" if coasting else "cool day"
        # On a hot day, a run of ours that power has become dear for (often a pre-cool
        # ending) is left on at the top of the range rather than switched off: the AC's
        # thermostat idles the compressor, and it doesn't stop only to restart at full
        # power a quarter of an hour later (20 Dec: off at 17:11, back on at 17:26 at peak).
        if coasting and hot_day and cooling_ours and t <= high_e:
            return run(Rule.COASTING, f"Coasting ({why}): holding {_fmt(high_e)} °C{note}", HvacMode.COOL, high_e)
        if t > high_e or (cooling_ours and t > high_e - s.hysteresis_c):
            return run(Rule.COOLING, f"Cooling just enough ({why}){note}", HvacMode.COOL, high_e - s.hysteresis_c)
        if cooling_ours:
            reason = f"Coasting ({why}) at {_fmt(t)} °C" if coasting else f"Cool day: not cooling at {_fmt(t)} °C"
            return Decision(Action.OFF, Rule.COASTING, reason, details=details)
    elif t > min(target + s.hysteresis_c, high_e) or (cooling_ours and t > target - s.hysteresis_c):
        # Cool to the target and let the AC's thermostat hold it. A run that pre-cooled
        # below the target stops once the house is a degree under it, and drifts back up.
        return run(Rule.COOLING, f"Cooling to comfort{note}", HvacMode.COOL, target)

    # 11. Too cold, heating season only.
    if heat_allowed and (t < low_e or (i.owns_ac and i.hvac_mode == HvacMode.HEAT and t < low_e + s.hysteresis_c)):
        return run(Rule.HEATING, f"Heating to comfort{note}", HvacMode.HEAT, low_e + s.hysteresis_c)

    # 12. Comfortable.
    return stop_if_ours(Rule.COMFORTABLE, f"Comfortable at {_fmt(t)} °C")
