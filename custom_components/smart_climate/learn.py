"""The house model: how fast the house warms up with the AC off, learned from history.

With the AC off, the indoor temperature changes at

    dT/dt (°C/h) = loss × (outside − inside) + sun × solar_kW + offset

`loss` is how leaky the house is, `sun` how much each kW of sun on the roof
(Solcast's estimate of what the panels could make, which curtailment doesn't
cap) warms it, and `offset` covers people, appliances and the bias of the
AC's return-air sensor. Three numbers, fitted by least squares from the last
couple of weeks of history; refitted nightly.

Samples are taken only when the AC has been off for a while (the return-air
sensor rebounds after a run; fan only doesn't count as off) and the windows are shut.

With windows open the house follows the outside temperature faster, and faster
again in a breeze. That is learned separately, from the spans when the windows
were open, as two extra numbers on top of the shut-house fit:

    loss with windows open = loss + open_loss + open_wind × wind km/h

It is only used once both fits are good (`open_reliable`). No Home Assistant
imports: the HA layer passes in the history as (unix seconds, value) lists.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass

STEP_S = 15 * 60  # resample to 15 minutes
SPAN_STEPS = 2  # measure the rate over 30 minutes
SETTLE_STEPS = 3  # the AC must have been off 45 minutes before a sample
MIN_SAMPLES = 24  # six hours of usable data
MAX_RATE = 4.0  # °C/h; anything faster is a door, a sensor glitch or the AC


@dataclass
class HouseModel:
    """Fitted coefficients and how well they fit."""

    loss_per_h: float
    sun_per_h: float
    offset_per_h: float
    samples: int
    r2: float
    rmse: float
    days: float
    cool_kw: float | None = None  # typical AC draw while cooling
    # Windows open: extra loss, and extra loss per km/h of wind (None until learned).
    open_loss_per_h: float | None = None
    open_wind_per_h: float | None = None
    open_samples: int = 0
    open_r2: float | None = None
    open_rmse: float | None = None

    def loss(self, windows_open: bool = False, wind_kmh: float | None = None) -> float:
        """How leaky the house is now: the shut-house loss, plus the open-window terms once trusted."""
        if not windows_open or not self.open_reliable:
            return self.loss_per_h
        extra = (self.open_loss_per_h or 0.0) + (self.open_wind_per_h or 0.0) * (wind_kmh or 0.0)
        return max(self.loss_per_h, self.loss_per_h + extra)

    def drift(
        self,
        inside: float,
        outside: float | None,
        sun_kw: float | None,
        windows_open: bool = False,
        wind_kmh: float | None = None,
    ) -> float:
        """°C per hour with the AC off."""
        out = inside if outside is None else outside
        return self.loss(windows_open, wind_kmh) * (out - inside) + self.sun_per_h * (sun_kw or 0.0) + self.offset_per_h

    @property
    def reliable(self) -> bool:
        return self.samples >= MIN_SAMPLES and self.loss_per_h > 0 and self.r2 >= 0.2

    @property
    def open_reliable(self) -> bool:
        return (
            self.reliable
            and self.open_loss_per_h is not None
            and self.open_samples >= MIN_SAMPLES
            and self.open_r2 is not None
            and self.open_r2 >= 0.2
        )

    def as_dict(self) -> dict:
        return {**asdict(self), "reliable": self.reliable, "open_reliable": self.open_reliable}

    @classmethod
    def from_dict(cls, data: dict) -> HouseModel | None:
        try:
            return cls(**{k: data[k] for k in cls.__dataclass_fields__ if k in data})
        except (TypeError, KeyError):
            return None


def resample(points: list[tuple[float, object]], start: float, end: float, step: float = STEP_S) -> list:
    """Value in force at each step (the last change at or before it); None before the first."""
    points = sorted(points, key=lambda p: p[0])
    out, idx, current = [], 0, None
    t = start
    while t <= end:
        while idx < len(points) and points[idx][0] <= t:
            current = points[idx][1]
            idx += 1
        out.append(current)
        t += step
    return out


def warmup_samples(
    inside: list[float | None],
    outside: list[float | None],
    sun: list[float | None],
    ac_off: list[bool | None],
    windows_open: list[bool | None] | None = None,
    require_sun: bool = False,
) -> list[tuple[float, float, float]]:
    """(rate °C/h, outside − inside, sun kW) for each usable 30-minute span with the windows shut.

    With `require_sun`, spans where the sun reading is missing (e.g. solar output
    while curtailed, which is capped) are skipped rather than counted as no sun.
    """
    return [s[:3] for s in _spans(inside, outside, sun, ac_off, windows_open, None, False, require_sun)]


def open_window_samples(
    inside: list[float | None],
    outside: list[float | None],
    sun: list[float | None],
    ac_off: list[bool | None],
    windows_open: list[bool | None],
    wind: list[float | None] | None = None,
    require_sun: bool = False,
) -> list[tuple[float, float, float, float | None]]:
    """(rate, outside − inside, sun kW, wind km/h or None) for spans with a window open throughout."""
    return _spans(inside, outside, sun, ac_off, windows_open, wind, True, require_sun)


def _spans(inside, outside, sun, ac_off, windows_open, wind, want_open: bool, require_sun: bool) -> list:
    hours = SPAN_STEPS * STEP_S / 3600
    samples = []
    if want_open and not windows_open:
        return samples
    for i in range(SETTLE_STEPS, len(inside) - SPAN_STEPS):
        span = range(i - SETTLE_STEPS, i + SPAN_STEPS + 1)
        if not all(ac_off[j] for j in span):
            continue
        if want_open:
            if not all(windows_open[j] for j in span):
                continue
        elif windows_open and any(windows_open[j] for j in span):
            continue
        steps = range(i, i + SPAN_STEPS)
        if any(inside[j] is None or outside[j] is None for j in [*steps, i + SPAN_STEPS]):
            continue
        if require_sun and any(sun[j] is None for j in steps):
            continue
        rate = (inside[i + SPAN_STEPS] - inside[i]) / hours
        if abs(rate) > MAX_RATE:
            continue
        # The drivers averaged over the span the rate was measured across.
        gap = sum(outside[j] - inside[j] for j in steps) / SPAN_STEPS
        sun_kw = sum(sun[j] or 0.0 for j in steps) / SPAN_STEPS
        winds = [wind[j] for j in steps] if wind else []
        wind_kmh = sum(winds) / SPAN_STEPS if winds and all(w is not None for w in winds) else None
        samples.append((rate, gap, sun_kw, wind_kmh))
    return samples


def _solve3(m: list[list[float]], v: list[float]) -> list[float] | None:
    """Solve a 3×3 system by Gaussian elimination with partial pivoting."""
    a = [row[:] + [rhs] for row, rhs in zip(m, v, strict=True)]
    for col in range(3):
        pivot = max(range(col, 3), key=lambda r: abs(a[r][col]))
        if abs(a[pivot][col]) < 1e-12:
            return None
        a[col], a[pivot] = a[pivot], a[col]
        for r in range(3):
            if r != col:
                f = a[r][col] / a[col][col]
                a[r] = [x - f * y for x, y in zip(a[r], a[col], strict=True)]
    return [a[r][3] / a[r][r] for r in range(3)]


def fit(samples: list[tuple[float, float, float]], days: float = 0.0) -> HouseModel | None:
    """Least-squares fit of rate = loss·Δ + sun·S + offset. None when there's too little data."""
    if len(samples) < MIN_SAMPLES:
        return None
    sun_varies = len({round(s, 2) for _, _, s in samples}) > 1
    xs = [(d, s if sun_varies else 0.0, 1.0) for _, d, s in samples]
    ys = [r for r, _, _ in samples]
    xtx = [[sum(x[i] * x[j] for x in xs) for j in range(3)] for i in range(3)]
    xty = [sum(x[i] * y for x, y in zip(xs, ys, strict=True)) for i in range(3)]
    if not sun_varies:  # no sun data: fit loss and offset only
        xtx[1] = [0.0, 1.0, 0.0]
        xty[1] = 0.0
    coef = _solve3(xtx, xty)
    if coef is None:
        return None
    loss, sun, offset = coef
    pred = [loss * d + sun * s + offset for d, s, _ in xs]
    mean = sum(ys) / len(ys)
    ss_tot = sum((y - mean) ** 2 for y in ys)
    ss_res = sum((y - p) ** 2 for y, p in zip(ys, pred, strict=True))
    return HouseModel(
        loss_per_h=round(loss, 4),
        sun_per_h=round(sun, 4),
        offset_per_h=round(offset, 4),
        samples=len(samples),
        r2=round(1 - ss_res / ss_tot, 3) if ss_tot > 0 else 0.0,
        rmse=round((ss_res / len(ys)) ** 0.5, 3),
        days=round(days, 1),
    )


def fit_open(model: HouseModel, samples: list[tuple[float, float, float, float | None]]) -> HouseModel:
    """Learn the open-window terms on top of a shut-house fit; returns the model updated in place.

    What the shut-house model doesn't explain on open-window spans is put down to
    the extra air flow: residual = (open_loss + open_wind × wind) × (outside − inside).
    The wind term is fitted only when there is wind data that varies.
    """
    model.open_samples = len(samples)
    model.open_loss_per_h = model.open_wind_per_h = model.open_r2 = model.open_rmse = None
    if len(samples) < MIN_SAMPLES:
        return model
    winds = [w for *_, w in samples if w is not None]
    use_wind = len(winds) == len(samples) and len({round(w) for w in winds}) > 1
    ys, xs = [], []
    for rate, gap, sun_kw, wind in samples:
        base = model.loss_per_h * gap + model.sun_per_h * sun_kw + model.offset_per_h
        ys.append(rate - base)
        xs.append((gap, gap * (wind or 0.0) if use_wind else 0.0))
    a11 = sum(x[0] * x[0] for x in xs)
    a12 = sum(x[0] * x[1] for x in xs)
    a22 = sum(x[1] * x[1] for x in xs)
    b1 = sum(x[0] * y for x, y in zip(xs, ys, strict=True))
    b2 = sum(x[1] * y for x, y in zip(xs, ys, strict=True))
    det = a11 * a22 - a12 * a12
    if use_wind and abs(det) > 1e-9:
        k_open, k_wind = (b1 * a22 - b2 * a12) / det, (a11 * b2 - a12 * b1) / det
    elif a11 > 1e-9:
        k_open, k_wind = b1 / a11, 0.0
    else:
        return model  # inside and outside never differed: nothing to learn from
    rates = [r for r, *_ in samples]
    mean = sum(rates) / len(rates)
    pred = [r - y + k_open * x0 + k_wind * x1 for r, y, (x0, x1) in zip(rates, ys, xs, strict=True)]
    ss_tot = sum((r - mean) ** 2 for r in rates)
    ss_res = sum((r - p) ** 2 for r, p in zip(rates, pred, strict=True))
    model.open_loss_per_h = round(k_open, 4)
    model.open_wind_per_h = round(k_wind, 5)
    model.open_r2 = round(1 - ss_res / ss_tot, 3) if ss_tot > 0 else 0.0
    model.open_rmse = round((ss_res / len(rates)) ** 0.5, 3)
    return model


def typical_draw(power_kw: list[float | None], cooling: list[bool | None]) -> float | None:
    """Median AC draw while cooling and actually running (compressor or fan on)."""
    values = sorted(p for p, c in zip(power_kw, cooling, strict=False) if c and p is not None and p > 0.3)
    if len(values) < 8:
        return None
    return round(values[len(values) // 2], 2)


def predict(
    model: HouseModel,
    start_temp: float,
    start_ts: float,
    end_ts: float,
    outdoor_at: Callable[[float], float | None],
    sun_at: Callable[[float], float | None],
    limit_at: Callable[[float], tuple[float | None, float | None]] = lambda _: (None, None),
    step_s: float = STEP_S,
    cool_rate: float = 4.0,
    windows_open: bool = False,
    wind_at: Callable[[float], float | None] = lambda _: None,
) -> list[tuple[float, float]]:
    """Step the house forward. `limit_at(ts)` gives (cool_to, ceiling) for that moment.

    The house drifts by the model; while a run is cooling to `cool_to` (a pre-cool)
    the AC pulls it down at up to `cool_rate` °C/h and holds it there; above
    `ceiling` (the target being held, or the top of the range when coasting) the AC
    starts and brings it back. `windows_open` assumes the windows stay as they are
    now; the open-window terms apply only once they are trusted.
    """
    temp, ts, out = start_temp, start_ts, [(start_ts, round(start_temp, 2))]
    hours = step_s / 3600
    while ts < end_ts:
        cool_to, ceiling = limit_at(ts)
        temp += model.drift(temp, outdoor_at(ts), sun_at(ts), windows_open, wind_at(ts)) * hours
        for limit in (cool_to, ceiling):
            if limit is not None and temp > limit:
                temp = max(limit, temp - cool_rate * hours)
        ts += step_s
        out.append((ts, round(temp, 2)))
    return out
