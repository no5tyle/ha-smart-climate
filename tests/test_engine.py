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


def test_paid_to_import_cools_on_a_cold_day_when_already_warm():
    d = heat(import_price=-0.1, export_price=-0.05, grid_kw=1, indoor_c=23.5, forecast_high_c=14)
    assert d.mode == HvacMode.COOL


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
        (dict(indoor_c=25.1), Action.RUN, HvacMode.COOL, 21.0),
        (dict(indoor_c=24.5, owns_ac=True, hvac_mode=HvacMode.COOL), Action.RUN, HvacMode.COOL, 21.0),
        (dict(indoor_c=21.4, owns_ac=True, hvac_mode=HvacMode.COOL), Action.RUN, HvacMode.COOL, 21.0),
        (dict(indoor_c=21.0, owns_ac=True, hvac_mode=HvacMode.COOL), Action.OFF, None, None),
        (dict(indoor_c=24.5), Action.NONE, None, None),  # not ours, inside range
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
    assert (d.mode, d.setpoint_c) == (HvacMode.COOL, 21.0)  # widening delays the start, not the target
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
    assert (d.rule, d.mode, d.setpoint_c) == (Rule.NIGHT_HOLD, HvacMode.COOL, 19.0)


def test_night_holds_range_while_heating():
    d = heat(**NIGHT, hvac_mode=HvacMode.HEAT, indoor_c=18, forecast_high_c=14)
    assert (d.mode, d.setpoint_c) == (HvacMode.HEAT, 20.0)


@pytest.mark.parametrize("mode", [HvacMode.HEAT, HvacMode.HEAT_COOL])
def test_night_leaves_your_heating_alone_when_heating_is_off(mode):
    d = run(**NIGHT, hvac_mode=mode, indoor_c=18, forecast_high_c=14)
    assert d.action == Action.NONE


def test_night_window_open_stops_our_run():
    d = run(**NIGHT, hvac_mode=HvacMode.COOL, owns_ac=True, window_open=True)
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
    assert (d.mode, d.setpoint_c) == (HvacMode.COOL, 22.0)


# --- Cooling-first ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "scenario",
    [
        dict(indoor_c=26),  # too warm
        dict(indoor_c=24, owns_ac=True, hvac_mode=HvacMode.COOL),  # still cooling down
        dict(import_price=-0.1, export_price=-0.05, grid_kw=1, indoor_c=24),  # paid to import
        dict(solar_kw=7, grid_kw=-5, battery_pct=98, forecast_high_c=35, indoor_c=24),  # spare solar
        dict(import_price=0.45, battery_pct=20, indoor_c=26.5),  # widened range
    ],
)
def test_cooling_always_aims_for_bottom_of_range(scenario):
    d = run(**scenario)
    assert (d.mode, d.setpoint_c) == (HvacMode.COOL, 21.0), d


def test_night_cooling_aims_for_bottom_of_night_range():
    d = run(night=True, hvac_mode=HvacMode.COOL, indoor_c=25)
    assert d.setpoint_c == 19.0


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
