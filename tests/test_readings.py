"""Tests for reading Home Assistant states in mixed units."""

from datetime import UTC, datetime

import pytest

from readings import (
    forecast_high_for_today,
    is_on,
    power_kw,
    price_ahead,
    price_per_kwh,
    temperature_c,
    to_float,
    wind_kmh,
)


@pytest.mark.parametrize("state", ["unavailable", "unknown", None, "", "abc", "None"])
def test_unusable_states_are_none(state):
    assert to_float(state) is None


@pytest.mark.parametrize(
    ("state", "unit", "invert", "expected"),
    [
        ("0.418", "kW", False, 0.418),
        ("1500", "W", False, 1.5),
        ("-2500", "W", False, -2.5),
        ("2", "kW", True, -2.0),
        ("3", None, False, 3.0),
    ],
)
def test_power(state, unit, invert, expected):
    assert power_kw(state, unit, invert) == pytest.approx(expected)


@pytest.mark.parametrize(
    ("state", "unit", "expected"),
    [
        ("0.4346775", "$/kWh", 0.4346775),
        ("0.3175", "AUD/kWh", 0.3175),
        ("43.5", "c/kWh", 0.435),
        ("-28", "c/kWh", -0.28),
        ("120", "$/MWh", 0.12),
    ],
)
def test_price(state, unit, expected):
    assert price_per_kwh(state, unit) == pytest.approx(expected)


def test_temperature_fahrenheit():
    assert temperature_c("77", "°F") == 25.0
    assert temperature_c("21.8", "°C") == 21.8


@pytest.mark.parametrize(("state", "expected"), [("on", True), ("open", True), ("off", False), ("unavailable", False)])
def test_is_on(state, expected):
    assert is_on(state) is expected


def test_forecast_picks_today_not_yesterday():
    """2026-12-05 00:12: the first daily entry was still yesterday's 16.8 °C."""
    forecasts = [
        {"datetime": "2026-12-04T01:30:00+00:00", "local_date": "2026-12-04", "temperature": 16.8},
        {"datetime": "2026-12-05T01:30:00+00:00", "local_date": "2026-12-05", "temperature": 25.3},
    ]
    assert forecast_high_for_today(forecasts, "2026-12-05") == 25.3


def test_forecast_falls_back_to_first_entry():
    assert (
        forecast_high_for_today([{"datetime": "2026-12-06T01:30:00+00:00", "temperature": 36.6}], "2026-12-05") == 36.6
    )


def test_forecast_empty():
    assert forecast_high_for_today([], "2026-12-05") is None


AMBER = [
    {"per_kwh": 0.02, "start_time": "2026-12-06T05:00:01+00:00"},
    {"per_kwh": 0.93, "start_time": "2026-12-06T08:00:01+00:00"},
    {"per_kwh": 11.18, "start_time": "2026-12-06T08:30:01+00:00"},
    {"per_kwh": 14.38, "start_time": "2026-12-06T09:00:01+00:00"},
    {"per_kwh": "bad", "start_time": "2026-12-06T06:00:01+00:00"},
    {"per_kwh": 0.5, "start_time": "not a date"},
]
NOW = datetime(2026, 12, 6, 6, 30, tzinfo=UTC)  # 17:00 in Adelaide


def test_price_ahead_finds_the_highest_price_in_the_window():
    price, at = price_ahead(AMBER, NOW, 3)
    assert price == 14.38
    assert at == datetime(2026, 12, 6, 9, 0, 1, tzinfo=UTC)


def test_price_ahead_respects_the_window():
    assert price_ahead(AMBER, NOW, 2.5)[0] == 11.18
    assert price_ahead(AMBER, NOW, 2)[0] == 0.93
    assert price_ahead(AMBER, NOW, 1) == (None, None)


def test_price_ahead_ignores_the_past_and_empty_lists():
    assert price_ahead(AMBER, datetime(2026, 12, 6, 10, tzinfo=UTC), 3) == (None, None)
    assert price_ahead([], NOW, 3) == (None, None)
    assert price_ahead([{"price": 0.4, "start": "2026-12-06T07:00:00+00:00"}], NOW, 3)[0] == 0.4


def test_trend_per_hour():
    from readings import trend_per_hour

    now = 10_000.0
    rising = [(now - 900, 24.0), (now - 600, 24.1), (now - 300, 24.2), (now, 24.3)]
    assert trend_per_hour(rising, now, 15) == 1.2
    assert trend_per_hour(rising[:2], now, 15) is None  # too few
    assert trend_per_hour([(now - 120, 24.0), (now - 60, 24.0), (now, 24.1)], now, 15) is None  # too short
    assert trend_per_hour([(now - 3000, 30.0), *rising], now, 15) == 1.2  # old samples ignored


@pytest.mark.parametrize(
    ("state", "attrs", "expected"),
    [
        ("Active", {"control_state": "curtailed"}, True),
        ("Active", {}, True),
        ("Pending", {}, False),
        ("Normal", {"control_state": "normal"}, False),
        ("on", None, True),
        ("off", None, False),
        ("unavailable", None, False),
    ],
)
def test_is_curtailed(state, attrs, expected):
    from readings import is_curtailed

    assert is_curtailed(state, attrs) is expected


def test_time_weighted_mean_holds_each_sample():
    from readings import time_weighted_mean

    # 0.53 for 5 min, then 0.17 for 25 min -> (0.53*5 + 0.17*25) / 30
    samples = [(0, 0.53), (300, 0.17)]
    assert time_weighted_mean(samples, 1800, 30) == pytest.approx((0.53 * 5 + 0.17 * 25) / 30)
    # an older sample counts from the window start
    assert time_weighted_mean([(-600, 1.0), (900, 0.0)], 1800, 30) == pytest.approx(0.5)
    assert time_weighted_mean([], 100, 30) is None
    assert time_weighted_mean([(100, 0.4)], 100, 30) == 0.4


def test_debounce_needs_the_new_value_to_hold():
    from readings import Debounce

    d = Debounce(180)
    assert d.update(False, 0) is False
    assert d.update(True, 10) is False and d.waiting
    assert d.update(False, 60) is False and not d.waiting  # flicker ignored
    assert d.update(True, 100) is False
    assert d.update(True, 290) is True and not d.waiting


def test_2026_12_06_stale_ac_meter_ignored():
    """The Shelly EM dropped off Wi-Fi at 16:15 and kept reading 3.39 kW all night."""
    from datetime import datetime, timedelta

    from readings import is_stale

    now = datetime(2026, 12, 7, 7, 30, tzinfo=UTC)
    assert is_stale(now - timedelta(hours=15), now, 30)
    assert is_stale(None, now, 30)
    assert not is_stale(now - timedelta(minutes=2), now, 30)


@pytest.mark.parametrize(
    ("value", "unit", "expected"),
    [(8.6, "km/h", 8.6), (5, "m/s", 18.0), ("10", "mph", 16.1), (10, None, 10.0), (None, "km/h", None)],
)
def test_wind_kmh(value, unit, expected):
    assert wind_kmh(value, unit) == expected
