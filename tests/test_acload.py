"""The AC's share of the house load: house load without the AC, and the planned AC power."""

from datetime import UTC, datetime, timedelta

from acload import (
    AcLoadModel,
    band,
    house_load_without_ac,
    learn_ac_load,
    planned_load,
    power_now,
)

NOW = datetime(2026, 12, 16, 2, 10, tzinfo=UTC)  # 12:40 in Adelaide


def adelaide_hour(t: datetime) -> int:
    return (t + timedelta(hours=10, minutes=30)).hour


def row(start: datetime, minutes: int, kind: str, outdoor: float | None = 30.0) -> dict:
    return {
        "start": start.isoformat(),
        "end": (start + timedelta(minutes=minutes)).isoformat(),
        "kind": kind,
        "outdoor": outdoor,
    }


def test_house_load_without_ac_takes_the_ac_off_the_home_load():
    # The 16 Dec check: 7.001 solar + 0.033 grid − 2.076 into the battery = 4.958 kW home load.
    assert house_load_without_ac(7.001, 0.033, -2.076, 3.9, ac_off=False) == 1.058


def test_house_load_without_ac_is_never_below_zero():
    assert house_load_without_ac(0.0, 1.0, 0.0, 1.4, ac_off=False) == 0.0


def test_house_load_without_ac_with_a_dropped_out_meter():
    assert house_load_without_ac(5.0, 0.0, 0.0, None, ac_off=False) is None  # might be cooling
    assert house_load_without_ac(5.0, 0.0, 0.0, None, ac_off=True) == 5.0  # AC off: nothing to take off
    assert house_load_without_ac(None, 0.0, 0.0, 1.0, ac_off=False) is None


def test_bands_are_five_degrees():
    assert band(30.0) == 30 and band(34.9) == 30 and band(-0.1) == -5 and band(None) is None


def test_learns_each_kinds_draw_by_outdoor_band():
    kinds = ["pre_cool"] * 10 + ["hold"] * 10 + [None] * 4
    kw = [4.0] * 5 + [3.0] * 5 + [1.0] * 10 + [0.0] * 4
    outdoor = [36.0] * 5 + [27.0] * 5 + [30.0] * 14
    model = learn_ac_load(kinds, kw, outdoor, [13] * 24, days=1.0)
    assert model.by_kind["pre_cool"] == (3.5, 10)
    assert model.by_band["pre_cool|35"] == (4.0, 5)
    assert model.by_hour[13] == (round(45 / 24, 3), 24)  # steps without a plan still count
    # Too few samples in the 35 band: falls back to the kind's mean.
    assert model.kw_for("pre_cool", 37.0, cool_kw=3.0) == 3.5
    assert model.kw_for("hold", 31.0, cool_kw=3.0) == 1.0


def test_learning_skips_missing_and_negative_readings():
    model = learn_ac_load(["coast", "coast"], [None, -0.2], [30.0, 30.0], [1, 1], days=0.1)
    assert model.by_kind == {} and model.overall is None


def test_untrained_model_uses_a_share_of_the_cooling_draw():
    model = AcLoadModel()
    assert model.kw_for("pre_cool", 30, cool_kw=4.0) == 4.0
    assert model.kw_for("hold", 30, cool_kw=4.0) == 2.0
    assert model.kw_for("evening", 30, cool_kw=4.0) == 0.0
    assert model.kw_for("coast", 30, cool_kw=None) == 0.75
    assert model.typical_at(14) == 0.0


def test_model_round_trips_through_the_store():
    model = learn_ac_load(["hold"] * 9, [1.2] * 9, [31.0] * 9, [15] * 9, days=0.1)
    again = AcLoadModel.from_dict(model.as_dict())
    assert again == model
    assert AcLoadModel.from_dict(None) is None
    assert AcLoadModel.from_dict({"by_kind": {"hold": "x"}}) is None


def test_planned_load_follows_the_plan_then_the_typical_day():
    """The plan's periods start a second after the last one ends; the windows must not overlap."""
    start = datetime(2026, 12, 16, 2, 0, tzinfo=UTC)
    rows = [
        row(start, 30, "pre_cool"),
        row(start + timedelta(minutes=30, seconds=1), 30, "pre_cool"),
        row(start + timedelta(minutes=60, seconds=1), 30, "hold"),
        row(start + timedelta(minutes=90, seconds=1), 30, "evening"),
    ]
    hours = [None] * 24
    hours[14] = (0.8, 20)
    model = AcLoadModel(by_hour=hours)
    windows = planned_load(rows, model, cool_kw=4.0, now=NOW, hour_of=adelaide_hour)
    assert windows[0] == {
        "start": NOW.isoformat(),
        "end": (start + timedelta(minutes=60, seconds=1)).isoformat(),
        "power_kw": 4.0,
    }
    assert windows[1]["power_kw"] == 2.0  # hold
    assert windows[2]["power_kw"] == 0.0  # evening off
    # Past the plan's end (04:00 UTC = 14:31 local) the typical draw for the hour, on the half-hour.
    assert windows[3]["start"] == windows[2]["end"]
    assert windows[3]["power_kw"] == 0.8
    for a, b in zip(windows, windows[1:], strict=False):
        assert a["end"] == b["start"], "windows must not overlap or leave gaps"
    assert windows[-1]["end"] == (NOW + timedelta(hours=48)).isoformat()
    assert power_now(windows, NOW + timedelta(minutes=5)) == 4.0
    assert power_now(windows, NOW + timedelta(hours=49)) is None


def test_planned_load_with_no_plan_is_the_typical_day_on_the_half_hour():
    windows = planned_load([], None, cool_kw=None, now=NOW, hour_of=adelaide_hour)
    assert windows == [{"start": NOW.isoformat(), "end": (NOW + timedelta(hours=48)).isoformat(), "power_kw": 0.0}]
    hours = [(float(h % 3), 10) for h in range(24)]
    windows = planned_load([], AcLoadModel(by_hour=hours), cool_kw=None, now=NOW, hour_of=adelaide_hour)
    assert windows[0]["end"] == datetime(2026, 12, 16, 2, 30, tzinfo=UTC).isoformat()
    assert all(datetime.fromisoformat(w["end"]).minute in (0, 30) for w in windows[:-1])


def test_planned_load_skips_past_and_bad_rows():
    past = row(NOW - timedelta(hours=1), 30, "blast")
    bad = {"start": "not a time", "end": None, "kind": "hold"}
    windows = planned_load([past, bad], None, cool_kw=3.0, now=NOW, hour_of=adelaide_hour)
    assert windows[0]["start"] == NOW.isoformat() and windows[0]["power_kw"] == 0.0


def test_2026_12_16_plan_starting_after_now_still_covers_now():
    """12:32:29: the plan's first period started at 12:35:01, so nothing covered now and the
    sensor read unknown, which PowerSync skips. A short gap before the plan is closed up."""
    now = datetime(2026, 12, 16, 2, 2, 29, 65709, tzinfo=UTC)
    first = datetime(2026, 12, 16, 2, 5, 1, tzinfo=UTC)
    rows = [row(first, 15, "hold", 33.0), row(first + timedelta(minutes=15), 5, "coast", 33.0)]
    windows = planned_load(rows, None, cool_kw=3.52, now=now, hour_of=adelaide_hour)
    assert windows[0]["start"] == "2026-12-16T02:02:29+00:00"
    assert power_now(windows, now) == 1.76
    assert windows[-1]["end"] == "2026-12-18T02:02:29+00:00"


def test_a_long_gap_before_the_plan_gets_the_typical_draw():
    later = NOW + timedelta(hours=2)
    hours = [(0.5, 10)] * 24
    windows = planned_load(
        [row(later, 30, "pre_cool")], AcLoadModel(by_hour=hours), cool_kw=4.0, now=NOW, hour_of=adelaide_hour
    )
    assert windows[0]["power_kw"] == 0.5 and windows[0]["start"] == NOW.isoformat()
    assert windows[1] == {
        "start": later.isoformat(),
        "end": (later + timedelta(minutes=30)).isoformat(),
        "power_kw": 4.0,
    }
