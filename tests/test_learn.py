"""Tests for the house model."""

import math
import random

from learn import (
    STEP_S,
    HouseModel,
    fit,
    fit_open,
    open_window_samples,
    predict,
    resample,
    typical_draw,
    warmup_samples,
)

HOUR = 3600


def synthetic_day(loss=0.15, sun=0.25, offset=0.1, days=3, noise=0.0, ac_hours=(), seed=1):
    """A house that obeys the model, with a sine outdoor day and a sun bump."""
    rnd = random.Random(seed)
    n = int(days * 24 * HOUR / STEP_S)
    inside, outside, solar, ac_off = [], [], [], []
    t_in = 22.0
    for k in range(n):
        hour = (k * STEP_S / HOUR) % 24
        t_out = 22 + 10 * math.sin((hour - 9) / 24 * 2 * math.pi)
        s = max(0.0, 9 * math.sin((hour - 6) / 12 * math.pi)) if 6 <= hour <= 18 else 0.0
        running = any(a <= hour < b for a, b in ac_hours)
        inside.append(round(t_in + rnd.gauss(0, noise), 2))
        outside.append(t_out)
        solar.append(s)
        ac_off.append(not running)
        rate = loss * (t_out - t_in) + sun * s + offset
        if running:
            rate -= 3.0
        t_in += rate * STEP_S / HOUR
    return inside, outside, solar, ac_off


def test_recovers_known_coefficients():
    inside, outside, solar, ac_off = synthetic_day()
    model = fit(warmup_samples(inside, outside, solar, ac_off), days=3)
    assert model is not None and model.reliable
    assert abs(model.loss_per_h - 0.15) < 0.02
    assert abs(model.sun_per_h - 0.25) < 0.03
    assert abs(model.offset_per_h - 0.1) < 0.1
    assert model.r2 > 0.95


def test_noisy_data_still_fits():
    inside, outside, solar, ac_off = synthetic_day(noise=0.05, days=7)
    model = fit(warmup_samples(inside, outside, solar, ac_off))
    assert model.reliable
    assert abs(model.loss_per_h - 0.15) < 0.05


def test_ac_runs_and_the_settling_time_are_excluded():
    inside, outside, solar, ac_off = synthetic_day(ac_hours=[(12, 16)])
    samples = warmup_samples(inside, outside, solar, ac_off)
    model = fit(samples)
    assert abs(model.loss_per_h - 0.15) < 0.02  # the AC's −3 °C/h didn't leak in
    every = warmup_samples(inside, outside, solar, [True] * len(ac_off))
    assert len(samples) < len(every)


def test_open_windows_are_excluded():
    inside, outside, solar, ac_off = synthetic_day(days=1)
    windows = [i % 8 == 0 for i in range(len(inside))]
    assert len(warmup_samples(inside, outside, solar, ac_off, windows)) < len(
        warmup_samples(inside, outside, solar, ac_off)
    )


def test_too_little_data():
    inside, outside, solar, ac_off = synthetic_day(days=0.2)
    assert fit(warmup_samples(inside, outside, solar, ac_off)) is None


def test_no_sun_data_fits_loss_and_offset():
    inside, outside, _, ac_off = synthetic_day(sun=0.0)
    model = fit(warmup_samples(inside, outside, [None] * len(inside), ac_off))
    assert model.sun_per_h == 0.0
    assert abs(model.loss_per_h - 0.15) < 0.02


def test_resample_forward_fills():
    points = [(100.0, 1), (1000.0, 2), (2000.0, 3)]
    assert resample(points, 0, 2700, 900) == [None, 1, 2, 3]


def test_typical_draw():
    power = [0.1, 3.8, 3.9, 4.0, 2.0, 3.7, 3.9, 3.8, 3.9, None, 4.1]
    cooling = [True] * len(power)
    assert typical_draw(power, cooling) == 3.9
    assert typical_draw(power[:4], cooling[:4]) is None


MODEL = HouseModel(loss_per_h=0.15, sun_per_h=0.2, offset_per_h=0.0, samples=100, r2=0.8, rmse=0.2, days=14)


def test_predict_drift_and_limits():
    hot = predict(MODEL, 21.0, 0, 4 * HOUR, lambda t: 35.0, lambda t: 5.0)
    assert hot[-1][1] > 26  # 0.15×14 + 1.0 ≈ 3 °C/h at first
    held = predict(MODEL, 21.0, 0, 4 * HOUR, lambda t: 35.0, lambda t: 5.0, limit_at=lambda t: (None, 24.0))
    assert max(v for _, v in held) <= 24.0
    cooled = predict(MODEL, 25.0, 0, 3 * HOUR, lambda t: 35.0, lambda t: 5.0, limit_at=lambda t: (19.0, None))
    assert cooled[-1][1] < 22  # pulled down despite the heat


def test_model_round_trip():
    data = MODEL.as_dict()
    assert data["reliable"] is True
    assert HouseModel.from_dict(data) == MODEL
    assert HouseModel.from_dict({"loss_per_h": 1}) is None


def test_missing_sun_is_skipped_when_required():
    inside, outside, solar, ac_off = synthetic_day(days=2)
    capped = [None if 10 <= (k * STEP_S / HOUR) % 24 < 14 else s for k, s in enumerate(solar)]
    all_spans = warmup_samples(inside, outside, capped, ac_off)
    skipped = warmup_samples(inside, outside, capped, ac_off, require_sun=True)
    assert len(skipped) < len(all_spans)
    model = fit(skipped)
    assert abs(model.sun_per_h - 0.25) < 0.03  # not dragged down by "no sun" at midday


def windowed_days(loss=0.15, sun=0.25, offset=0.1, open_loss=0.3, open_wind=0.02, days=6, wind_varies=True, seed=2):
    """A house whose windows are open 08:00-14:00 on alternate days, with a breeze that changes by day."""
    rnd = random.Random(seed)
    n = int(days * 24 * HOUR / STEP_S)
    inside, outside, solar, ac_off, windows, wind = [], [], [], [], [], []
    t_in = 22.0
    for k in range(n):
        day, hour = divmod(k * STEP_S / HOUR, 24)
        t_out = 22 + 10 * math.sin((hour - 9) / 24 * 2 * math.pi)
        s = max(0.0, 9 * math.sin((hour - 6) / 12 * math.pi)) if 6 <= hour <= 18 else 0.0
        is_open = int(day) % 2 == 0 and 8 <= hour < 14
        w = (5 + 25 * rnd.random()) if wind_varies else 10.0
        inside.append(round(t_in, 3))
        outside.append(t_out)
        solar.append(s)
        ac_off.append(True)
        windows.append(is_open)
        wind.append(w)
        k_loss = loss + (open_loss + open_wind * w if is_open else 0.0)
        t_in += (k_loss * (t_out - t_in) + sun * s + offset) * STEP_S / HOUR
    return inside, outside, solar, ac_off, windows, wind


def test_learns_open_window_and_wind_terms():
    inside, outside, solar, ac_off, windows, wind = windowed_days(days=10)
    model = fit(warmup_samples(inside, outside, solar, ac_off, windows), days=10)
    assert model.reliable and abs(model.loss_per_h - 0.15) < 0.02
    fit_open(model, open_window_samples(inside, outside, solar, ac_off, windows, wind))
    assert model.open_samples >= 24
    assert model.open_reliable, model
    # Wind holds within a 15-minute step here but the span averages two, so allow some slack.
    assert abs(model.open_loss_per_h - 0.3) < 0.1
    assert abs(model.open_wind_per_h - 0.02) < 0.006


def test_open_windows_without_wind_data_learn_a_flat_extra_loss():
    inside, outside, solar, ac_off, windows, _ = windowed_days(days=10, open_wind=0.0)
    model = fit(warmup_samples(inside, outside, solar, ac_off, windows))
    fit_open(model, open_window_samples(inside, outside, solar, ac_off, windows, None))
    assert model.open_wind_per_h == 0.0
    assert abs(model.open_loss_per_h - 0.3) < 0.05


def test_too_little_open_window_history_learns_nothing():
    inside, outside, solar, ac_off, windows, wind = windowed_days(days=10)
    model = fit(warmup_samples(inside, outside, solar, ac_off, windows))
    fit_open(model, open_window_samples(inside, outside, solar, ac_off, windows, wind)[:10])
    assert model.open_samples == 10
    assert model.open_loss_per_h is None and not model.open_reliable
    assert model.loss(windows_open=True, wind_kmh=20) == model.loss_per_h


def test_no_windows_configured_gives_no_open_samples():
    inside, outside, solar, ac_off, _, wind = windowed_days(days=2)
    assert open_window_samples(inside, outside, solar, ac_off, None, wind) == []


OPEN_MODEL = HouseModel(
    loss_per_h=0.15,
    sun_per_h=0.2,
    offset_per_h=0.0,
    samples=100,
    r2=0.8,
    rmse=0.2,
    days=14,
    open_loss_per_h=0.3,
    open_wind_per_h=0.02,
    open_samples=60,
    open_r2=0.7,
)


def test_open_windows_follow_outside_faster_and_faster_in_a_breeze():
    shut = OPEN_MODEL.drift(22.0, 36.0, 0.0)
    still = OPEN_MODEL.drift(22.0, 36.0, 0.0, windows_open=True, wind_kmh=0)
    breezy = OPEN_MODEL.drift(22.0, 36.0, 0.0, windows_open=True, wind_kmh=30)
    assert shut < still < breezy  # hot outside: open windows heat the house faster
    cool_breezy = OPEN_MODEL.drift(24.0, 16.0, 0.0, windows_open=True, wind_kmh=30)
    assert cool_breezy < OPEN_MODEL.drift(24.0, 16.0, 0.0) < 0  # cool outside: they cool it faster


def test_untrusted_open_window_fit_is_not_used():
    weak = HouseModel(**{**OPEN_MODEL.__dict__, "open_r2": 0.1})
    assert not weak.open_reliable
    assert weak.drift(22.0, 36.0, 0.0, windows_open=True, wind_kmh=30) == weak.drift(22.0, 36.0, 0.0)
    shut_weak = HouseModel(**{**OPEN_MODEL.__dict__, "r2": 0.1})
    assert not shut_weak.open_reliable  # needs the shut-house fit to be good too


def test_open_window_loss_never_drops_below_the_shut_house():
    odd = HouseModel(**{**OPEN_MODEL.__dict__, "open_loss_per_h": -0.5})
    assert odd.loss(windows_open=True, wind_kmh=0) == odd.loss_per_h


def test_predict_with_windows_open():
    shut = predict(OPEN_MODEL, 22.0, 0, 2 * HOUR, lambda t: 36.0, lambda t: 0.0)
    opened = predict(
        OPEN_MODEL, 22.0, 0, 2 * HOUR, lambda t: 36.0, lambda t: 0.0, windows_open=True, wind_at=lambda t: 20.0
    )
    assert opened[-1][1] > shut[-1][1]


def test_saved_model_without_open_window_fields_still_loads():
    old = {k: v for k, v in MODEL.as_dict().items() if not k.startswith("open")}
    loaded = HouseModel.from_dict(old)
    assert loaded == MODEL and loaded.open_loss_per_h is None
    assert HouseModel.from_dict(OPEN_MODEL.as_dict()) == OPEN_MODEL
    assert OPEN_MODEL.as_dict()["open_reliable"] is True
