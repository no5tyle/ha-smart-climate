"""Smart Climate's plan: what it would do over the next day, from the forecasts.

The plan runs the same `decide()` as live control over each forecast price
period, so it can't disagree with what Smart Climate actually does. Indoor
temperature can't be forecast, so each period is asked "what if the house is
warm?" (a degree and a half over the target): the answer is the regime for
that period: blast, pre-cool, hold the target, coast, fan only, open up or off.

Battery charge and solar output are live readings; the plan assumes the sun
is up between sunrise and sunset and leaves battery-driven coasting to live
control. No Home Assistant imports here: the HA layer passes in the forecasts
and small helpers for sun and time.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from enum import StrEnum

try:
    from .engine import Decision, HvacMode, Inputs, Rule, Settings, decide
    from .readings import to_float
except ImportError:  # the pure tests import these modules directly
    from engine import Decision, HvacMode, Inputs, Rule, Settings, decide
    from readings import to_float


class Kind(StrEnum):
    """What a plan window does, for colours and labels."""

    BLAST = "blast"  # paid to use power: cool hard
    PRE_COOL = "pre_cool"  # cheap power: store cool down to the bottom of the range
    HOLD = "hold"  # normal: hold the target if the house warms up
    COAST = "coast"  # dear power: only cool above the top of the range
    SPIKE = "spike"  # price spike: fan only, don't start
    OPEN_UP = "open_up"  # cooler outside: open the house instead
    EVENING = "evening"  # after the evening off time: off until sunrise


@dataclass(frozen=True)
class Slot:
    """One forecast price period."""

    start: datetime
    end: datetime
    import_price: float | None = None
    export_price: float | None = None
    spike: bool = False
    outdoor_c: float | None = None
    daylight: bool = True
    evening: bool = False
    solar_kw: float | None = None  # forecast solar for the period, if known


@dataclass
class Window:
    """Consecutive slots that plan the same thing."""

    start: datetime
    end: datetime
    kind: Kind
    setpoint_c: float | None
    reason: str
    import_prices: list[float] = field(default_factory=list)
    export_prices: list[float] = field(default_factory=list)
    outdoor: list[float] = field(default_factory=list)
    ahead: tuple[float, datetime] | None = None  # the dearest price a pre-cool is getting ahead of

    def as_dict(self) -> dict:
        def stats(values: list[float]) -> dict | None:
            if not values:
                return None
            return {"avg": round(sum(values) / len(values), 4), "min": min(values), "max": max(values)}

        return {
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
            "kind": self.kind.value,
            "setpoint": self.setpoint_c,
            "reason": self.reason,
            "import": stats(self.import_prices),
            "export": stats(self.export_prices),
            "outdoor": stats(self.outdoor),
        }


def _start(entry: dict) -> datetime | None:
    raw = next((entry[k] for k in ("start_time", "start", "datetime") if k in entry), None)
    try:
        value = datetime.fromisoformat(str(raw))
    except ValueError:
        return None
    return value if value.tzinfo else None


def _price(entry: dict) -> float | None:
    return to_float(next((entry[k] for k in ("per_kwh", "price", "value") if k in entry), None))


def build_slots(
    import_forecast: list[dict],
    export_forecast: list[dict],
    now: datetime,
    *,
    outdoor_at: Callable[[datetime], float | None] = lambda _: None,
    is_daylight: Callable[[datetime], bool] = lambda _: True,
    is_evening: Callable[[datetime], bool] = lambda _: False,
    solar_at: Callable[[datetime], float | None] = lambda _: None,
    horizon_h: float = 24,
) -> list[Slot]:
    """Turn price forecasts (Amber format) into slots from now to the horizon."""
    exports: dict[datetime, float] = {}
    for entry in export_forecast or []:
        start, price = _start(entry), _price(entry)
        if start is not None and price is not None:
            exports[start] = price

    entries = sorted(
        ((s, e) for e in import_forecast or [] if (s := _start(e)) is not None),
        key=lambda pair: pair[0],
    )
    horizon = now + timedelta(hours=horizon_h)
    slots: list[Slot] = []
    for index, (start, entry) in enumerate(entries):
        try:
            end = datetime.fromisoformat(str(entry["end_time"]))
        except (KeyError, ValueError):
            if "duration" in entry and to_float(entry["duration"]) is not None:
                end = start + timedelta(minutes=float(entry["duration"]))
            elif index + 1 < len(entries):
                end = entries[index + 1][0]
            else:
                end = start + timedelta(minutes=30)
        if end <= now or start >= horizon:
            continue
        start = max(start, now)
        middle = start + (end - start) / 2
        slots.append(
            Slot(
                start=start,
                end=end,
                import_price=_price(entry),
                export_price=exports.get(entries[index][0]),
                spike=str(entry.get("spike_status", "")).lower() == "spike",
                outdoor_c=outdoor_at(middle),
                daylight=is_daylight(middle),
                evening=is_evening(middle),
                solar_kw=solar_at(middle),
            )
        )
    return slots


def _kind(decision: Decision) -> Kind:
    coasting = bool(decision.details.get("coasting") or decision.details.get("cool_day"))
    match decision.rule:
        case Rule.PAID_TO_IMPORT:
            return Kind.BLAST
        case Rule.PRE_COOL | Rule.SPARE_SOLAR:
            return Kind.PRE_COOL
        case Rule.PRICE_SPIKE | Rule.PRICE_SPIKE_TOO_HOT | Rule.PRICE_SPIKE_TOO_COLD:
            return Kind.SPIKE
        case Rule.EVENING_OFF:
            return Kind.EVENING
        case Rule.COOLER_OUTSIDE:
            return Kind.OPEN_UP
        case Rule.COASTING:
            return Kind.COAST
        case Rule.COOLING | Rule.COMFORTABLE:
            return Kind.COAST if coasting else Kind.HOLD
        case _:
            return Kind.HOLD


def _cents(price: float) -> str:
    return f"{round(price * 100):g} c/kWh"


def _reason(kind: Kind, slot: Slot, d: Decision, ahead: tuple[float, datetime] | None, fmt_time) -> str:
    low, high = d.details["range"]
    target = d.details["target"]
    match kind:
        case Kind.BLAST:
            return f"Paid to use power: cool hard to {low:g} °C"
        case Kind.PRE_COOL:
            if d.rule == Rule.PRE_COOL and ahead:
                return f"Store cool down to {low:g} °C before {_cents(ahead[0])} at {fmt_time(ahead[1])}"
            if slot.export_price is not None and slot.export_price < 0:
                return f"Feed-in negative: store cool down to {low:g} °C"
            if d.details.get("spare_solar"):
                return f"Spare solar: store cool down to {low:g} °C"
            return f"Cheap power: store cool down to {low:g} °C"
        case Kind.HOLD:
            return f"Hold {target:g} °C if the house warms up"
        case Kind.COAST:
            if d.details.get("cool_day") and not d.details.get("coasting"):
                return f"Cool day: only cool above {high:g} °C"
            return f"Dear power: coast, only cool above {high:g} °C"
        case Kind.SPIKE:
            return "Price spike: fan only, don't start the AC"
        case Kind.OPEN_UP:
            return f"Cooler outside ({slot.outdoor_c:g} °C): open up instead"
        case Kind.EVENING:
            return "Evening: AC off until sunrise"
    return d.reason


def plan(
    slots: list[Slot],
    base: Inputs,
    settings: Settings,
    *,
    forecast_high_for: Callable[[datetime], float | None] = lambda _: None,
    fmt_time: Callable[[datetime], str] = lambda t: f"{t:%H:%M}",
) -> tuple[list[dict], list[Window]]:
    """Run the engine over each slot; return per-slot rows and merged windows."""
    rows: list[dict] = []
    windows: list[Window] = []
    for index, slot in enumerate(slots):
        ahead_window = slot.start + timedelta(hours=settings.lookahead_h)
        later = [(s.import_price, s.start) for s in slots[index + 1 :] if s.start <= ahead_window]
        later = [(p, t) for p, t in later if p is not None]
        ahead = max(later, key=lambda pair: pair[0]) if later else None

        probe_night = replace(base, night=False)
        warm = _probe_temperature(probe_night, settings)
        inputs = replace(
            probe_night,
            indoor_c=warm,
            hvac_mode=HvacMode.OFF,
            owns_ac=False,
            window_open=False,
            import_price=slot.import_price if slot.import_price is not None else base.import_price,
            export_price=slot.export_price if slot.export_price is not None else base.export_price,
            price_spike=slot.spike,
            grid_kw=0.0,
            solar_kw=slot.solar_kw if slot.solar_kw is not None else (2.0 if slot.daylight else 0.0),
            battery_kw=0.0,
            outdoor_c=slot.outdoor_c,
            curtailed=base.curtailed and index == 0,  # only the live reading is known
            ac_kw=None,
            off_minutes=None,  # the plan shows what each slot calls for, not compressor rests
            import_price_now=None,
            forecast_high_c=forecast_high_for(slot.start) or base.forecast_high_c,
            after_off_time=slot.evening,
            price_ahead_max=ahead[0] if ahead else None,
            price_ahead_at=fmt_time(ahead[1]) if ahead else None,
        )
        decision = decide(inputs, settings)
        kind = _kind(decision)
        if kind == Kind.SPIKE and slot.evening:
            kind = Kind.EVENING  # off for the evening either way
        low, high = decision.details["range"]
        setpoint = {
            Kind.BLAST: low,
            Kind.PRE_COOL: low,
            Kind.HOLD: decision.details["target"],
            Kind.COAST: high,
        }.get(kind)
        reason = _reason(kind, slot, decision, ahead, fmt_time)
        rows.append(
            {
                "start": slot.start.isoformat(),
                "end": slot.end.isoformat(),
                "kind": kind.value,
                "import": slot.import_price,
                "export": slot.export_price,
                "outdoor": slot.outdoor_c,
                "setpoint": setpoint,
            }
        )
        last = windows[-1] if windows else None
        if last and last.kind == kind and last.setpoint_c == setpoint:
            last.end = slot.end
        else:
            last = Window(slot.start, slot.end, kind, setpoint, reason)
            windows.append(last)
        if decision.rule == Rule.PRE_COOL and ahead and (last.ahead is None or ahead[0] > last.ahead[0]):
            last.ahead = ahead
            last.reason = reason
        if slot.import_price is not None:
            last.import_prices.append(slot.import_price)
        if slot.export_price is not None:
            last.export_prices.append(slot.export_price)
        if slot.outdoor_c is not None:
            last.outdoor.append(slot.outdoor_c)
    return rows, windows


def _probe_temperature(inputs: Inputs, settings: Settings) -> float:
    """A warm house: a degree and a half over the day target, kept inside the range."""
    target = min(max(settings.day_target_c, settings.day_min_c), settings.day_max_c)
    return min(target + 1.5, settings.day_max_c)
