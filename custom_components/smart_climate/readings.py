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


_WIND_TO_KMH = {"km/h": 1.0, "kph": 1.0, "m/s": 3.6, "mph": 1.609344, "kn": 1.852, "kt": 1.852, "ft/s": 1.09728}


def wind_kmh(value: object, unit: str | None) -> float | None:
    """A wind speed in km/h. Unknown units are assumed km/h."""
    speed = to_float(value)
    if speed is None:
        return None
    return round(speed * _WIND_TO_KMH.get((unit or "km/h").strip().lower(), 1.0), 1)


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


def time_weighted_mean(samples: list[tuple[float, float]], now: float, window_minutes: float) -> float | None:
    """Mean of (unix seconds, value) samples over the last window, each held until the next.

    The sample in force at the start of the window counts from the window start. None
    with no samples; the latest sample alone when the window has no length yet.
    """
    if not samples:
        return None
    start = now - window_minutes * 60
    ordered = sorted(samples)
    before = [s for s in ordered if s[0] <= start]
    inside = [s for s in ordered if s[0] > start]
    points = ([(start, before[-1][1])] if before else []) + inside
    if not points:
        return None
    total = weight = 0.0
    for (t, v), nxt in zip(points, [p[0] for p in points[1:]] + [now], strict=True):
        span = max(nxt - t, 0.0)
        total += v * span
        weight += span
    return total / weight if weight > 0 else points[-1][1]


class Debounce:
    """A value that only changes once a new reading has held for `hold_seconds`."""

    def __init__(self, hold_seconds: float) -> None:
        self.hold_seconds = hold_seconds
        self.value: object = None
        self._pending: object = None
        self._since: float | None = None

    def update(self, raw: object, now: float) -> object:
        """Feed the latest reading; return the steady value."""
        if self.value is None or raw == self.value:
            self.value, self._pending, self._since = raw, None, None
        elif raw != self._pending:
            self._pending, self._since = raw, now
        elif self._since is not None and now - self._since >= self.hold_seconds:
            self.value, self._pending, self._since = raw, None, None
        return self.value

    @property
    def waiting(self) -> bool:
        """Whether a different reading is waiting to take over."""
        return self._since is not None


def is_stale(reported: datetime | None, now: datetime, minutes: float) -> bool:
    """True when a sensor hasn't reported for `minutes` (e.g. a meter that dropped off Wi-Fi).

    Some devices keep their last value rather than going unavailable, so a frozen reading
    has to be spotted by its age.
    """
    return reported is None or now - reported > timedelta(minutes=minutes)
