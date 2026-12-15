"""Learns the house model from Home Assistant's own history, nightly.

Reads only the recorder; never calls an outside service. The fitting itself is
in `learn.py`.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from functools import partial
from typing import TYPE_CHECKING

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, State
from homeassistant.helpers.event import async_call_later, async_track_time_change
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    CONF_AC_POWER,
    CONF_CURTAILMENT,
    CONF_INDOOR_TEMP,
    CONF_OUTDOOR_TEMP,
    CONF_SOLAR_POTENTIAL,
    CONF_SOLAR_POWER,
    CONF_WEATHER,
    CONF_WINDOWS,
    DOMAIN,
)
from .learn import STEP_S, HouseModel, fit, fit_open, open_window_samples, resample, typical_draw, warmup_samples
from .readings import is_curtailed, is_on, power_kw, temperature_c, to_float, wind_kmh

if TYPE_CHECKING:
    from .controller import SmartClimateController

_LOGGER = logging.getLogger(__name__)

LEARN_DAYS = 30  # as much history as the recorder keeps (raise purge_keep_days to match)
FIRST_LEARN_DELAY_S = 120


class HouseLearner:
    """Keeps the fitted house model, refits it nightly and on start."""

    def __init__(self, hass: HomeAssistant, controller: SmartClimateController) -> None:
        self.hass = hass
        self.controller = controller
        self.model: HouseModel | None = None
        self.fitted_at: datetime | None = None
        self.status = "Not learned yet"
        self._store: Store = Store(hass, 1, f"{DOMAIN}.{controller.entry.entry_id}.house")

    async def async_load(self) -> None:
        saved = await self._store.async_load() or {}
        if model := saved.get("model"):
            self.model = HouseModel.from_dict(model)
        if fitted := saved.get("fitted_at"):
            self.fitted_at = dt_util.parse_datetime(fitted)
        self.status = saved.get("status", self.status)

    def schedule(self) -> list[CALLBACK_TYPE]:
        """Learn shortly after start, then every night at 03:15."""

        async def _learn(_now=None) -> None:
            await self.async_learn()

        return [
            async_call_later(self.hass, FIRST_LEARN_DELAY_S, _learn),
            async_track_time_change(self.hass, _learn, hour=3, minute=15, second=0),
        ]

    def as_dict(self) -> dict:
        return {
            "model": self.model.as_dict() if self.model else None,
            "fitted_at": self.fitted_at.isoformat() if self.fitted_at else None,
            "status": self.status,
        }

    async def _history(self, entity_ids: list[str], start: datetime, end: datetime) -> dict[str, list[State]]:
        from homeassistant.components.recorder import get_instance, history

        return await get_instance(self.hass).async_add_executor_job(
            partial(
                history.get_significant_states,
                self.hass,
                start,
                end,
                entity_ids,
                None,
                include_start_time_state=True,
                significant_changes_only=False,
                minimal_response=False,
                no_attributes=False,
            )
        )

    async def async_learn(self) -> None:
        """Fit the model to the last two weeks of history and save it."""
        if "recorder" not in self.hass.config.components:
            self.status = "No recorder: can't learn"
            return
        o = self.controller.options
        climate_id = self.controller.climate_id
        indoor_id = o.get(CONF_INDOOR_TEMP)
        outdoor_id = o.get(CONF_OUTDOOR_TEMP) or o.get(CONF_WEATHER)
        # The sun on the house: actual solar output, except while curtailed (capped then).
        # Solcast's live estimate updates too rarely to make a history; the UV index is
        # the fallback without a solar sensor.
        sun_id = o.get(CONF_SOLAR_POWER) or o.get(CONF_SOLAR_POTENTIAL)
        curtail_id = o.get(CONF_CURTAILMENT)
        power_id = o.get(CONF_AC_POWER)
        windows = o.get(CONF_WINDOWS) or []
        weather_id = o.get(CONF_WEATHER)
        ids = [i for i in {climate_id, indoor_id, outdoor_id, weather_id, sun_id, curtail_id, power_id, *windows} if i]
        end = dt_util.utcnow()
        start = end - timedelta(days=LEARN_DAYS)
        try:
            hist = await self._history(ids, start, end)
        except Exception as err:  # noqa: BLE001 - learning is optional
            _LOGGER.warning("Smart Climate couldn't read history to learn the house: %s", err)
            self.status = f"Couldn't read history: {err}"
            return

        def series(entity_id: str | None, value) -> list[tuple[float, object]]:
            return [(s.last_updated.timestamp(), value(s)) for s in hist.get(entity_id or "", [])]

        def unit(s: State) -> str | None:
            return s.attributes.get("unit_of_measurement")

        climate = series(climate_id, lambda s: s)
        if indoor_id:
            inside_pts = series(indoor_id, lambda s: temperature_c(s.state, unit(s)))
        else:
            inside_pts = [(t, to_float(s.attributes.get("current_temperature"))) for t, s in climate]
        if o.get(CONF_OUTDOOR_TEMP):
            outside_pts = series(outdoor_id, lambda s: temperature_c(s.state, unit(s)))
        else:
            outside_pts = series(outdoor_id, lambda s: to_float(s.attributes.get("temperature")))
        if sun_id:
            sun_pts = series(sun_id, lambda s: power_kw(s.state, unit(s)))
        else:  # no solar estimate: the weather's UV index stands in for the sun
            sun_pts = series(o.get(CONF_WEATHER), lambda s: to_float(s.attributes.get("uv_index")))
        off_pts = [(t, ac_off_for_learning(s.state)) for t, s in climate]
        cooling_pts = [(t, s.state == "cool") for t, s in climate]
        window_pts = sorted(p for w in windows for p in series(w, lambda s: is_on(s.state)))

        if not inside_pts or not outside_pts:
            self.status = "Not enough history yet"
            return
        first = max(min(t for t, _ in inside_pts), min(t for t, _ in outside_pts), start.timestamp())
        last = end.timestamp()
        grid = partial(resample, start=first, end=last, step=STEP_S)
        inside, outside, sun, ac_off = grid(inside_pts), grid(outside_pts), grid(sun_pts), grid(off_pts)
        if curtail_id and sun_id == o.get(CONF_SOLAR_POWER):
            curtailed = grid(series(curtail_id, lambda s: is_curtailed(s.state, dict(s.attributes))))
            sun = [None if c else v for v, c in zip(sun, curtailed, strict=True)]
        windows_open = None
        if window_pts:
            # Any window open at a step: resample each window then OR them.
            per_window = [grid(series(w, lambda s: is_on(s.state))) for w in windows]
            windows_open = [any(v for v in col if v) for col in zip(*per_window, strict=True)]
        days = (last - first) / 86400

        samples = await self.hass.async_add_executor_job(
            partial(warmup_samples, require_sun=any(v is not None for v in sun)),
            inside,
            outside,
            sun,
            ac_off,
            windows_open,
        )
        model = fit(samples, days)
        if model is not None and windows_open is not None:
            # Wind from the weather entity (met.no and the like give it as an attribute).
            wind = grid(
                series(
                    weather_id,
                    lambda s: wind_kmh(s.attributes.get("wind_speed"), s.attributes.get("wind_speed_unit")),
                )
            )
            open_samples = await self.hass.async_add_executor_job(
                partial(open_window_samples, require_sun=any(v is not None for v in sun)),
                inside,
                outside,
                sun,
                ac_off,
                windows_open,
                wind,
            )
            fit_open(model, open_samples)
        if model is None:
            self.status = f"Not enough AC-off history yet ({len(samples)} samples, need 24)"
            _LOGGER.info("Smart Climate: %s", self.status)
            return
        if power_id:
            power = grid(series(power_id, lambda s: power_kw(s.state, unit(s))))
            model.cool_kw = typical_draw(power, grid(cooling_pts))
        self.model = model
        self.fitted_at = dt_util.utcnow()
        self.status = (
            f"Learned from {model.samples} half-hours over {model.days:g} days (fit R² {model.r2:g})"
            if model.reliable
            else f"Learned, but the fit is weak (R² {model.r2:g}, {model.samples} samples); not used yet"
        )
        if windows_open is not None:
            self.status += f". {_open_status(model)}"
        _LOGGER.info("Smart Climate house model: %s", model)
        await self._store.async_save(self.as_dict())
        self.controller.schedule_evaluate(delay=1)


def ac_off_for_learning(state: str) -> bool | None:
    """Whether a climate state counts as "AC off" for the house model (None: unknown).

    Fan only doesn't count: it now runs while open windows block a cooling run, and
    stirring the house changes how fast it follows the outside, so it would muddy
    both the shut and the open-window fits. Those spans are left out.
    """
    if state in ("unavailable", "unknown"):
        return None
    return state == "off"


def _open_status(model: HouseModel) -> str:
    """How the open-window part of the fit went, in a sentence."""
    if model.open_loss_per_h is None:
        return f"Windows open: not enough history yet ({model.open_samples} half-hours, need 24)"
    fit = f"{model.open_samples} half-hours, R² {model.open_r2:g}"
    if model.open_reliable:
        return f"Windows open: learned from {fit}"
    return f"Windows open: learned, but not used yet ({fit})"
