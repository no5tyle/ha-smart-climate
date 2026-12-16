"""The AC's power in the house's load: what it is now, and what the plan will draw.

Two numbers for a battery optimiser such as PowerSync:

- **House load without the AC**: the house's own load (solar + grid import +
  battery discharge) less what the AC draws now, never below zero. An optimiser
  that learns its load forecast from this no longer sees an "average AC day".
- **Planned AC power**: the AC's kW for each period of Smart Climate's plan, so the
  optimiser can add the AC back where the plan actually runs it (a pre-cool, an
  AC-off evening). Past the plan's end it falls back to the AC's typical draw at
  that hour of the day.

How much the AC draws in a plan period is learned from history: the mean of the
AC power meter over the periods the plan called for each kind (pre-cool, hold,
coast and so on), split by outdoor temperature in 5 °C bands. No Home Assistant
imports: the HA layer passes in resampled history and the plan rows.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

BAND_C = 5.0  # outdoor temperature band width for the learned draw
MIN_SAMPLES = 8  # a bucket needs two hours of 15-minute samples before it's used
DEFAULT_COOL_KW = 3.0  # the AC's draw while cooling, until it's learned
TYPICAL_STEP = timedelta(minutes=30)
HORIZON = timedelta(hours=48)  # PowerSync plans 48 hours ahead
SNAP_GAP = timedelta(minutes=10)  # a shorter gap before a plan period is closed up

# Until there's history, each kind's draw as a share of the AC's cooling draw.
DEFAULT_SHARE = {
    "blast": 1.0,
    "pre_cool": 1.0,
    "hold": 0.5,
    "coast": 0.25,
    "spike": 0.0,  # fan only
    "open_up": 0.0,
    "evening": 0.0,
}


def house_load_without_ac(
    solar_kw: float | None,
    grid_kw: float | None,
    battery_kw: float | None,
    ac_kw: float | None,
    ac_off: bool,
) -> float | None:
    """The house's load less the AC's draw, in kW (None when it can't be told).

    grid_kw is positive importing, battery_kw positive discharging. With no AC
    reading (the meter dropped out) the answer is only known while the AC is off.
    """
    if solar_kw is None or grid_kw is None or battery_kw is None:
        return None
    if ac_kw is None:
        if not ac_off:
            return None
        ac_kw = 0.0
    return round(max(solar_kw + grid_kw + battery_kw - max(ac_kw, 0.0), 0.0), 3)


def band(outdoor_c: float | None) -> int | None:
    """The outdoor band a temperature falls in: 30 for 30–35 °C."""
    if outdoor_c is None or not math.isfinite(outdoor_c):
        return None
    return int(math.floor(outdoor_c / BAND_C) * BAND_C)


@dataclass
class AcLoadModel:
    """The AC's mean draw (kW) per plan kind and outdoor band, and per local hour."""

    by_kind: dict[str, tuple[float, int]] = field(default_factory=dict)  # kind -> (mean kW, samples)
    by_band: dict[str, tuple[float, int]] = field(default_factory=dict)  # "kind|band" -> (mean kW, samples)
    by_hour: list[tuple[float, int] | None] = field(default_factory=lambda: [None] * 24)
    overall: tuple[float, int] | None = None
    days: float = 0.0

    def kw_for(self, kind: str, outdoor_c: float | None, cool_kw: float | None) -> float:
        """The AC's expected draw over a plan period of this kind."""
        b = band(outdoor_c)
        if b is not None and (hit := self.by_band.get(f"{kind}|{b}")) and hit[1] >= MIN_SAMPLES:
            return hit[0]
        if (hit := self.by_kind.get(kind)) and hit[1] >= MIN_SAMPLES:
            return hit[0]
        return DEFAULT_SHARE.get(kind, 0.5) * (cool_kw or DEFAULT_COOL_KW)

    def typical_at(self, hour: int) -> float:
        """The AC's typical draw at this local hour, past the end of the plan."""
        hit = self.by_hour[hour % 24] if len(self.by_hour) == 24 else None
        if hit and hit[1] >= MIN_SAMPLES:
            return hit[0]
        if self.overall and self.overall[1] >= MIN_SAMPLES:
            return self.overall[0]
        return 0.0

    def as_dict(self) -> dict:
        return {
            "by_kind": {k: list(v) for k, v in self.by_kind.items()},
            "by_band": {k: list(v) for k, v in self.by_band.items()},
            "by_hour": [list(v) if v else None for v in self.by_hour],
            "overall": list(self.overall) if self.overall else None,
            "days": self.days,
        }

    @classmethod
    def from_dict(cls, data: dict | None) -> AcLoadModel | None:
        if not data:
            return None
        try:
            hours = [tuple(v) if v else None for v in data.get("by_hour") or []]
            return cls(
                by_kind={k: (float(v[0]), int(v[1])) for k, v in (data.get("by_kind") or {}).items()},
                by_band={k: (float(v[0]), int(v[1])) for k, v in (data.get("by_band") or {}).items()},
                by_hour=hours if len(hours) == 24 else [None] * 24,
                overall=tuple(data["overall"]) if data.get("overall") else None,
                days=float(data.get("days") or 0.0),
            )
        except (TypeError, ValueError, KeyError, IndexError):
            return None


def _mean(values: list[float]) -> tuple[float, int]:
    return round(sum(values) / len(values), 3), len(values)


def learn_ac_load(
    kinds: list[str | None],
    ac_kw: list[float | None],
    outdoor: list[float | None],
    hours: list[int],
    days: float,
) -> AcLoadModel:
    """Fit the model from aligned, resampled history (one entry per step).

    kinds is the plan's kind for "now" at each step (the Plan sensor's state),
    ac_kw the AC meter, outdoor the outside temperature, hours the local hour.
    Steps without an AC reading are skipped; steps without a kind still count
    toward the hour-of-day profile.
    """
    per_kind: dict[str, list[float]] = {}
    per_band: dict[str, list[float]] = {}
    per_hour: list[list[float]] = [[] for _ in range(24)]
    everything: list[float] = []
    for kind, kw, out, hour in zip(kinds, ac_kw, outdoor, hours, strict=True):
        if kw is None or not math.isfinite(kw) or kw < 0:
            continue
        everything.append(kw)
        per_hour[hour % 24].append(kw)
        if kind is None or kind not in DEFAULT_SHARE:
            continue
        per_kind.setdefault(kind, []).append(kw)
        if (b := band(out)) is not None:
            per_band.setdefault(f"{kind}|{b}", []).append(kw)
    return AcLoadModel(
        by_kind={k: _mean(v) for k, v in per_kind.items()},
        by_band={k: _mean(v) for k, v in per_band.items()},
        by_hour=[_mean(v) if v else None for v in per_hour],
        overall=_mean(everything) if everything else None,
        days=round(days, 1),
    )


def planned_load(
    rows: list[dict],
    model: AcLoadModel | None,
    cool_kw: float | None,
    now: datetime,
    hour_of: Callable[[datetime], int],
    horizon: timedelta = HORIZON,
) -> list[dict]:
    """The AC's planned kW as windows of {start, end, power_kw}, from now to the horizon.

    The plan's rows come first, each at its kind's learned draw; past the plan's
    end, half-hours at the AC's typical draw for the hour. Neighbouring windows
    with the same power are merged, and each window starts where the last ended.
    """
    model = model or AcLoadModel()
    now = now.replace(microsecond=0)
    end_of_horizon = now + horizon
    windows: list[dict] = []

    def add(start: datetime, end: datetime, kw: float) -> None:
        if end <= start:
            return
        kw = round(max(kw, 0.0), 2)
        if windows and windows[-1]["power_kw"] == kw and windows[-1]["_end"] >= start:
            windows[-1]["_end"] = max(windows[-1]["_end"], end)
            return
        if windows:
            start = max(start, windows[-1]["_end"])  # no overlaps: an optimiser adds these up
        windows.append({"_start": start, "_end": end, "power_kw": kw})

    def add_typical(start: datetime, end: datetime) -> None:
        """Half-hours at the AC's typical draw for the hour, lined up on the half-hour."""
        while start < end:
            minute = start.minute
            step_end = start.replace(minute=0 if minute < 30 else 30, second=0, microsecond=0) + TYPICAL_STEP
            step_end = min(step_end, end)
            add(start, step_end, model.typical_at(hour_of(start)))
            start = step_end

    cursor = now
    for row in rows:
        try:
            start = datetime.fromisoformat(row["start"])
            end = datetime.fromisoformat(row["end"])
        except (KeyError, TypeError, ValueError):
            continue
        if end <= cursor or start >= end_of_horizon:
            continue
        if start - cursor <= SNAP_GAP:
            # The plan's periods start a second after the last ends, and its first period
            # can start a few minutes from now: no gap, so there's always a window for now.
            start = cursor
        else:
            add_typical(cursor, start)
        end = min(end, end_of_horizon)
        add(start, end, model.kw_for(str(row.get("kind")), row.get("outdoor"), cool_kw))
        cursor = end

    # Past the plan: the AC's typical draw for each half-hour.
    add_typical(cursor, end_of_horizon)

    return [
        {"start": w["_start"].isoformat(), "end": w["_end"].isoformat(), "power_kw": w["power_kw"]} for w in windows
    ]


def power_now(windows: list[dict], now: datetime) -> float | None:
    """The planned kW for the window that holds `now`."""
    for w in windows:
        if datetime.fromisoformat(w["start"]) <= now < datetime.fromisoformat(w["end"]):
            return w["power_kw"]
    return None
