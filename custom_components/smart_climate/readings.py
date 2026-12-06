"""Turn raw Home Assistant state strings into numbers the engine can use.

Pure Python (no Home Assistant imports) so it can be unit tested.
"""

from __future__ import annotations

from datetime import datetime, timedelta

UNAVAILABLE = {"unavailable", "unknown", "none", ""}

_POWER_TO_KW = {"w": 0.001, "kw": 1.0, "mw": 1000.0}
_PRICE_TO_DOLLARS = {
    "$/kwh": 1.0,
    "aud/kwh": 1.0,
    "usd/kwh": 1.0,
    "eur/kwh": 1.0,
    "gbp/kwh": 1.0,
    "c/kwh": 0.01,
    "¢/kwh": 0.01,
    "cents/kwh": 0.01,
    "$/mwh": 0.001,
    "aud/mwh": 0.001,
}


def to_float(state: str | None) -> float | None:
    """A state string as a float, or None when unavailable or not a number."""
    if state is None or str(state).strip().lower() in UNAVAILABLE:
        return None
    try:
        return float(state)
    except (TypeError, ValueError):
        return None


def power_kw(state: str | None, unit: str | None, invert: bool = False) -> float | None:
    """A power reading in kW. Unknown units are assumed to be kW."""
    value = to_float(state)
    if value is None:
        return None
    factor = _POWER_TO_KW.get((unit or "kw").strip().lower(), 1.0)
    value *= factor
    return -value if invert else value


def price_per_kwh(state: str | None, unit: str | None) -> float | None:
    """A price in currency units per kWh (e.g. $/kWh). Unknown units are assumed $/kWh."""
    value = to_float(state)
    if value is None:
        return None
    return value * _PRICE_TO_DOLLARS.get((unit or "$/kwh").replace(" ", "").lower(), 1.0)


def temperature_c(state: str | None, unit: str | None) -> float | None:
    """A temperature in °C, converting from °F if needed."""
    value = to_float(state)
    if value is None:
        return None
    if unit and unit.strip().upper() in ("°F", "F"):
        return round((value - 32) * 5 / 9, 1)
    return value


def is_on(state: str | None) -> bool:
    """Whether a binary sensor, switch, input boolean or group is on (or open)."""
    return str(state).lower() in ("on", "open", "true", "home")


def forecast_high_for_today(forecasts: list[dict], today: str) -> float | None:
    """Today's forecast high from a daily forecast list.

    `today` is the local date as YYYY-MM-DD; each forecast's `datetime` is ISO
    with an offset. Falls back to the first entry when none is dated today.
    `local_date` should already be applied by the caller where possible: entries
    may carry a `local_date` key that takes priority over parsing `datetime`.
    """
    if not forecasts:
        return None
    for entry in forecasts:
        date = entry.get("local_date") or str(entry.get("datetime", ""))[:10]
        if date == today:
            return to_float(entry.get("temperature"))
    return to_float(forecasts[0].get("temperature"))


def price_ahead(forecasts: list[dict], now: datetime, hours: float) -> tuple[float | None, datetime | None]:
    """The highest forecast price starting within `hours` of `now`, and when it starts.

    Reads the Amber format (`per_kwh`, `start_time`) and common alternatives
    (`price`/`value`, `start`/`datetime`). Prices are taken as $/kWh. `now` must be
    timezone-aware; the returned start time is too.
    """
    best: float | None = None
    best_at: datetime | None = None
    horizon = now + timedelta(hours=hours)
    for entry in forecasts or []:
        price = to_float(next((entry[k] for k in ("per_kwh", "price", "value") if k in entry), None))
        raw = next((entry[k] for k in ("start_time", "start", "datetime") if k in entry), None)
        try:
            start = datetime.fromisoformat(str(raw))
        except ValueError:
            continue
        if price is None or start.tzinfo is None or not now < start <= horizon:
            continue
        if best is None or price > best:
            best, best_at = price, start
    return best, best_at


def trend_per_hour(samples: list[tuple[float, float]], now: float, window_minutes: float) -> float | None:
    """Least-squares slope of (unix seconds, °C) samples in the window, in °C per hour.

    None until there are three samples covering at least two-thirds of the window.
    """
    recent = [(t, v) for t, v in samples if now - t <= window_minutes * 60]
    if len(recent) < 3 or recent[-1][0] - recent[0][0] < window_minutes * 40:
        return None
    n = len(recent)
    mean_t = sum(t for t, _ in recent) / n
    mean_v = sum(v for _, v in recent) / n
    var = sum((t - mean_t) ** 2 for t, _ in recent)
    if var == 0:
        return None
    slope = sum((t - mean_t) * (v - mean_v) for t, v in recent) / var
    return round(slope * 3600, 2)


def is_curtailed(state: str | None, attributes: dict | None = None) -> bool:
    """Whether a curtailment entity says solar is being curtailed.

    PowerSync's DC Solar Curtailment reads Active / Pending / Normal with a
    control_state attribute; a binary sensor or switch reads on/off.
    """
    if (attributes or {}).get("control_state") == "curtailed":
        return True
    return str(state).strip().lower() in {"active", "on", "curtailed", "true"}
