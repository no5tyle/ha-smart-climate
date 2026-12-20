"""Tests for the 24-hour plan."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone

from plan import Kind, build_slots, plan

from engine import Inputs, Settings

ACST = timezone(timedelta(hours=10, minutes=30))
NOW = datetime(2026, 12, 6, 6, 0, tzinfo=ACST)
BASE = Inputs(indoor_c=22, battery_pct=40, forecast_high_c=37)


def half_hours(prices: list[float], start: datetime = NOW, spikes: set[int] = frozenset()) -> list[dict]:
    return [
        {
            "per_kwh": p,
            "start_time": (start + timedelta(minutes=30 * i)).isoformat(),
            "end_time": (start + timedelta(minutes=30 * (i + 1))).isoformat(),
            "spike_status": "spike" if i in spikes else "none",
        }
        for i, p in enumerate(prices)
    ]


def kinds(windows) -> list[str]:
    return [w.kind.value for w in windows]


def test_6_december_shape():
    """Feed-in negative 07:00–17:00, a spike 18:30–20:00, off from 18:00."""
    # 06:00 .. 22:00 in half hours (32 slots)
    imports = [0.30, 0.30] + [0.20] * 6 + [0.02] * 12 + [0.27] * 4 + [0.35, 0.93, 11.2, 14.4, 12.2, 0.99, 0.41, 0.37]
    exports = [0.08, 0.01] + [-0.05] * 18 + [0.02] * 4 + [0.06, 0.59, 9.9, 12.8, 10.9, 0.65, 0.13, 0.08]
    evening_from = NOW.replace(hour=18)
    slots = build_slots(
        half_hours(imports),
        half_hours(exports),
        NOW,
        outdoor_at=lambda t: 15 + min(t.hour - 6, 10) * 2,
        is_daylight=lambda t: 6 <= t.hour < 20,
        is_evening=lambda t: t >= evening_from,
    )
    assert len(slots) == 32
    settings = Settings()
    rows, windows = plan(slots, BASE, settings)
    assert len(rows) == 32
    by_kind = {w.kind for w in windows}
    assert Kind.PRE_COOL in by_kind  # negative feed-in
    assert Kind.EVENING in by_kind
    first_pre_cool = next(w for w in windows if w.kind == Kind.PRE_COOL)
    # Feed-in turns negative at 07:00, but it's only warmer outside than a warm house
    # (24.5 °C: 1.5 over the 23 °C target) from 11:00 (25 °C outside).
    assert first_pre_cool.start == NOW.replace(hour=11)
    assert first_pre_cool.setpoint_c == 21.0
    assert windows[-1].kind == Kind.EVENING
    assert windows[-1].start == evening_from
    assert windows[-1].reason == "Evening: AC off until sunrise"


def test_early_morning_is_cooler_outside():
    slots = build_slots(half_hours([0.30, 0.30]), [], NOW, outdoor_at=lambda t: 15)
    rows, windows = plan(slots, replace(BASE, forecast_high_c=20), Settings())
    assert kinds(windows) == ["open_up"]
    assert "Cooler outside (15 °C)" in windows[0].reason


def test_peak_price_coasts_and_normal_holds_target():
    slots = build_slots(half_hours([0.30, 0.40, 0.40, 0.25]), [], NOW, outdoor_at=lambda t: 30)
    _, windows = plan(slots, BASE, Settings())
    assert kinds(windows) == ["hold", "coast", "hold"]
    assert windows[0].setpoint_c == 23.0
    assert windows[1].reason == "Dear power: coast, only cool above 25 °C"
    assert windows[1].start == NOW + timedelta(minutes=30)
    assert windows[1].end == NOW + timedelta(minutes=90)


def test_cheap_power_pre_cools_before_an_expensive_period():
    slots = build_slots(half_hours([0.05, 0.05, 0.05, 0.90]), [], NOW, outdoor_at=lambda t: 30)
    _, windows = plan(slots, BASE, Settings())
    assert kinds(windows)[:1] == ["pre_cool"]
    assert "before 90 c/kWh at 07:30" in windows[0].reason


def test_spike_flag_and_paid_to_import():
    imports = half_hours([-0.05, 0.30, 0.30], spikes={2})
    exports = half_hours([-0.10, 0.05, 0.05])
    slots = build_slots(imports, exports, NOW, outdoor_at=lambda t: 30)
    _, windows = plan(slots, BASE, Settings())
    assert kinds(windows) == ["blast", "hold", "spike"]


def test_slots_start_now_and_stop_at_the_horizon():
    imports = half_hours([0.3] * 60, start=NOW - timedelta(minutes=45))
    slots = build_slots(imports, [], NOW, horizon_h=2)
    assert slots[0].start == NOW
    assert slots[0].end == NOW + timedelta(minutes=15)
    assert slots[-1].start < NOW + timedelta(hours=2)


def test_window_stats_and_dict():
    slots = build_slots(half_hours([0.30, 0.32]), half_hours([0.05, 0.07]), NOW, outdoor_at=lambda t: 30)
    _, windows = plan(slots, BASE, Settings())
    d = windows[0].as_dict()
    assert d["kind"] == "hold"
    assert d["import"] == {"avg": 0.31, "min": 0.30, "max": 0.32}
    assert d["export"]["max"] == 0.07
    assert d["start"] == NOW.isoformat()


def test_missing_end_time_uses_duration_then_next_start():
    entries = [
        {"per_kwh": 0.3, "start_time": NOW.isoformat(), "duration": 5},
        {"per_kwh": 0.3, "start_time": (NOW + timedelta(minutes=5)).isoformat()},
        {"per_kwh": 0.3, "start_time": (NOW + timedelta(minutes=35)).isoformat()},
    ]
    slots = build_slots(entries, [], NOW)
    assert [s.end - s.start for s in slots] == [timedelta(minutes=5), timedelta(minutes=30), timedelta(minutes=30)]


def test_pre_cool_windows_merge_and_name_the_dearest_price_ahead():
    imports = [0.05, 0.05, 0.05, 0.05, 0.45, 1.20, 0.50]
    exports = [-0.02, -0.02, 0.01, 0.01, 0.10, 0.90, 0.20]
    slots = build_slots(half_hours(imports), half_hours(exports), NOW, outdoor_at=lambda t: 32)
    _, windows = plan(slots, BASE, Settings())
    assert kinds(windows)[0] == "pre_cool"
    assert windows[0].end == NOW + timedelta(hours=2)
    assert windows[0].reason == "Store cool down to 21 °C before 120 c/kWh at 08:30"


def test_live_curtailment_only_counts_for_the_first_slot():
    from dataclasses import replace

    imports = [0.30, 0.30, 0.30, 0.30]
    slots = build_slots(half_hours(imports), half_hours([0.05] * 4), NOW, outdoor_at=lambda t: 32)
    _, windows = plan(slots, replace(BASE, curtailed=True, indoor_c=24), Settings())
    assert kinds(windows) == ["pre_cool", "hold"]
    assert windows[0].end == NOW + timedelta(minutes=30)
