"""Scenario tests for the Smart Climate decision engine.

Each case is a real-world situation; the defaults are a mild day at 23 °C with the
AC off, normal prices and no solar. Regression cases are named after the date
they were seen.
"""

from dataclasses import replace

import pytest

from engine import Action, HvacMode, Inputs, Rule, Settings, decide

BASE = Inputs(
    indoor_c=23.0,
    hvac_mode=HvacMode.OFF,
    import_price=0.30,
    export_price=0.08,
    grid_kw=0.0,
    solar_kw=0.0,
    battery_pct=60,
    forecast_high_c=26.0,
)


HEAT = Settings(heating_enabled=True)


def run(settings=None, **changes):
    return decide(replace(BASE, **changes), settings)


def heat(**changes):
    """Run with heating switched on."""
    return run(HEAT, **changes)


# --- Regressions -------------------------------------------------------------


def test_2026_12_05_paid_to_import_on_a_mild_day_cools_not_heats():
    """15:06: Amber at -28 c/kWh, forecast 25 °C, house cooled to 21.5 °C.

    The automation heated to 25 °C because the room was below the middle of the
    range. Hot vent air on a warm day was uncomfortable.
    """
    d = run(
        import_price=-0.28,
        export_price=-0.10,
        grid_kw=2.0,
        indoor_c=21.5,
        hvac_mode=HvacMode.COOL,
        owns_ac=True,
        forecast_high_c=25.3,
    )
    assert d.action == Action.RUN
    assert d.mode == HvacMode.COOL
    assert d.rule == Rule.PAID_TO_IMPORT


def test_2026_12_05_paid_to_import_at_17_16_cools_not_heats():
    d = run(import_price=-0.058, export_price=-0.05, grid_kw=1.0, indoor_c=21.6, forecast_high_c=25.3)
    assert d.mode == HvacMode.COOL


@pytest.mark.parametrize("forecast", [21, 25, 30, 38, None])
@pytest.mark.parametrize("indoor", [15.0, 18.0, 20.0, 21.0, 22.0])
def test_never_heats_outside_heating_season(forecast, indoor):
    """Whatever the rule, no heating unless the forecast high is 20 °C or below."""
    for scenario in [
        dict(),  # comfort
        dict(import_price=-0.2, export_price=-0.1, grid_kw=1),  # paid to import
        dict(solar_kw=6, grid_kw=-5, battery_pct=98),  # spare solar
        dict(import_price=1.5),  # spike
    ]:
        d = heat(indoor_c=indoor, forecast_high_c=forecast, **scenario)
        assert d.mode != HvacMode.HEAT, (forecast, indoor, scenario, d)


def test_never_heats_when_warm_outside_even_in_heating_season():
    d = heat(indoor_c=18, forecast_high_c=18, outdoor_c=24)
    assert d.mode != HvacMode.HEAT


@pytest.mark.parametrize("indoor", [15.0, 18.0, 20.0])
def test_heating_never_aims_above_middle_of_range(indoor):
    for scenario in [
        dict(),
        dict(import_price=-0.2, export_price=-0.1, grid_kw=1),
        dict(solar_kw=6, grid_kw=-5, battery_pct=98),
    ]:
        d = heat(indoor_c=indoor, forecast_high_c=14, **scenario)
        if d.mode == HvacMode.HEAT:
            assert d.setpoint_c <= 23, (scenario, d)


# --- Paid to import ------------------------------------------------------------


def test_paid_to_import_runs_with_windows_open():
    d = run(import_price=-0.05, export_price=-0.03, grid_kw=1.2, window_open=True, indoor_c=24.5, forecast_high_c=33)
    assert (d.action, d.mode, d.setpoint_c, d.fan) == (Action.RUN, HvacMode.COOL, 21.0, "high")
    assert "windows open" in d.reason


def test_negative_import_but_exporting_at_positive_feed_in_is_not_paid():
    """Extra load would only cut paid exports, so it isn't free."""
    d = run(import_price=-0.02, export_price=0.03, grid_kw=-2.0)
    assert d.rule != Rule.PAID_TO_IMPORT


def test_paid_to_import_heats_to_middle_on_a_cold_day():
    d = heat(import_price=-0.1, export_price=-0.05, grid_kw=1, indoor_c=19, forecast_high_c=14)
    assert (d.mode, d.setpoint_c) == (HvacMode.HEAT, 23.0)


def test_paid_to_import_does_not_cool_on_a_cold_day():
    # Simon, 9 Dec 2026: don't run the AC on cool days, it gets too cold.
    d = heat(import_price=-0.1, export_price=-0.05, grid_kw=1, indoor_c=23.5, forecast_high_c=14)
    assert d.action != Action.RUN


# --- Windows ---------------------------------------------------------------------


def test_window_open_stops_our_run():
    d = run(window_open=True, owns_ac=True, hvac_mode=HvacMode.COOL)
    assert d.action == Action.OFF


def test_window_open_leaves_your_run_alone():
    d = run(window_open=True, owns_ac=False, hvac_mode=HvacMode.COOL)
    assert d.action == Action.NONE


# --- Price spikes --------------------------------------------------------------------


def test_spike_drops_to_fan_only():
    d = run(import_price=1.2, hvac_mode=HvacMode.COOL, owns_ac=True, indoor_c=24)
    assert d.action == Action.FAN_ONLY


def test_spike_flag_alone_counts():
    d = run(price_spike=True, hvac_mode=HvacMode.COOL, indoor_c=24)
    assert d.rule == Rule.PRICE_SPIKE


def test_spike_still_cools_when_far_too_hot():
    d = run(import_price=1.2, indoor_c=28)
    assert (d.action, d.mode, d.setpoint_c) == (Action.RUN, HvacMode.COOL, 26.0)


def test_spike_with_ac_off_holds_off():
    d = run(import_price=1.2, indoor_c=24)
    assert d.action == Action.NONE


# --- Spare solar -----------------------------------------------------------------------


def test_pre_cools_on_hot_day_with_spare_solar():
    d = run(solar_kw=7.5, grid_kw=-5.0, battery_pct=98, forecast_high_c=36, indoor_c=23.5)
    assert (d.rule, d.mode, d.setpoint_c, d.fan) == (Rule.SPARE_SOLAR, HvacMode.COOL, 21.0, "high")


def test_no_pre_cool_when_battery_still_charging():
    d = run(solar_kw=7.5, grid_kw=-5.0, battery_pct=70, forecast_high_c=36, indoor_c=23.5)
    assert d.rule != Rule.SPARE_SOLAR


def test_negative_feed_in_counts_as_spare():
    d = run(solar_kw=5, grid_kw=-1, battery_pct=50, export_price=-0.02, forecast_high_c=33)
    assert d.rule == Rule.SPARE_SOLAR


def test_spare_solar_on_mild_day_does_nothing_when_comfortable():
    d = run(solar_kw=6, grid_kw=-5, battery_pct=98, forecast_high_c=22, indoor_c=21)
    assert d.action == Action.NONE


def test_pre_heats_in_winter_to_middle():
    d = heat(solar_kw=4, grid_kw=-4, battery_pct=95, forecast_high_c=16, indoor_c=20)
    assert (d.mode, d.setpoint_c) == (HvacMode.HEAT, 23.0)


# --- Comfort and hysteresis --------------------------------------------------------------


@pytest.mark.parametrize(
    ("changes", "action", "mode", "setpoint"),
    [
        (dict(indoor_c=25.1), Action.RUN, HvacMode.COOL, 23.0),
        (dict(indoor_c=24.2), Action.RUN, HvacMode.COOL, 23.0),  # a degree over the target
        (dict(indoor_c=24.0), Action.NONE, None, None),
        (dict(indoor_c=22.5, owns_ac=True, hvac_mode=HvacMode.COOL), Action.RUN, HvacMode.COOL, 23.0),
        (dict(indoor_c=21.9, owns_ac=True, hvac_mode=HvacMode.COOL), Action.OFF, None, None),  # pre-cooled
        (dict(indoor_c=20.5, forecast_high_c=15), Action.RUN, HvacMode.HEAT, 22.0),
        (
            dict(indoor_c=21.6, forecast_high_c=15, owns_ac=True, hvac_mode=HvacMode.HEAT),
            Action.RUN,
            HvacMode.HEAT,
            22.0,
        ),
        (dict(indoor_c=22.0, forecast_high_c=15, owns_ac=True, hvac_mode=HvacMode.HEAT), Action.OFF, None, None),
        (dict(indoor_c=20.0, forecast_high_c=31), Action.NONE, None, None),  # cool summer morning
    ],
)
def test_comfort_band(changes, action, mode, setpoint):
    d = heat(**changes)
    assert (d.action, d.mode, d.setpoint_c) == (action, mode, setpoint)


def test_peak_price_with_low_battery_widens_range():
    assert run(import_price=0.45, battery_pct=20, indoor_c=25.5).action == Action.NONE
    d = run(import_price=0.45, battery_pct=20, indoor_c=26.5)
    assert (d.mode, d.setpoint_c) == (HvacMode.COOL, 25.0)  # peak price: coasting, just enough
    assert "widened" in d.reason


def test_no_indoor_temperature_does_nothing():
    assert run(indoor_c=None).action == Action.NONE


# --- Night --------------------------------------------------------------------------------


NIGHT = dict(night=True)


@pytest.mark.parametrize(
    "scenario",
    [
        dict(indoor_c=27),
        dict(import_price=-0.05, export_price=-0.02, grid_kw=1),
        dict(indoor_c=17, forecast_high_c=12),
    ],
)
def test_night_never_starts_the_ac(scenario):
    d = heat(**NIGHT, **scenario)
    assert d.action == Action.NONE
    assert d.rule == Rule.NIGHT_OFF


def test_night_holds_range_while_cooling():
    d = run(**NIGHT, hvac_mode=HvacMode.COOL, indoor_c=23)
    assert (d.rule, d.mode, d.setpoint_c) == (Rule.NIGHT_HOLD, HvacMode.COOL, 21.5)


def test_night_holds_range_while_heating():
    d = heat(**NIGHT, hvac_mode=HvacMode.HEAT, indoor_c=18, forecast_high_c=14)
    assert (d.mode, d.setpoint_c) == (HvacMode.HEAT, 20.0)


@pytest.mark.parametrize("mode", [HvacMode.HEAT, HvacMode.HEAT_COOL])
def test_night_leaves_your_heating_alone_when_heating_is_off(mode):
    d = run(**NIGHT, hvac_mode=mode, indoor_c=18, forecast_high_c=14)
    assert d.action == Action.NONE


def test_night_window_open_stops_our_run():
    d = run(**NIGHT, hvac_mode=HvacMode.COOL, owns_ac=True, window_open=True)
    assert d.action == Action.FAN_ONLY  # still above the night target: compressor off, fan on
    d = run(**NIGHT, hvac_mode=HvacMode.COOL, owns_ac=True, window_open=True, indoor_c=21.5)
    assert d.action == Action.OFF


def test_night_spike_drops_to_fan():
    d = run(**NIGHT, hvac_mode=HvacMode.COOL, import_price=1.0, indoor_c=23)
    assert d.action == Action.FAN_ONLY


def test_night_never_pre_cools():
    d = run(**NIGHT, hvac_mode=HvacMode.COOL, solar_kw=3, grid_kw=-4, battery_pct=99, forecast_high_c=35)
    assert d.rule == Rule.NIGHT_HOLD


# --- Settings ------------------------------------------------------------------------------


def test_custom_settings_are_used():
    s = Settings(day_min_c=22, day_max_c=24)
    d = decide(replace(BASE, indoor_c=24.5), s)
    assert (d.mode, d.setpoint_c) == (HvacMode.COOL, 23.0)


# --- Cooling-first ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "scenario",
    [
        dict(import_price=-0.1, export_price=-0.05, grid_kw=1, indoor_c=24),  # paid to import
        dict(solar_kw=7, grid_kw=-5, battery_pct=98, forecast_high_c=35, indoor_c=24),  # spare solar
    ],
)
def test_cheap_power_cools_to_bottom_of_range(scenario):
    d = run(**scenario)
    assert (d.mode, d.setpoint_c) == (HvacMode.COOL, 21.0), d


@pytest.mark.parametrize("scenario", [dict(indoor_c=26), dict(indoor_c=24, owns_ac=True, hvac_mode=HvacMode.COOL)])
def test_normal_cooling_aims_for_the_target(scenario):
    d = run(**scenario)
    assert (d.mode, d.setpoint_c) == (HvacMode.COOL, 23.0)


def test_night_cooling_aims_for_night_target():
    d = run(night=True, hvac_mode=HvacMode.COOL, indoor_c=25)
    assert d.setpoint_c == 21.5


@pytest.mark.parametrize(("target", "expected"), [(18, 21.0), (30, 25.0), (22.5, 22.5)])
def test_target_is_kept_inside_the_range(target, expected):
    d = decide(replace(BASE, indoor_c=26), Settings(day_target_c=target))
    assert d.setpoint_c == expected


def test_pre_cooled_house_coasts_up_to_the_top_on_battery():
    """After pre-cooling to 21, on battery it only cools again once above 25."""
    assert run(battery_kw=2, indoor_c=24.8).action == Action.NONE
    assert run(battery_kw=2, indoor_c=25.2).setpoint_c == 24.0


@pytest.mark.parametrize("indoor", [12.0, 16.0, 19.0, 20.5])
@pytest.mark.parametrize("forecast", [8, 14, 20])
def test_heating_is_off_by_default(indoor, forecast):
    for scenario in [
        dict(),
        dict(import_price=-0.2, export_price=-0.1, grid_kw=1),
        dict(solar_kw=6, grid_kw=-5, battery_pct=98),
        dict(import_price=1.5),
        dict(owns_ac=True, hvac_mode=HvacMode.HEAT),
    ]:
        d = run(indoor_c=indoor, forecast_high_c=forecast, outdoor_c=10, **scenario)
        assert d.mode != HvacMode.HEAT, (scenario, d)


# --- Evening wind-down -----------------------------------------------------------------------

EVENING = dict(after_off_time=True)


def test_evening_switches_off_our_run():
    d = run(**EVENING, owns_ac=True, hvac_mode=HvacMode.COOL, indoor_c=24)
    assert (d.action, d.rule) == (Action.OFF, Rule.EVENING_OFF)


def test_evening_does_not_start_even_when_warm():
    d = run(**EVENING, indoor_c=27)
    assert (d.action, d.rule) == (Action.NONE, Rule.EVENING_OFF)


def test_evening_leaves_your_run_alone():
    assert run(**EVENING, hvac_mode=HvacMode.COOL, indoor_c=24).action == Action.NONE


def test_evening_still_blasts_when_paid_to_import():
    d = run(**EVENING, import_price=-0.2, export_price=-0.1, grid_kw=1, indoor_c=24)
    assert (d.rule, d.mode, d.setpoint_c, d.fan) == (Rule.PAID_TO_IMPORT, HvacMode.COOL, 21.0, "high")


def test_evening_spike_drops_your_run_to_fan_but_never_starts():
    assert run(**EVENING, import_price=12, hvac_mode=HvacMode.COOL, indoor_c=24).action == Action.FAN_ONLY
    assert run(**EVENING, import_price=12, indoor_c=29).action == Action.NONE


# --- Coasting as solar fades ------------------------------------------------------------------

ON_BATTERY = dict(battery_kw=2.5, solar_kw=0.4)


def test_on_battery_stops_our_run_once_inside_the_range():
    d = run(**ON_BATTERY, owns_ac=True, hvac_mode=HvacMode.COOL, indoor_c=23.5)
    assert (d.action, d.rule) == (Action.OFF, Rule.COASTING)


def test_on_battery_cools_just_enough_when_too_warm():
    d = run(**ON_BATTERY, indoor_c=25.6)
    assert (d.mode, d.setpoint_c) == (HvacMode.COOL, 24.0)
    assert "on battery" in d.reason


def test_on_battery_does_not_start_inside_the_range():
    assert run(**ON_BATTERY, indoor_c=24.8).action == Action.NONE


def test_2026_12_20_precool_hands_over_to_day_max_not_off():
    """20 Dec, 38 °C forecast, Simon's range 18-22 °C: a pre-cool ended at 17:11 with the
    house at 20.3 °C and peak power ahead. Smart Climate switched the AC off to coast; the
    return-air reading reached 22 °C by 17:25 and the AC restarted at 51-55 c/kWh, drawing
    about 2 kW from the grid. On a hot day our run is left on at the top of the range.
    """
    simon = Settings(day_min_c=18, day_max_c=22, day_target_c=20)
    sunday = dict(forecast_high_c=38.3, import_price=0.51, battery_kw=1.5, solar_kw=2.3, outdoor_c=36)
    d = run(simon, **sunday, owns_ac=True, hvac_mode=HvacMode.COOL, indoor_c=20.3)
    assert (d.action, d.rule, d.mode, d.setpoint_c) == (Action.RUN, Rule.COASTING, HvacMode.COOL, 22.0)
    assert d.reason.startswith("Coasting (on battery): holding 22 °C")
    assert d.fan != "high"
    # Still held as it warms to the top of the range; over it, cool just enough as before.
    assert run(simon, **sunday, owns_ac=True, hvac_mode=HvacMode.COOL, indoor_c=22.0).setpoint_c == 22.0
    d = run(simon, **sunday, owns_ac=True, hvac_mode=HvacMode.COOL, indoor_c=22.4)
    assert (d.rule, d.setpoint_c) == (Rule.COOLING, 21.0)
    # Not ours, or not a hot day: unchanged (don't start it; stop our run).
    assert run(simon, **sunday, hvac_mode=HvacMode.OFF, indoor_c=20.3).action == Action.NONE
    mild = {**sunday, "forecast_high_c": 27}
    assert run(simon, **mild, owns_ac=True, hvac_mode=HvacMode.COOL, indoor_c=20.3).action == Action.OFF


def test_charging_battery_is_not_coasting():
    d = run(battery_kw=-3.0, solar_kw=6, owns_ac=True, hvac_mode=HvacMode.COOL, indoor_c=23.5)
    assert (d.rule, d.mode, d.setpoint_c) == (Rule.COOLING, HvacMode.COOL, 23.0)


# --- Forecast-aware pre-cooling ---------------------------------------------------------------

SPIKE_AHEAD = dict(price_ahead_max=11.18, price_ahead_at="19:00")


def test_2026_12_06_pre_cools_on_cheap_power_before_evening_spike():
    """Amber forecast for 6 Dec: ~0 c/kWh 10:00–15:30, then $11–14/kWh from 19:00."""
    d = run(**SPIKE_AHEAD, import_price=0.02, battery_kw=-2.0, solar_kw=6, forecast_high_c=29, indoor_c=23)
    assert (d.rule, d.mode, d.setpoint_c, d.fan) == (Rule.PRE_COOL, HvacMode.COOL, 21.0, "high")
    assert "19:00" in d.reason


def test_pre_cool_on_spare_solar_before_expensive_evening():
    d = run(**SPIKE_AHEAD, solar_kw=7, grid_kw=-5, battery_pct=97, forecast_high_c=27, indoor_c=23)
    assert d.rule == Rule.PRE_COOL


def test_no_pre_cool_on_cheap_grid_when_it_would_drain_the_battery():
    d = run(**SPIKE_AHEAD, import_price=0.05, battery_kw=1.5, forecast_high_c=29, indoor_c=23)
    assert d.rule != Rule.PRE_COOL


def test_no_pre_cool_on_a_mild_day_when_already_cool():
    d = run(**SPIKE_AHEAD, import_price=0.02, forecast_high_c=24, indoor_c=22)
    assert d.action == Action.NONE


def test_no_pre_cool_without_an_expensive_period_ahead():
    d = run(price_ahead_max=0.25, import_price=0.02, forecast_high_c=29, indoor_c=23)
    assert d.rule != Rule.PRE_COOL


def test_never_pre_cools_at_night():
    assert run(**SPIKE_AHEAD, night=True, import_price=0.02, indoor_c=25).action == Action.NONE


# --- Cooler outside ----------------------------------------------------------------------------


def test_cooler_outside_stops_our_run():
    d = run(outdoor_c=17, owns_ac=True, hvac_mode=HvacMode.COOL, indoor_c=24)
    assert (d.action, d.rule) == (Action.OFF, Rule.COOLER_OUTSIDE)


def test_cooler_outside_does_not_start_the_ac():
    assert run(outdoor_c=18, indoor_c=24.5).action == Action.NONE


def test_cooler_outside_still_cools_when_very_hot_inside():
    assert run(outdoor_c=20, indoor_c=27).mode == HvacMode.COOL


def test_cooler_outside_wins_over_spare_solar():
    # With a window open, cooler outside still wins over spare solar.
    d = run(outdoor_c=19, solar_kw=7, grid_kw=-5, battery_pct=98, forecast_high_c=36, indoor_c=24, window_open=True)
    assert d.rule == Rule.WINDOW_OPEN


def test_2026_12_20_cooler_outside_skips_when_windows_closed_in_sun():
    """09:12: sunny morning heading to 27.9 °C, windows closed so AC can run."""
    settings = Settings(day_min_c=18, day_max_c=22, day_target_c=20)
    # Windows closed with strong solar output (>= 1.5 kW): do NOT stop the AC.
    d = run(
        settings,
        indoor_c=21.5,
        outdoor_c=18.0,
        window_open=False,
        solar_kw=2.5,
        forecast_high_c=27.9,
        owns_ac=True,
        hvac_mode=HvacMode.COOL,
        run_minutes=16,
    )
    assert d.rule != Rule.COOLER_OUTSIDE
    # Windows closed on a cloudy/low-solar day (< 1.5 kW): still says open up.
    d = run(
        settings,
        indoor_c=21.5,
        outdoor_c=18.0,
        window_open=False,
        solar_kw=0.4,
        forecast_high_c=27.9,
        owns_ac=True,
        hvac_mode=HvacMode.COOL,
        run_minutes=16,
    )
    assert (d.action, d.rule) == (Action.OFF, Rule.COOLER_OUTSIDE)


def test_2026_12_13_cooler_outside_cools_above_day_max():
    """09:49: 25 °C inside, 21.9 °C outside, windows shut, day max 23 °C, peak price and a low battery.

    "Cooler outside" switched off a run 16 minutes in, and Simon turned the AC straight
    back on. It now only holds off while the house is within the day range (and not in
    sun/hot day with windows closed).
    """
    settings = Settings(day_min_c=19, day_max_c=23, day_target_c=21)
    hot = dict(outdoor_c=21.9, indoor_c=25, import_price=0.39, battery_pct=12, forecast_high_c=33)
    d = run(settings, **hot, owns_ac=True, hvac_mode=HvacMode.COOL, run_minutes=16)
    assert (d.rule, d.mode) == (Rule.COOLING, HvacMode.COOL)
    d = run(settings, **hot)
    assert (d.action, d.mode) == (Action.RUN, HvacMode.COOL)
    # Within the range on a mild/cloudy day it still says open up instead.
    d = run(
        settings,
        **{**hot, "indoor_c": 22.5, "outdoor_c": 18, "forecast_high_c": 22},
        owns_ac=True,
        hvac_mode=HvacMode.COOL,
        run_minutes=16,
    )
    assert (d.action, d.rule) == (Action.OFF, Rule.COOLER_OUTSIDE)


# --- Pre-cooling waits until it's warmer outside than in ------------------------------------

NEGATIVE_FEED_IN = dict(solar_kw=6.3, grid_kw=-0.02, battery_pct=43, export_price=-0.008, forecast_high_c=37)


def test_2026_12_06_no_pre_cool_while_cooler_outside():
    """06:45: feed-in went negative on a 37 °C day, 19.6 °C outside and 20.3 °C in."""
    d = run(**NEGATIVE_FEED_IN, outdoor_c=19.6, indoor_c=20.3)
    assert d.action == Action.NONE


def test_pre_cool_starts_once_warmer_outside():
    d = run(**NEGATIVE_FEED_IN, outdoor_c=24, indoor_c=20.3)
    assert (d.rule, d.mode, d.setpoint_c) == (Rule.SPARE_SOLAR, HvacMode.COOL, 21.0)
    assert d.reason == "Pre-cooling on negative feed-in (-0.8 c/kWh)"


def test_pre_cool_before_expensive_waits_too():
    d = run(
        import_price=0.02, price_ahead_max=1.2, price_ahead_at="18:30", forecast_high_c=33, outdoor_c=22, indoor_c=23
    )
    assert d.rule != Rule.PRE_COOL
    d = run(
        import_price=0.02, price_ahead_max=1.2, price_ahead_at="18:30", forecast_high_c=33, outdoor_c=26, indoor_c=23
    )
    assert d.rule == Rule.PRE_COOL


def test_pre_cool_without_an_outdoor_reading():
    d = run(**NEGATIVE_FEED_IN, indoor_c=22)
    assert d.rule == Rule.SPARE_SOLAR


def test_our_pre_cool_holds_the_target_once_cooler_outside():
    d = run(**NEGATIVE_FEED_IN, outdoor_c=21, indoor_c=22.5, owns_ac=True, hvac_mode=HvacMode.COOL)
    assert (d.rule, d.setpoint_c) == (Rule.COOLING, 23.0)


def test_cooler_outside_does_not_block_heating_on_a_cold_day():
    d = heat(outdoor_c=10, indoor_c=17, forecast_high_c=12)
    assert d.mode == HvacMode.HEAT


# --- Fan speed ----------------------------------------------------------------------------

COOLING_RUN = dict(owns_ac=True, hvac_mode=HvacMode.COOL)


def test_fan_auto_at_the_setpoint():
    d = run(indoor_c=24.2, fan_mode="medium")
    assert (d.setpoint_c, d.fan) == (23.0, "medium")  # 1.2 to go
    d = run(**COOLING_RUN, indoor_c=23.4, run_minutes=40, trend_c_per_h=-0.3)
    assert d.fan == "auto"


def test_fan_high_when_storing_cool():
    d = run(import_price=-0.1, export_price=-0.05, grid_kw=1, indoor_c=24)
    assert d.fan == "high"


def test_runaway_boosts_after_the_ac_has_had_time():
    hot = dict(**COOLING_RUN, indoor_c=25.0, trend_c_per_h=0.4)
    assert run(**hot, run_minutes=5).fan == "medium"  # just started: give it time
    d = run(**hot, run_minutes=20)
    assert d.fan == "focus"
    assert d.details["fan_reason"].startswith("Running away: 2.0 °C")


def test_no_runaway_while_improving():
    d = run(**COOLING_RUN, indoor_c=25.0, trend_c_per_h=-0.8, run_minutes=30)
    assert d.fan == "medium"


def test_no_runaway_on_your_run():
    d = run(hvac_mode=HvacMode.COOL, indoor_c=25.5, trend_c_per_h=0.5, run_minutes=30)
    assert d.fan != "focus"


def test_boost_holds_until_clearly_coming_back():
    boosted = dict(**COOLING_RUN, fan_mode="focus", run_minutes=40)
    assert run(**boosted, indoor_c=24.3, trend_c_per_h=-0.3).fan == "focus"  # 1.3 over, slowly falling
    assert run(**boosted, indoor_c=24.3, trend_c_per_h=-0.6).fan == "medium"  # clearly falling
    assert run(**boosted, indoor_c=23.9, trend_c_per_h=0.0).fan == "medium"  # within 1 °C


def test_night_and_coasting_cap_at_medium_but_runaway_still_boosts():
    night = dict(night=True, hvac_mode=HvacMode.COOL, owns_ac=True)
    assert run(**night, indoor_c=23.5, trend_c_per_h=-0.5, run_minutes=30).fan == "medium"
    assert run(**night, indoor_c=24, trend_c_per_h=0.3, run_minutes=30).fan == "focus"
    coasting = dict(battery_kw=2.0, **COOLING_RUN, run_minutes=30)
    assert run(**coasting, indoor_c=25.4, trend_c_per_h=-0.4).fan == "medium"


def test_pre_cool_running_away_boosts():
    d = run(**NEGATIVE_FEED_IN, outdoor_c=34, indoor_c=22, **COOLING_RUN, trend_c_per_h=0.2, run_minutes=30)
    assert (d.rule, d.setpoint_c, d.fan) == (Rule.SPARE_SOLAR, 21.0, "high")  # 1 °C over: not running away
    d = run(**NEGATIVE_FEED_IN, outdoor_c=34, indoor_c=23, **COOLING_RUN, trend_c_per_h=0.2, run_minutes=30)
    assert d.fan == "focus"


# --- Curtailment ------------------------------------------------------------------------------

CURTAILED = dict(curtailed=True, solar_kw=6.3, battery_pct=88, battery_kw=0.27, export_price=0.01, forecast_high_c=37)


def test_2026_12_06_curtailed_solar_is_free_despite_battery_wobble():
    """11:37: PowerSync curtailing, 6.3 kW solar, AC 3.9 kW, battery wobbling 0.27 kW out."""
    d = run(**CURTAILED, ac_kw=3.9, outdoor_c=34, indoor_c=22, owns_ac=True, hvac_mode=HvacMode.COOL, run_minutes=5)
    assert (d.rule, d.setpoint_c, d.fan) == (Rule.SPARE_SOLAR, 21.0, "high")
    assert d.reason == "Pre-cooling on curtailed solar"
    assert d.details["coasting"] is False


def test_curtailment_overrides_a_big_battery_reading():
    d = run(**{**CURTAILED, "battery_kw": 2.0}, outdoor_c=34, indoor_c=24)
    assert d.rule == Rule.SPARE_SOLAR


def test_small_battery_flows_are_not_coasting():
    d = run(battery_kw=0.4, indoor_c=24.5, owns_ac=True, hvac_mode=HvacMode.COOL)
    assert d.details["coasting"] is False
    assert run(battery_kw=0.6, indoor_c=24.5).details["coasting"] is True


# --- 2026-12-06: short-cycling between pre-cool and coasting -------------------------

HOT_AFTERNOON = dict(forecast_high_c=37, outdoor_c=35, solar_kw=4.9, battery_pct=95)


def test_2026_12_06_battery_exporting_to_grid_is_not_coasting():
    # PowerSync selling battery power: 5.6 kW out of the battery, 9.9 kW to the grid.
    d = run(**HOT_AFTERNOON, battery_kw=5.6, grid_kw=-9.9, import_price=0.176, export_price=0.058, indoor_c=24.2)
    assert d.details["coasting"] is False
    assert d.action == Action.RUN  # 4.3 kW of solar is still going out: spare
    # Battery export alone isn't spare solar
    d = run(**HOT_AFTERNOON, battery_kw=5.6, grid_kw=-6.0, import_price=0.176, export_price=0.058, indoor_c=24.2)
    assert d.details["spare_solar"] is False and d.details["coasting"] is False


def test_battery_supplying_the_house_is_still_coasting():
    d = run(**HOT_AFTERNOON, battery_kw=3.0, grid_kw=-1.0, import_price=0.176, indoor_c=24.2)
    assert d.details["coasting"] is True


def test_2026_12_06_short_run_is_finished_before_stopping():
    # A mild afternoon (on a hot day a coasting run of ours is held on instead, see 20 Dec).
    running = dict(**HOT_AFTERNOON, hvac_mode=HvacMode.COOL, owns_ac=True, battery_kw=3, grid_kw=0.5)
    running["forecast_high_c"] = 27
    d = run(**running, run_minutes=4, indoor_c=23.5, import_price=0.5)
    assert d.rule == Rule.MIN_RUN and d.action == Action.NONE
    assert d.details["wanted"] == "coasting"
    assert run(**running, run_minutes=16, indoor_c=23.5, import_price=0.5).action == Action.OFF
    # Hot day: left on at the top of the range.
    hot = {**running, "forecast_high_c": 37}
    d = run(**hot, run_minutes=16, indoor_c=23.5, import_price=0.5)
    assert (d.action, d.rule, d.setpoint_c) == (Action.RUN, Rule.COASTING, 25.0)


def test_window_and_evening_still_stop_a_short_run():
    running = dict(hvac_mode=HvacMode.COOL, owns_ac=True, run_minutes=3, indoor_c=24)
    assert run(**running, window_open=True).action == Action.FAN_ONLY  # compressor stops; fan as it's warm
    assert run(**running, after_off_time=True).action == Action.OFF


def test_2026_12_06_compressor_rests_before_restarting():
    d = run(**HOT_AFTERNOON, off_minutes=4, indoor_c=24.5, curtailed=True)
    assert d.rule == Rule.MIN_OFF and d.action == Action.NONE
    assert d.details["wanted"] == "spare_solar"  # curtailed
    assert run(**HOT_AFTERNOON, off_minutes=11, indoor_c=24.5, curtailed=True).action == Action.RUN


def test_paid_to_import_acts_on_the_latest_price():
    d = run(import_price=0.05, import_price_now=-0.02, grid_kw=0.5, indoor_c=23)
    assert d.rule == Rule.PAID_TO_IMPORT
    assert run(import_price=-0.01, import_price_now=0.20, grid_kw=0.5, indoor_c=23).rule != Rule.PAID_TO_IMPORT


# --- 0.8.1 regressions (weekly review, 7 Dec) --------------------------------

SIMON = Settings(day_min_c=19, day_max_c=24, day_target_c=21, night_target_c=21)

PRE_COOL_RUN = dict(
    hvac_mode=HvacMode.COOL,
    owns_ac=True,
    run_minutes=40,
    trend_c_per_h=-1.0,
    import_price=0.30,
    export_price=0.02,
    battery_pct=60,
    solar_kw=4.0,
    outdoor_c=33,
    forecast_high_c=33,
    price_ahead_max=0.96,
    price_ahead_at="18:30",
)


def test_2026_12_06_precool_holds_through_curtailment_flicker():
    """16:06: curtailment went Normal at 22.3 °C mid pre-cool; 0.8.0 switched to comfort (21 °C).

    It came back at 16:31, so the setpoint flipped 19 <-> 21 six times in 100 minutes.
    A pre-cool we started now carries on for 15 minutes after the cheap power stops.
    """
    d = run(SIMON, **PRE_COOL_RUN, indoor_c=22.3, curtailed=False, store_cool_minutes_ago=7)
    assert (d.rule, d.mode, d.setpoint_c, d.fan) == (Rule.PRE_COOL, HvacMode.COOL, 19.0, "high")
    assert d.details["held"] is True
    assert d.reason == "Still pre-cooling: cheap power stopped 7 min ago"


def test_precool_hold_ends_after_15_minutes():
    d = run(SIMON, **PRE_COOL_RUN, indoor_c=22.3, curtailed=False, store_cool_minutes_ago=16)
    assert (d.rule, d.setpoint_c) == (Rule.COOLING, 21.0)


def test_precool_hold_only_for_our_own_cooling_run():
    d = run(SIMON, **{**PRE_COOL_RUN, "owns_ac": False}, indoor_c=22.3, store_cool_minutes_ago=5)
    assert d.rule != Rule.PRE_COOL


def test_precool_hold_still_gives_way_to_window_spike_and_evening():
    held = dict(**PRE_COOL_RUN, indoor_c=22.3, store_cool_minutes_ago=5)
    assert run(SIMON, **held, window_open=True).rule == Rule.WINDOW_OPEN
    assert run(SIMON, **{**held, "import_price": 0.9}).rule == Rule.PRICE_SPIKE
    assert run(SIMON, **held, after_off_time=True).rule == Rule.EVENING_OFF


def test_precool_hold_stops_near_the_bottom_of_the_range():
    d = run(SIMON, **PRE_COOL_RUN, indoor_c=19.4, store_cool_minutes_ago=5)
    assert d.rule != Rule.PRE_COOL


def test_2026_12_07_no_paid_cooling_when_already_cold():
    """Plan for 7 Dec: paid to import 11:00–15:00 (-2 to -3 c/kWh) with the house at 15.3 °C.

    Cooling to 19 °C does nothing in a house that's already below it, except run the fan.
    """
    d = run(
        SIMON, import_price=-0.03, export_price=-0.12, grid_kw=0.5, indoor_c=15.3, outdoor_c=17.6, forecast_high_c=18.5
    )
    assert d.rule != Rule.PAID_TO_IMPORT
    assert d.action == Action.NONE


def test_paid_cooling_still_runs_once_above_the_bottom_of_the_range():
    d = run(SIMON, import_price=-0.03, export_price=-0.12, grid_kw=0.5, indoor_c=19.6, outdoor_c=22, forecast_high_c=27)
    assert (d.rule, d.mode, d.setpoint_c) == (Rule.PAID_TO_IMPORT, HvacMode.COOL, 19.0)


def test_paid_heating_still_runs_when_cold_in_heating_season():
    d = run(
        replace(SIMON, heating_enabled=True),
        import_price=-0.03,
        export_price=-0.12,
        grid_kw=0.5,
        indoor_c=15.3,
        outdoor_c=12,
        forecast_high_c=16,
    )
    assert (d.rule, d.mode) == (Rule.PAID_TO_IMPORT, HvacMode.HEAT)


# --- Cool days (Simon, 9 Dec 2026: don't run the AC on cool days, it gets too cold) ---

COOL_DAY_9_DEC = dict(
    indoor_c=21.3,
    outdoor_c=16.7,
    forecast_high_c=18.1,
    solar_kw=5.1,
    battery_pct=97,
    grid_kw=0.0,
)


def test_2026_12_09_paid_to_import_on_a_cool_day_does_not_start_the_ac():
    """10:45: one 5-minute price of -7.1 c started the AC on an 18 °C day, house at 21.3 °C."""
    d = run(SIMON, import_price=0.043, import_price_now=-0.071, export_price=-0.167, **COOL_DAY_9_DEC)
    assert d.action == Action.NONE
    assert d.details["cool_day"]


def test_2026_12_09_cool_day_stops_our_run_instead_of_cooling_to_comfort():
    """10:57: after the paid run, it carried on "Cooling to comfort" at 21.3 °C."""
    d = run(
        SIMON,
        import_price=0.08,
        export_price=-0.03,
        hvac_mode=HvacMode.COOL,
        owns_ac=True,
        run_minutes=30,
        **{**COOL_DAY_9_DEC, "outdoor_c": 19.5},
    )
    assert d.action == Action.OFF


def test_2026_12_09_cool_day_no_spare_solar_pre_cool():
    d = run(SIMON, import_price=0.08, export_price=-0.03, **{**COOL_DAY_9_DEC, "indoor_c": 23, "outdoor_c": 23.5})
    assert d.action == Action.NONE


def test_cool_day_still_cools_a_house_above_the_range():
    d = run(SIMON, import_price=0.08, export_price=-0.03, **{**COOL_DAY_9_DEC, "indoor_c": 25.5, "outdoor_c": 17.5})
    assert (d.action, d.mode, d.setpoint_c) == (Action.RUN, HvacMode.COOL, 23.0)


def test_warm_day_is_not_a_cool_day():
    d = run(SIMON, import_price=-0.05, export_price=-0.1, grid_kw=0.5, indoor_c=22, outdoor_c=25, forecast_high_c=26)
    assert d.rule == Rule.PAID_TO_IMPORT


PAID_RUN_WINDOWS_OPEN = dict(owns_ac=True, hvac_mode=HvacMode.COOL, window_open=True, import_price=0.02)


def test_2026_12_07_paid_run_with_windows_open_keeps_min_run():
    """14:00-15:55: windows open all afternoon, the 5-minute price flickering around zero.

    Being paid started the AC (allowed with windows open), the next positive price
    stopped it as "window open", and it ran 5-10 minute bursts with 10-minute rests.
    A window that was already open when the run started now waits for the minimum run.
    """
    d = run(**PAID_RUN_WINDOWS_OPEN, run_minutes=5, window_open_minutes=180)
    assert (d.action, d.rule) == (Action.NONE, Rule.MIN_RUN)
    d = run(**PAID_RUN_WINDOWS_OPEN, run_minutes=16, window_open_minutes=180)
    assert (d.action, d.rule) == (Action.OFF, Rule.WINDOW_OPEN)


def test_window_opened_during_a_run_still_stops_it_at_once():
    d = run(**PAID_RUN_WINDOWS_OPEN, run_minutes=5, window_open_minutes=2)
    assert (d.action, d.rule) == (Action.OFF, Rule.WINDOW_OPEN)
    d = run(**PAID_RUN_WINDOWS_OPEN, run_minutes=5)
    assert (d.action, d.rule) == (Action.OFF, Rule.WINDOW_OPEN)


# --- Open windows blocking a run (reminder to close up) -----------------------

SUNNY_HOT = dict(indoor_c=24.0, outdoor_c=30.0, forecast_high_c=36.0, solar_kw=6.0, grid_kw=-4.0, battery_pct=95)


def test_window_open_says_what_it_blocks():
    d = run(**{**SUNNY_HOT, "indoor_c": 22.5}, window_open=True)
    assert (d.action, d.rule) == (Action.NONE, Rule.WINDOW_OPEN)
    assert d.details["blocked"]["rule"] == "spare_solar"
    assert d.details["blocked"]["mode"] == "cool"
    assert d.reason.startswith("Window open, holding off: Pre-cooling on spare solar")


def test_window_blocking_a_cool_runs_the_fan_when_above_target():
    """Simon, 15 Dec: if windows stop a planned cool, at least run the fan (above the target)."""
    d = run(**SUNNY_HOT, window_open=True)  # 24 °C, target 23
    assert (d.action, d.rule) == (Action.FAN_ONLY, Rule.WINDOW_OPEN)
    assert d.reason.startswith("Window open, fan only: Pre-cooling on spare solar")
    assert d.details["blocked"]["rule"] == "spare_solar"


def test_window_fan_leaves_someone_elses_heating_alone():
    d = run(**SUNNY_HOT, window_open=True, hvac_mode=HvacMode.HEAT)
    assert d.action == Action.NONE


def test_window_open_stopping_our_run_says_what_it_blocks():
    d = run(**SUNNY_HOT, window_open=True, owns_ac=True, hvac_mode=HvacMode.COOL, run_minutes=30)
    assert (d.action, d.rule) == (Action.FAN_ONLY, Rule.WINDOW_OPEN)
    assert d.details["blocked"]["rule"] == "spare_solar"


@pytest.mark.parametrize(
    "changes",
    [
        dict(indoor_c=23.0, outdoor_c=15.0),  # cooler outside: an open window is the right call
        dict(indoor_c=22.0, solar_kw=0.0, grid_kw=0.5, battery_pct=60),  # comfortable, nothing planned
        dict(hvac_mode=HvacMode.COOL),  # someone else is cooling: not ours to block
        dict(night=True),  # night with the AC off: never starts it anyway
    ],
)
def test_window_open_blocks_nothing_when_no_run_is_wanted(changes):
    d = run(**{**SUNNY_HOT, **changes}, window_open=True)
    assert d.rule == Rule.WINDOW_OPEN or d.rule == Rule.NIGHT_OFF
    assert "blocked" not in d.details


def test_window_shut_has_no_block():
    d = run(**SUNNY_HOT)
    assert d.rule == Rule.SPARE_SOLAR
    assert "blocked" not in d.details
