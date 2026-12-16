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
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_call_later, async_track_time_change
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .acload import AcLoadModel, learn_ac_load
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
        self.ac_load: AcLoadModel | None = None  # what the AC draws in each kind of plan period
        self.ac_load_status = "Not learned yet"
        self._store: Store = Store(hass, 1, f"{DOMAIN}.{controller.entry.entry_id}.house")

    async def async_load(self) -> None:
        saved = await self._store.async_load() or {}
        if model := saved.get("model"):
            self.model = HouseModel.from_dict(model)
        if fitted := saved.get("fitted_at"):
            self.fitted_at = dt_util.parse_datetime(fitted)
        self.status = saved.get("status", self.status)
        self.ac_load = AcLoadModel.from_dict(saved.get("ac_load"))
        self.ac_load_status = saved.get("ac_load_status", self.ac_load_status)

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
            "ac_load_status": self.ac_load_status,
        }

    def _saved(self) -> dict:
        """What the store keeps: the summary plus the AC load model (too big for attributes)."""
        return {**self.as_dict(), "ac_load": self.ac_load.as_dict() if self.ac_load else None}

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
        reg = er.async_get(self.hass)
        entry_id = self.controller.entry.entry_id
        plan_id = reg.async_get_entity_id("sensor", DOMAIN, f"{entry_id}_plan")
        control_id = reg.async_get_entity_id("switch", DOMAIN, f"{entry_id}_control")
        ids = [
            i
            for i in {
                climate_id,
                indoor_id,
                outdoor_id,
                weather_id,
                sun_id,
                curtail_id,
                power_id,
                plan_id,
                control_id,
                *windows,
            }
            if i
        ]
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

        if power_id:
            await self._learn_ac_load(
                series(power_id, lambda s: power_kw(s.state, unit(s))),
                series(plan_id, lambda s: s.state),
                series(control_id, lambda s: s.state),
                outside_pts,
                start,
                end,
            )
        else:
            self.ac_load_status = "No AC power sensor: using the typical share of the AC's draw"

        if not inside_pts or not outside_pts:
            self.status = "Not enough history yet"
            await self._store.async_save(self._saved())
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
            await self._store.async_save(self._saved())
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
        await self._store.async_save(self._saved())
        self.controller.schedule_evaluate(delay=1)

    async def _learn_ac_load(
        self,
        power_pts: list[tuple[float, object]],
        plan_pts: list[tuple[float, object]],
        control_pts: list[tuple[float, object]],
        outside_pts: list[tuple[float, object]],
        start: datetime,
        end: datetime,
    ) -> None:
        """Learn what the AC draws in each kind of plan period, and at each hour of the day."""
        if not power_pts:
            self.ac_load_status = "No AC power history yet"
            return
        first = max(min(t for t, _ in power_pts), start.timestamp())
        last = end.timestamp()
        grid = partial(resample, start=first, end=last, step=STEP_S)
        power, plan_kind, control, outside = grid(power_pts), grid(plan_pts), grid(control_pts), grid(outside_pts)
        # The plan's kind only counts while Smart Climate was in control of the AC.
        kinds = [
            k if isinstance(k, str) and k not in ("unknown", "unavailable") and (not control_pts or c == "on") else None
            for k, c in zip(plan_kind, control, strict=True)
        ]
        hours = [dt_util.as_local(dt_util.utc_from_timestamp(first + i * STEP_S)).hour for i in range(len(power))]
        days = (last - first) / 86400
        self.ac_load = await self.hass.async_add_executor_job(learn_ac_load, kinds, power, outside, hours, days)
        learned = sum(n for _, n in self.ac_load.by_kind.values())
        self.ac_load_status = f"Learned from {days:.1f} days of AC power history ({learned} quarter-hours with a plan)"
        _LOGGER.info("Smart Climate AC load: %s", self.ac_load_status)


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
