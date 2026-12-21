"""The Smart Climate controller: reads entities, asks the engine, drives the AC."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import asdict, replace
from datetime import datetime, time, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_UNIT_OF_MEASUREMENT, SUN_EVENT_SUNRISE, SUN_EVENT_SUNSET
from homeassistant.core import CALLBACK_TYPE, Context, Event, EventStateChangedData, HomeAssistant, State, callback
from homeassistant.helpers.event import (
    async_call_later,
    async_track_point_in_time,
    async_track_state_change_event,
    async_track_time_change,
    async_track_time_interval,
)
from homeassistant.helpers.storage import Store
from homeassistant.helpers.sun import get_astral_event_date
from homeassistant.util import dt as dt_util

from .const import (
    CONF_AC_ENERGY,
    CONF_AC_POWER,
    CONF_BATTERY,
    CONF_BATTERY_INVERT,
    CONF_BATTERY_POWER,
    CONF_CLIMATE,
    CONF_CURTAILMENT,
    CONF_EXPORT_FORECAST,
    CONF_EXPORT_PRICE,
    CONF_GRID_INVERT,
    CONF_GRID_POWER,
    CONF_IMPORT_PRICE,
    CONF_INDOOR_TEMP,
    CONF_INTERVAL_MINUTES,
    CONF_MANUAL_HOLD_MINUTES,
    CONF_NIGHT,
    CONF_NOTIFY,
    CONF_OUTDOOR_TEMP,
    CONF_PRICE_FORECAST,
    CONF_PRICE_SPIKE,
    CONF_SOLAR_FORECAST,
    CONF_SOLAR_POTENTIAL,
    CONF_SOLAR_POWER,
    CONF_WEATHER,
    CONF_WINDOW_DELAY_SECONDS,
    CONF_WINDOWS,
    DEBOUNCE_SECONDS,
    DEFAULT_INTERVAL_MINUTES,
    DEFAULT_MANUAL_HOLD_MINUTES,
    DEFAULT_OFF_TIME,
    DEFAULT_WINDOW_DELAY_SECONDS,
    DOMAIN,
    FORECAST_REFRESH_MINUTES,
    NOTIFY_RULES,
    STORAGE_VERSION,
    WINDOW_BLOCK_NOTIFY_SECONDS,
)
from .engine import STORE_COOL_RULES, Action, Decision, HvacMode, Inputs, Rule, Settings, decide
from .house import HouseLearner
from .learn import predict
from .plan import build_slots, plan
from .readings import (
    Debounce,
    forecast_high_for_today,
    is_curtailed,
    is_on,
    is_stale,
    power_kw,
    price_ahead,
    price_per_kwh,
    temperature_c,
    time_weighted_mean,
    to_float,
    trend_per_hour,
    wind_kmh,
)
from .tracker import AcState, CommandTracker

_LOGGER = logging.getLogger(__name__)

PRICE_SMOOTH_MINUTES = 30  # decide on a half-hour average, not each 5-minute price
POWER_SMOOTH_MINUTES = 5  # battery and grid flows, averaged
CURTAIL_HOLD_SECONDS = 180  # curtailment must hold this long before it counts
METER_STALE_MINUTES = 30  # an AC meter silent this long is treated as offline

# Fan speeds the engine asks for, and what to use on units without them.
FAN_FALLBACKS = {"focus": ["focus", "high"], "high": ["high"], "medium": ["medium", "auto"], "auto": ["auto"]}

HEATING_COOLING = {"cool", "heat", "heat_cool", "dry"}


class SmartClimateController:
    """Owns the state of one Smart Climate config entry."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.options: dict[str, Any] = {**entry.data, **entry.options}
        self.climate_id: str = self.options[CONF_CLIMATE]

        self.enabled = False
        self.settings = Settings()
        self.tracker = CommandTracker()
        self.owns_ac = False
        self.hold_until: datetime | None = None
        self.evening_off = True
        self.off_time: time = time.fromisoformat(DEFAULT_OFF_TIME)
        self._off_timer: CALLBACK_TYPE | None = None

        self.last_inputs: Inputs | None = None
        self.last_decision: Decision | None = None
        self.last_applied: str | None = None
        self.last_evaluated: datetime | None = None

        self._forecast_high: float | None = None
        self._forecast_date: str | None = None
        self._forecast_fetched: datetime | None = None
        self._hourly: list[tuple[datetime, float]] = []
        self._hourly_wind: list[tuple[datetime, float]] = []  # km/h
        self._hourly_fetched: datetime | None = None
        self.plan_rows: list[dict] = []
        self.plan_windows: list[dict] = []
        self.plan_generated: datetime | None = None
        self._indoor_samples: list[tuple[float, float]] = []
        self.house = HouseLearner(hass, self)
        self.today: dict[str, Any] = {"date": None, "kwh": 0.0, "cost": 0.0, "free_kwh": 0.0}
        self._energy_last: float | None = None
        self.ac_meter_stale = False
        self._store_cool_ts: float | None = None
        self.predicted: list[tuple[float, float]] = []
        self.run_started: datetime | None = None
        self._price_samples: list[tuple[float, float]] = []
        self._battery_samples: list[tuple[float, float]] = []
        self._grid_samples: list[tuple[float, float]] = []
        self._curtailed = Debounce(CURTAIL_HOLD_SECONDS)

        self._store: Store = Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}")
        self._unsubs: list[CALLBACK_TYPE] = []
        self._debounce: CALLBACK_TYPE | None = None
        self._hold_timer: CALLBACK_TYPE | None = None
        self._window_timer: CALLBACK_TYPE | None = None
        self._window_warned = False
        self._listeners: list[Callable[[], None]] = []
        self._own_contexts: list[str] = []
        self._notified_rule: Rule | None = None
        self._window_block_since: float | None = None  # when an open window started blocking a run
        self._window_block_notified = False  # asked to close the windows this open-window episode

    # ------------------------------------------------------------------ setup

    @property
    def input_entities(self) -> list[str]:
        """Every entity whose change should trigger a re-evaluation."""
        ids = [
            self.options.get(key)
            for key in (
                CONF_INDOOR_TEMP,
                CONF_IMPORT_PRICE,
                CONF_EXPORT_PRICE,
                CONF_PRICE_SPIKE,
                CONF_GRID_POWER,
                CONF_SOLAR_POWER,
                CONF_BATTERY,
                CONF_BATTERY_POWER,
                CONF_CURTAILMENT,
                CONF_PRICE_FORECAST,
                CONF_OUTDOOR_TEMP,
            )
        ]
        ids += self.options.get(CONF_WINDOWS) or []
        ids += self.options.get(CONF_NIGHT) or []
        return [i for i in ids if i]

    async def async_start(self) -> None:
        """Restore saved state and start listening."""
        saved = await self._store.async_load() or {}
        self.owns_ac = bool(saved.get("owns_ac", False))
        if hold := saved.get("hold_until"):
            parsed = dt_util.parse_datetime(hold)
            if parsed and parsed > dt_util.utcnow():
                self.hold_until = parsed
                self._schedule_hold_end()
        if cmd := saved.get("last_command"):
            self.tracker.record(cmd["mode"], cmd.get("setpoint"), cmd.get("fan"), cmd.get("at", 0))
        if (today := saved.get("today")) and today.get("date") == dt_util.now().date().isoformat():
            self.today = today
        self._energy_last = to_float(saved.get("energy_last"))
        # Kept across restarts so a restart with the windows still open doesn't ask again.
        self._window_block_notified = bool(saved.get("window_block_notified", False))
        await self.house.async_load()

        # Only the decision-relevant inputs; noisy power sensors are read on the timer.
        triggers = [
            self.options.get(CONF_IMPORT_PRICE),
            self.options.get(CONF_PRICE_SPIKE),
            *(self.options.get(CONF_WINDOWS) or []),
            *(self.options.get(CONF_NIGHT) or []),
        ]
        triggers = [t for t in triggers if t]
        if triggers:
            self._unsubs.append(async_track_state_change_event(self.hass, triggers, self._on_input_change))
        self._unsubs.append(async_track_state_change_event(self.hass, [self.climate_id], self._on_climate_change))
        if windows := self.options.get(CONF_WINDOWS):
            self._unsubs.append(async_track_state_change_event(self.hass, windows, self._on_window_change))
        interval = timedelta(minutes=self.options.get(CONF_INTERVAL_MINUTES, DEFAULT_INTERVAL_MINUTES))
        self._unsubs.append(async_track_time_interval(self.hass, self._on_interval, interval))
        self._schedule_off_time()
        self._unsubs.extend(self.house.schedule())

    async def async_stop(self) -> None:
        """Stop listening and save state."""
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        for timer in (self._debounce, self._hold_timer, self._window_timer, self._off_timer):
            if timer:
                timer()
        await self._async_save()

    async def _async_save(self) -> None:
        cmd = self.tracker.last
        await self._store.async_save(
            {
                "owns_ac": self.owns_ac,
                "hold_until": self.hold_until.isoformat() if self.hold_until else None,
                "last_command": asdict(cmd) if cmd else None,
                "today": self.today,
                "energy_last": self._energy_last,
                "window_block_notified": self._window_block_notified,
            }
        )

    # ------------------------------------------------------------ listeners

    def add_listener(self, update: Callable[[], None]) -> Callable[[], None]:
        """Register an entity to be told when the controller's state changes."""
        self._listeners.append(update)

        def remove() -> None:
            if update in self._listeners:
                self._listeners.remove(update)

        return remove

    @callback
    def _notify_listeners(self) -> None:
        for update in list(self._listeners):
            update()

    @callback
    def _on_input_change(self, event: Event[EventStateChangedData]) -> None:
        self.schedule_evaluate()

    async def _on_interval(self, now: datetime) -> None:
        await self.async_evaluate()

    @callback
    def schedule_evaluate(self, delay: float = DEBOUNCE_SECONDS) -> None:
        """Evaluate soon, batching bursts of changes."""
        if self._debounce:
            self._debounce()

        async def _run(_now: datetime) -> None:
            self._debounce = None
            await self.async_evaluate()

        self._debounce = async_call_later(self.hass, delay, _run)

    # ------------------------------------------------------------ settings

    async def async_set_enabled(self, enabled: bool) -> None:
        """Turn Smart Climate's control of the AC on or off."""
        self.enabled = enabled
        self._notified_rule = None
        if not enabled:
            self.owns_ac = False
            self.tracker.forget()
            self._clear_hold()
        await self._async_save()
        self._notify_listeners()
        if enabled:
            await self.async_evaluate()

    def set_setting(self, key: str, value: float | bool) -> None:
        """Change one engine setting (from a number or switch entity)."""
        self.settings = replace(self.settings, **{key: value if isinstance(value, bool) else float(value)})
        self.schedule_evaluate(delay=1)

    @callback
    def set_off_time(self, value: time) -> None:
        """Change the evening off time (from the time entity)."""
        self.off_time = value
        self._schedule_off_time()
        self.schedule_evaluate(delay=1)

    @callback
    def set_evening_off(self, enabled: bool) -> None:
        """Turn the evening off time on or off (from its switch)."""
        self.evening_off = enabled
        self.schedule_evaluate(delay=1)

    @callback
    def _schedule_off_time(self) -> None:
        if self._off_timer:
            self._off_timer()
            self._off_timer = None
        if not self._unsubs:
            return  # not started yet; async_start schedules it
        self._off_timer = async_track_time_change(
            self.hass, self._on_off_time, hour=self.off_time.hour, minute=self.off_time.minute, second=0
        )

    async def _on_off_time(self, now: datetime) -> None:
        """At the evening off time, switch the AC off whoever started it."""
        if not (self.enabled and self.evening_off):
            return
        await self.async_evaluate()
        climate = self._state(self.climate_id)
        if climate is None or climate.state in ("off", "unavailable", "unknown"):
            return
        if self.last_decision and self.last_decision.rule == Rule.PAID_TO_IMPORT:
            return  # still being paid to run it
        self._clear_hold()
        self.tracker.record("off", None, None, dt_util.utcnow().timestamp())
        await self._call("climate", "set_hvac_mode", {"hvac_mode": "off"})
        self.owns_ac = False
        self.last_applied = "off (evening)"
        await self._async_save()
        self._notify_listeners()
        await self._async_notify("Smart Climate", f"It's {self.off_time:%H:%M}: switched the AC off for the evening.")

    def after_off_time(self, when: datetime | None = None) -> bool:
        """Between the evening off time and sunrise (now, or at `when`)."""
        if not self.evening_off:
            return False
        local = dt_util.as_local(when) if when else dt_util.now()
        if local.time() >= self.off_time:
            return True
        sunrise = get_astral_event_date(self.hass, SUN_EVENT_SUNRISE, local.date())
        return sunrise is not None and local < sunrise

    def is_daylight(self, when: datetime) -> bool:
        """Between sunrise and sunset, so solar may be spare."""
        day = dt_util.as_local(when).date()
        sunrise = get_astral_event_date(self.hass, SUN_EVENT_SUNRISE, day)
        sunset = get_astral_event_date(self.hass, SUN_EVENT_SUNSET, day)
        if sunrise is None or sunset is None:
            return True
        return sunrise + timedelta(minutes=30) <= when <= sunset - timedelta(minutes=30)

    async def async_resume(self) -> None:
        """End a manual-override pause now."""
        self._clear_hold()
        await self._async_save()
        self._notify_listeners()
        await self.async_evaluate()

    # ------------------------------------------------------------- inputs

    def _state(self, entity_id: str | None) -> State | None:
        return self.hass.states.get(entity_id) if entity_id else None

    def _unit(self, state: State | None) -> str | None:
        return state.attributes.get(ATTR_UNIT_OF_MEASUREMENT) if state else None

    async def _async_forecast_high(self) -> float | None:
        weather = self.options.get(CONF_WEATHER)
        if not weather:
            return None
        today = dt_util.now().date().isoformat()
        fresh = self._forecast_fetched and dt_util.utcnow() - self._forecast_fetched < timedelta(
            minutes=FORECAST_REFRESH_MINUTES
        )
        if fresh and self._forecast_date == today:
            return self._forecast_high
        try:
            response = await self.hass.services.async_call(
                "weather",
                "get_forecasts",
                {"entity_id": weather, "type": "daily"},
                blocking=True,
                return_response=True,
            )
        except Exception as err:  # noqa: BLE001 - a missing forecast must not stop control
            _LOGGER.debug("Forecast unavailable from %s: %s", weather, err)
            return self._forecast_high if self._forecast_date == today else None
        forecasts = ((response or {}).get(weather) or {}).get("forecast") or []
        for entry in forecasts:
            parsed = dt_util.parse_datetime(str(entry.get("datetime", "")))
            if parsed:
                entry["local_date"] = dt_util.as_local(parsed).date().isoformat()
        latest = forecast_high_for_today(forecasts, today)
        # Later in the day, weather services report the high for the rest of the
        # day only (16 °C at 11 pm after a 25 °C afternoon). Keep the day's highest
        # so a mild evening doesn't look like heating season.
        earlier = self._forecast_high if self._forecast_date == today else None
        self._forecast_high = max((v for v in (earlier, latest) if v is not None), default=None)
        self._forecast_date = today
        self._forecast_fetched = dt_util.utcnow()
        return self._forecast_high

    async def _async_hourly(self) -> list[tuple[datetime, float]]:
        """Hourly outdoor temperature forecast, refreshed every half hour."""
        weather = self.options.get(CONF_WEATHER)
        if not weather:
            return []
        if self._hourly_fetched and dt_util.utcnow() - self._hourly_fetched < timedelta(
            minutes=FORECAST_REFRESH_MINUTES
        ):
            return self._hourly
        try:
            response = await self.hass.services.async_call(
                "weather",
                "get_forecasts",
                {"entity_id": weather, "type": "hourly"},
                blocking=True,
                return_response=True,
            )
        except Exception as err:  # noqa: BLE001 - the plan is optional
            _LOGGER.debug("Hourly forecast unavailable from %s: %s", weather, err)
            return self._hourly
        hourly, winds = [], []
        state = self._state(weather)
        wind_unit = state.attributes.get("wind_speed_unit") if state else None
        for entry in ((response or {}).get(weather) or {}).get("forecast") or []:
            when = dt_util.parse_datetime(str(entry.get("datetime", "")))
            temp = to_float(entry.get("temperature"))
            if when and temp is not None:
                hourly.append((when, temp))
            if when and (wind := wind_kmh(entry.get("wind_speed"), wind_unit)) is not None:
                winds.append((when, wind))
        self._hourly = sorted(hourly)
        self._hourly_wind = sorted(winds)
        self._hourly_fetched = dt_util.utcnow()
        return self._hourly

    def _outdoor_at(self, when: datetime) -> float | None:
        """The hourly forecast temperature for the hour containing `when`."""
        best = None
        for start, temp in self._hourly:
            if start <= when:
                best = temp
            else:
                break
        if best is None and self.last_inputs:
            return self.last_inputs.outdoor_c
        return best

    def _wind_now(self) -> float | None:
        """The weather entity's current wind speed in km/h."""
        state = self._state(self.options.get(CONF_WEATHER))
        if state is None:
            return None
        return wind_kmh(state.attributes.get("wind_speed"), state.attributes.get("wind_speed_unit"))

    def _wind_at(self, ts: float) -> float | None:
        """The hourly forecast wind (km/h) for the hour containing `ts`; the current wind before it."""
        best = None
        for start, wind in self._hourly_wind:
            if start.timestamp() <= ts:
                best = wind
            else:
                break
        return self._wind_now() if best is None else best

    def _forecast_high_for(self, when: datetime) -> float | None:
        day = dt_util.as_local(when).date()
        temps = [t for start, t in self._hourly if dt_util.as_local(start).date() == day]
        if day == dt_util.now().date() and self._forecast_high is not None:
            temps.append(self._forecast_high)
        return max(temps) if temps else None

    def _solar_series(self) -> tuple[float, list[float]] | None:
        """PowerSync's Solcast forecast as (start unix seconds, 5-minute kW values). Never calls Solcast."""
        state = self._state(self.options.get(CONF_SOLAR_FORECAST))
        if state is None:
            return None
        values = state.attributes.get("raw_forecast_values_kw") or state.attributes.get("forecast_values_kw")
        if not isinstance(values, list) or not values:
            return None
        start = state.last_updated.timestamp() // 300 * 300
        return start, [to_float(v) or 0.0 for v in values]

    def _sun_at(self, when: datetime | float) -> float | None:
        """Forecast solar potential (kW) at a time; the live estimate before the forecast starts."""
        ts = when.timestamp() if isinstance(when, datetime) else when
        series = self._solar_series()
        if series is None:
            return None
        start, values = series
        idx = int((ts - start) // 300)
        if idx < 0:
            potential = self._state(self.options.get(CONF_SOLAR_POTENTIAL))
            return power_kw(potential.state, self._unit(potential)) if potential else values[0]
        return values[idx] if idx < len(values) else 0.0

    def _predict(self, inputs: Inputs, rows: list[dict]) -> list[tuple[float, float]]:
        """The house's temperature through the plan, if the model is good enough."""
        model = self.house.model
        if model is None or not model.reliable or inputs.indoor_c is None or not rows:
            return []
        limits: list[tuple[float, float, float | None, float | None]] = []
        high = self.settings.day_max_c
        for row in rows:
            start = dt_util.parse_datetime(row["start"]).timestamp()
            end = dt_util.parse_datetime(row["end"]).timestamp()
            kind, setpoint = row["kind"], row["setpoint"]
            cool_to = setpoint if kind in ("pre_cool", "blast") else None
            ceiling = setpoint + 0.5 if kind == "hold" and setpoint is not None else high if kind == "coast" else None
            limits.append((start, end, cool_to, ceiling))

        def limit_at(ts: float) -> tuple[float | None, float | None]:
            for start, end, cool_to, ceiling in limits:
                if start <= ts < end:
                    return cool_to, ceiling
            return None, None

        def outdoor_at(ts: float) -> float | None:
            return self._outdoor_at(dt_util.utc_from_timestamp(ts))

        return predict(
            model,
            inputs.indoor_c,
            limits[0][0],
            limits[-1][1],
            outdoor_at,
            lambda ts: self._sun_at(ts),
            limit_at,
            windows_open=inputs.window_open,
            wind_at=self._wind_at,
        )

    def _track_energy(self, inputs: Inputs) -> None:
        """Add the AC's energy since the last reading to today's totals, valued at what it cost."""
        meter = self._state(self.options.get(CONF_AC_ENERGY))
        reading = to_float(meter.state) if meter else None
        today = dt_util.now().date().isoformat()
        if self.today.get("date") != today:
            self.today = {"date": today, "kwh": 0.0, "cost": 0.0, "free_kwh": 0.0}
        if meter is not None and self._meter_stale(meter):
            # A frozen meter: when it comes back, the jump spans an unknown stretch
            # at unknown prices, so start counting afresh rather than price it now.
            self._energy_last = None
            return
        if reading is None:
            return
        last, self._energy_last = self._energy_last, reading
        if last is None or not 0 <= reading - last < 5:
            return  # first reading, a meter reset or a gap
        kwh = reading - last
        if inputs.curtailed:
            price = 0.0  # solar that would have been thrown away
        elif inputs.grid_kw > 0.05:
            now_price = inputs.import_price if inputs.import_price_now is None else inputs.import_price_now
            price = max(now_price, 0.0)  # billed on the 5-minute price
        else:
            price = max(inputs.export_price, 0.0)  # solar or battery that could have been exported
        self.today["kwh"] = round(self.today["kwh"] + kwh, 3)
        self.today["cost"] = round(self.today["cost"] + kwh * price, 4)
        if price == 0:
            self.today["free_kwh"] = round(self.today["free_kwh"] + kwh, 3)

    async def async_build_plan(self, inputs: Inputs) -> None:
        """Project the next day from the price and weather forecasts."""
        o = self.options
        imports = self._state(o.get(CONF_PRICE_FORECAST))
        if imports is None:
            self.plan_rows, self.plan_windows = [], []
            return
        exports = self._state(o.get(CONF_EXPORT_FORECAST))
        await self._async_hourly()
        slots = build_slots(
            imports.attributes.get("forecasts") or [],
            (exports.attributes.get("forecasts") or []) if exports else [],
            dt_util.utcnow(),
            outdoor_at=self._outdoor_at,
            is_daylight=self.is_daylight,
            is_evening=self.after_off_time,
            solar_at=self._sun_at,
        )
        rows, windows = plan(
            slots,
            inputs,
            self.settings,
            forecast_high_for=self._forecast_high_for,
            fmt_time=lambda t: f"{dt_util.as_local(t):%H:%M}",
        )
        self.predicted = self._predict(inputs, rows)
        if self.predicted:
            path = dict(self.predicted)
            times = sorted(path)

            def temp_at(iso: str) -> float | None:
                ts = dt_util.parse_datetime(iso).timestamp()
                earlier = [t for t in times if t <= ts]
                return path[earlier[-1]] if earlier else None

            for row in rows:
                row["predicted"] = temp_at(row["end"])
        cool_kw = self.house.model.cool_kw if self.house.model else None
        window_dicts = []
        for w in windows:
            d = w.as_dict()
            if self.predicted:
                d["predicted"] = {"start": temp_at(d["start"]), "end": temp_at(d["end"])}
            if cool_kw and w.kind.value in ("pre_cool", "blast"):
                kwh = cost = 0.0
                for row in rows:
                    if row["kind"] == w.kind.value and d["start"] <= row["start"] < d["end"]:
                        hours = (
                            dt_util.parse_datetime(row["end"]) - dt_util.parse_datetime(row["start"])
                        ).total_seconds() / 3600
                        free = (row["export"] is not None and row["export"] < 0) or (
                            inputs.curtailed and row is rows[0]
                        )
                        kwh += cool_kw * hours
                        cost += 0.0 if free else cool_kw * hours * max(row["import"] or 0.0, 0.0)
                d["estimate"] = {"kwh": round(kwh, 1), "cost": round(cost, 2)}
            window_dicts.append(d)
        self.plan_rows = rows
        self.plan_windows = window_dicts
        self.plan_generated = dt_util.utcnow()

    async def async_gather_inputs(self) -> Inputs:
        """Read every configured entity into an engine snapshot."""
        o = self.options
        climate = self._state(self.climate_id)
        indoor_state = self._state(o.get(CONF_INDOOR_TEMP))
        if indoor_state is not None:
            indoor = temperature_c(indoor_state.state, self._unit(indoor_state))
        else:
            indoor = to_float(climate.attributes.get("current_temperature")) if climate else None

        try:
            mode = HvacMode(climate.state) if climate else HvacMode.OFF
        except ValueError:
            mode = HvacMode.OFF

        imp = self._state(o.get(CONF_IMPORT_PRICE))
        exp = self._state(o.get(CONF_EXPORT_PRICE))
        grid = self._state(o.get(CONF_GRID_POWER))
        solar = self._state(o.get(CONF_SOLAR_POWER))
        battery = self._state(o.get(CONF_BATTERY))
        battery_power = self._state(o.get(CONF_BATTERY_POWER))
        curtailment = self._state(o.get(CONF_CURTAILMENT))
        ac_power = self._state(o.get(CONF_AC_POWER))
        energy_meter = self._state(o.get(CONF_AC_ENERGY))
        self.ac_meter_stale = any(m is not None and self._meter_stale(m) for m in (ac_power, energy_meter))
        if ac_power is not None and self._meter_stale(ac_power):
            ac_power = None  # e.g. the meter dropped off Wi-Fi and kept its last reading
        forecast = self._state(o.get(CONF_PRICE_FORECAST))
        spike = self._state(o.get(CONF_PRICE_SPIKE))
        outdoor = self._state(o.get(CONF_OUTDOOR_TEMP))
        if outdoor is None and (weather := self._state(o.get(CONF_WEATHER))):
            outdoor_c = to_float(weather.attributes.get("temperature"))
        else:
            outdoor_c = temperature_c(outdoor.state, self._unit(outdoor)) if outdoor else None

        defaults = Inputs(indoor_c=None)
        import_price = price_per_kwh(imp.state, self._unit(imp)) if imp else None
        export_price = price_per_kwh(exp.state, self._unit(exp)) if exp else None
        grid_kw = power_kw(grid.state, self._unit(grid), bool(o.get(CONF_GRID_INVERT))) if grid else None
        solar_kw = power_kw(solar.state, self._unit(solar)) if solar else None
        battery_kw = (
            power_kw(battery_power.state, self._unit(battery_power), bool(o.get(CONF_BATTERY_INVERT)))
            if battery_power
            else None
        )
        ahead_max, ahead_at = (
            price_ahead(forecast.attributes.get("forecasts") or [], dt_util.utcnow(), self.settings.lookahead_h)
            if forecast
            else (None, None)
        )

        now_ts = dt_util.utcnow().timestamp()
        steady_price = self._steady(self._price_samples, import_price, now_ts, PRICE_SMOOTH_MINUTES)
        steady_battery = self._steady(self._battery_samples, battery_kw, now_ts, POWER_SMOOTH_MINUTES)
        steady_grid = self._steady(self._grid_samples, grid_kw, now_ts, POWER_SMOOTH_MINUTES)
        raw_curtailed = is_curtailed(curtailment.state, dict(curtailment.attributes)) if curtailment else False
        curtailed = bool(self._curtailed.update(raw_curtailed, now_ts))
        if self._curtailed.waiting:
            self.schedule_evaluate(CURTAIL_HOLD_SECONDS + 5)
        off_minutes = (
            (dt_util.utcnow() - climate.last_changed).total_seconds() / 60
            if climate is not None and mode in (HvacMode.OFF, HvacMode.FAN_ONLY)
            else None
        )
        if indoor is not None:
            self._indoor_samples = [(t, v) for t, v in self._indoor_samples if now_ts - t <= 3600]
            self._indoor_samples.append((now_ts, indoor))
        if not self.owns_ac or mode in (None, HvacMode.OFF, HvacMode.FAN_ONLY):
            self.run_started = None
        elif self.run_started is None:
            self.run_started = dt_util.utcnow()  # e.g. after a restart: count from now
        run_minutes = (dt_util.utcnow() - self.run_started).total_seconds() / 60 if self.run_started else None
        if not self.owns_ac or mode != HvacMode.COOL:
            self._store_cool_ts = None
        store_cool_minutes_ago = (now_ts - self._store_cool_ts) / 60 if self._store_cool_ts is not None else None
        open_windows = [s for s in map(self._state, o.get(CONF_WINDOWS) or []) if s and is_on(s.state)]
        window_open_minutes = (
            max((dt_util.utcnow() - s.last_changed).total_seconds() / 60 for s in open_windows)
            if open_windows
            else None
        )

        return Inputs(
            curtailed=curtailed,
            off_minutes=off_minutes,
            import_price_now=import_price,
            store_cool_minutes_ago=store_cool_minutes_ago,
            window_open_minutes=window_open_minutes,
            ac_kw=power_kw(ac_power.state, self._unit(ac_power)) if ac_power else None,
            fan_mode=climate.attributes.get("fan_mode") if climate else None,
            trend_c_per_h=trend_per_hour(self._indoor_samples, now_ts, self.settings.runaway_minutes),
            run_minutes=run_minutes,
            indoor_c=indoor,
            hvac_mode=mode,
            import_price=steady_price if steady_price is not None else defaults.import_price,
            export_price=export_price if export_price is not None else defaults.export_price,
            grid_kw=steady_grid if steady_grid is not None else 0.0,
            solar_kw=solar_kw if solar_kw is not None else 0.0,
            battery_pct=to_float(battery.state) if battery else None,
            price_spike=is_on(spike.state) if spike else False,
            window_open=any(is_on(s.state) for s in map(self._state, o.get(CONF_WINDOWS) or []) if s),
            night=any(is_on(s.state) for s in map(self._state, o.get(CONF_NIGHT) or []) if s),
            forecast_high_c=await self._async_forecast_high(),
            outdoor_c=outdoor_c,
            owns_ac=self.owns_ac,
            battery_kw=steady_battery if steady_battery is not None else 0.0,
            after_off_time=self.after_off_time(),
            price_ahead_max=ahead_max,
            price_ahead_at=f"{dt_util.as_local(ahead_at):%H:%M}" if ahead_at else None,
        )

    @staticmethod
    def _meter_stale(state: State) -> bool:
        reported = getattr(state, "last_reported", None) or state.last_updated
        return is_stale(reported, dt_util.utcnow(), METER_STALE_MINUTES)

    @staticmethod
    def _steady(samples: list[tuple[float, float]], value: float | None, now_ts: float, minutes: float) -> float | None:
        """Add the latest reading to `samples` and return the average over `minutes`."""
        if value is not None and (not samples or samples[-1][1] != value or now_ts - samples[-1][0] > 60):
            samples.append((now_ts, value))
        keep_from = now_ts - minutes * 60
        while len(samples) > 1 and samples[1][0] <= keep_from:
            samples.pop(0)
        mean = time_weighted_mean(samples, now_ts, minutes)
        return round(mean, 4) if mean is not None else None

    # ------------------------------------------------------------ decisions

    @property
    def on_hold(self) -> bool:
        return self.hold_until is not None and self.hold_until > dt_util.utcnow()

    async def async_evaluate(self) -> None:
        """Decide, and act if Smart Climate is enabled and not paused."""
        inputs = await self.async_gather_inputs()
        decision = decide(inputs, self.settings)
        self.last_inputs, self.last_decision = inputs, decision
        if (
            decision.action == Action.RUN
            and decision.rule.value in STORE_COOL_RULES
            and decision.mode == HvacMode.COOL
            and not decision.details.get("held")
        ):
            self._store_cool_ts = dt_util.utcnow().timestamp()
        self.last_evaluated = dt_util.utcnow()
        self._track_energy(inputs)
        try:
            await self.async_build_plan(inputs)
        except Exception:  # noqa: BLE001 - the plan is for display; never let it stop control
            _LOGGER.exception("Could not build the Smart Climate plan")

        if self.enabled and not self.on_hold:
            await self._async_apply(decision, inputs)
            if decision.rule != self._notified_rule:
                self._notified_rule = decision.rule
                await self._async_notify_decision(decision, inputs)
            await self._async_check_window_block(decision, inputs)
        self._notify_listeners()

    def _context(self) -> Context:
        ctx = Context()
        self._own_contexts = [*self._own_contexts[-19:], ctx.id]
        return ctx

    async def _async_apply(self, d: Decision, i: Inputs) -> None:
        climate = self._state(self.climate_id)
        if climate is None or climate.state in ("unavailable", "unknown"):
            return
        now = dt_util.utcnow().timestamp()

        if d.action == Action.RUN and d.mode is not None:
            setpoint = climate.attributes.get("temperature")
            fan = climate.attributes.get("fan_mode")
            fan_modes = climate.attributes.get("fan_modes") or []
            want_fan = next((f for f in FAN_FALLBACKS.get(d.fan, [d.fan]) if f in fan_modes), None)
            needs_mode = climate.state != d.mode
            needs_temp = d.setpoint_c is not None and (
                to_float(setpoint) is None or abs(float(setpoint) - d.setpoint_c) >= 0.25
            )
            needs_fan = want_fan is not None and fan != want_fan
            if needs_mode or needs_temp or needs_fan:
                self.tracker.record(d.mode, d.setpoint_c, want_fan or fan, now)
            if needs_mode:
                if climate.state in ("off", "fan_only"):
                    self.run_started = dt_util.utcnow()
                await self._call("climate", "set_hvac_mode", {"hvac_mode": d.mode})
            if needs_mode or needs_temp:
                await self._call("climate", "set_temperature", {"temperature": d.setpoint_c})
            if needs_fan:
                await self._call("climate", "set_fan_mode", {"fan_mode": want_fan})
            if needs_mode or needs_temp or needs_fan:
                self.owns_ac = True
                self.last_applied = f"{d.mode} {d.setpoint_c:g} °C{' fan ' + want_fan if want_fan else ''}"
                await self._async_save()

        elif d.action == Action.FAN_ONLY and climate.state != "fan_only":
            self.tracker.record("fan_only", None, None, now)
            await self._call("climate", "set_hvac_mode", {"hvac_mode": "fan_only"})
            self.owns_ac = True
            self.last_applied = "fan only"
            await self._async_save()

        elif d.action == Action.OFF and climate.state != "off":
            self.tracker.record("off", None, None, now)
            await self._call("climate", "set_hvac_mode", {"hvac_mode": "off"})
            self.owns_ac = False
            self.last_applied = "off"
            await self._async_save()

    async def _call(self, domain: str, service: str, data: dict[str, Any]) -> None:
        try:
            await self.hass.services.async_call(
                domain, service, {"entity_id": self.climate_id, **data}, blocking=True, context=self._context()
            )
        except Exception as err:  # noqa: BLE001 - log and carry on; the next run retries
            _LOGGER.warning("Smart Climate could not call %s.%s on %s: %s", domain, service, self.climate_id, err)

    # ------------------------------------------------------- manual override

    @callback
    def _on_climate_change(self, event: Event[EventStateChangedData]) -> None:
        old, new = event.data["old_state"], event.data["new_state"]
        if new is not None and (old is None or old.state != new.state):
            self._check_window_warning()
        if not self.enabled or new is None or new.state in ("unavailable", "unknown"):
            return
        # The AC appearing (a restart: it has no old state yet) or coming back from
        # unavailable is the AC reporting in, not someone changing it.
        if old is None or old.state in ("unavailable", "unknown"):
            return
        new_ac = _ac_state(new)
        if _ac_state(old) == new_ac:
            return  # only the reading changed (e.g. current temperature)
        if new.context.id in self._own_contexts:
            return
        if self.tracker.is_manual_change(new_ac, dt_util.utcnow().timestamp()):
            self._start_hold()

    @callback
    def _start_hold(self) -> None:
        minutes = self.options.get(CONF_MANUAL_HOLD_MINUTES, DEFAULT_MANUAL_HOLD_MINUTES)
        self.hold_until = dt_util.utcnow() + timedelta(minutes=minutes)
        self.owns_ac = False
        self.tracker.forget()
        self._schedule_hold_end()
        self.hass.async_create_task(self._async_save())
        _LOGGER.info("Smart Climate: manual change to %s, pausing until %s", self.climate_id, self.hold_until)
        self._notify_listeners()

    @callback
    def _schedule_hold_end(self) -> None:
        if self._hold_timer:
            self._hold_timer()

        async def _end(_now: datetime) -> None:
            self._hold_timer = None
            self.hold_until = None
            await self._async_save()
            self._notify_listeners()
            await self.async_evaluate()

        if self.hold_until:
            self._hold_timer = async_track_point_in_time(self.hass, _end, self.hold_until)

    @callback
    def _clear_hold(self) -> None:
        if self._hold_timer:
            self._hold_timer()
            self._hold_timer = None
        self.hold_until = None

    # --------------------------------------------------------- notifications

    async def _async_notify(self, title: str, message: str) -> None:
        service = self.options.get(CONF_NOTIFY)
        if not service:
            return
        service = service.removeprefix("notify.")
        try:
            await self.hass.services.async_call("notify", service, {"title": title, "message": message}, blocking=False)
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Smart Climate could not notify via notify.%s: %s", service, err)

    async def _async_notify_decision(self, d: Decision, i: Inputs) -> None:
        if d.rule == Rule.PAID_TO_IMPORT and d.action == Action.RUN:
            # Quote the 5-minute price the rule acted on, not the half-hour average.
            paid = i.import_price if i.import_price_now is None else i.import_price_now
            message = (
                f"Power is {paid * 100:.1f} c/kWh, so you're paid to import: running the AC "
                f"({d.mode} to {d.setpoint_c:g} °C){' even though windows are open' if i.window_open else ''}."
            )
        elif d.rule.value in NOTIFY_RULES:
            message = f"{d.reason}."
        elif d.rule == Rule.WINDOW_OPEN and d.action == Action.FAN_ONLY and i.hvac_mode == HvacMode.COOL:
            # Our cooling run, cut to fan only by a window: this is the reminder too.
            self._window_block_notified = True
            await self._async_save()
            blocked = d.details.get("blocked") or {}
            message = (
                "A window is open, so the AC is on fan only. "
                f"Close it and I'll carry on: {_lower_first(blocked.get('reason', 'cooling'))}."
            )
        elif d.rule == Rule.WINDOW_OPEN and d.action == Action.OFF:
            message = "Turned the AC off: a window is open."
            if blocked := d.details.get("blocked"):
                # This is the close-the-windows reminder for this episode too.
                self._window_block_notified = True
                await self._async_save()
                message += f" Close it and I'll carry on: {_lower_first(blocked['reason'])}."
        elif d.rule == Rule.COOLER_OUTSIDE and d.action == Action.OFF:
            message = (
                f"Turned the AC off: it's {i.outdoor_c:g} °C outside and {i.indoor_c:g} °C inside. "
                "Open up the house instead."
            )
        elif d.rule == Rule.EVENING_OFF and d.action == Action.OFF:
            message = "Switched the AC off for the evening."
        else:
            return
        await self._async_notify("Smart Climate", message)

    # ---------------------------------------------------- close the windows

    async def _async_check_window_block(self, d: Decision, i: Inputs) -> None:
        """Ask once per open-window episode to close up when a window stops a planned run.

        The block has to hold for a few minutes first, so a run that only flickers into
        view (curtailment on and off, a price at the edge) doesn't send a reminder.
        """
        if not i.window_open:
            self._window_block_since = None
            # A new episode starts only once the windows are seen shut, not while a sensor
            # is still unknown after a restart.
            states = [self._state(e) for e in self.options.get(CONF_WINDOWS) or []]
            if self._window_block_notified and states and all(st and st.state == "off" for st in states):
                self._window_block_notified = False
                await self._async_save()
            return
        blocked = d.details.get("blocked")
        if not blocked:
            self._window_block_since = None
            return
        if self._window_block_notified:
            return
        now = dt_util.utcnow().timestamp()
        if self._window_block_since is None:
            self._window_block_since = now
        if now - self._window_block_since < WINDOW_BLOCK_NOTIFY_SECONDS:
            return
        self._window_block_notified = True
        await self._async_save()
        names = self._open_window_names()
        what = ", ".join(names) or "A window"
        verb = "is" if len(names) <= 1 else "are"
        mode = blocked.get("mode", "cool")
        setpoint = blocked.get("setpoint_c")
        target = f" ({mode} to {setpoint:g} °C)" if setpoint is not None else ""
        doing = "running the fan only" if d.action == Action.FAN_ONLY else "holding off"
        await self._async_notify(
            "Close the windows",
            f"{what} {verb} open, so Smart Climate is {doing}. Close up and it will start "
            f"{_lower_first(blocked['reason'])}{target}.",
        )

    def _open_window_names(self) -> list[str]:
        """Names of the open windows, looking inside a group to name the actual windows."""
        names: list[str] = []
        for state in map(self._state, self.options.get(CONF_WINDOWS) or []):
            if not state or not is_on(state.state):
                continue
            members = [m for m in map(self._state, state.attributes.get("entity_id") or []) if m and is_on(m.state)]
            for name in [m.name for m in members] or [state.name]:
                if name not in names:
                    names.append(name)
        return names

    # --------------------------------------------------------- window warning

    @callback
    def _on_window_change(self, event: Event[EventStateChangedData]) -> None:
        self._check_window_warning()

    @callback
    def _check_window_warning(self) -> None:
        """Warn once when the AC heats or cools with a window open for a while."""
        windows = [s for s in map(self._state, self.options.get(CONF_WINDOWS) or []) if s]
        open_names = [s.name for s in windows if is_on(s.state)]
        climate = self._state(self.climate_id)
        running = climate is not None and climate.state in HEATING_COOLING
        if not open_names or not running:
            self._window_warned = False
            if self._window_timer:
                self._window_timer()
                self._window_timer = None
            return
        if self._window_warned or self._window_timer:
            return

        async def _warn(_now: datetime) -> None:
            self._window_timer = None
            still_open = [
                s.name for s in map(self._state, self.options.get(CONF_WINDOWS) or []) if s and is_on(s.state)
            ]
            c = self._state(self.climate_id)
            if not still_open or c is None or c.state not in HEATING_COOLING:
                return
            deliberate = (
                self.enabled and self.owns_ac and self.last_decision and self.last_decision.rule == Rule.PAID_TO_IMPORT
            )
            if deliberate:
                return
            self._window_warned = True
            await self._async_notify(
                "AC on with a window open",
                f"{', '.join(still_open)} open while the AC is in {c.state.replace('_', ' ')} mode.",
            )

        delay = self.options.get(CONF_WINDOW_DELAY_SECONDS, DEFAULT_WINDOW_DELAY_SECONDS)
        self._window_timer = async_call_later(self.hass, delay, _warn)

    # ------------------------------------------------------------ reporting

    def snapshot(self) -> dict[str, Any]:
        """Everything worth seeing in diagnostics or sensor attributes."""
        d = self.last_decision
        return {
            "enabled": self.enabled,
            "on_hold": self.on_hold,
            "hold_until": self.hold_until.isoformat() if self.hold_until else None,
            "owns_ac": self.owns_ac,
            "evening_off": self.evening_off,
            "off_time": self.off_time.isoformat(timespec="minutes"),
            "last_evaluated": self.last_evaluated.isoformat() if self.last_evaluated else None,
            "last_applied": self.last_applied,
            "settings": asdict(self.settings),
            "inputs": {k: (v.value if hasattr(v, "value") else v) for k, v in asdict(self.last_inputs).items()}
            if self.last_inputs
            else None,
            "decision": {
                "action": d.action.value,
                "rule": d.rule.value,
                "reason": d.reason,
                "mode": d.mode.value if d.mode else None,
                "setpoint_c": d.setpoint_c,
                "fan": d.fan,
                **d.details,
            }
            if d
            else None,
            "last_command": asdict(self.tracker.last) if self.tracker.last else None,
            "today": self.today,
            "ac_meter_stale": self.ac_meter_stale,
            "house": {
                **self.house.as_dict(),
                "drift_now": round(
                    self.house.model.drift(
                        self.last_inputs.indoor_c,
                        self.last_inputs.outdoor_c,
                        self._sun_at(dt_util.utcnow()),
                        self.last_inputs.window_open,
                        self._wind_now(),
                    ),
                    2,
                )
                if self.house.model and self.last_inputs and self.last_inputs.indoor_c is not None
                else None,
                "wind_kmh_now": self._wind_now(),
            },
            "entities": {
                "climate": self.climate_id,
                "indoor": self.options.get(CONF_INDOOR_TEMP),
                "outdoor": self.options.get(CONF_OUTDOOR_TEMP),
                "weather": self.options.get(CONF_WEATHER),
                "import_price": self.options.get(CONF_IMPORT_PRICE),
                "export_price": self.options.get(CONF_EXPORT_PRICE),
                "ac_power": self.options.get(CONF_AC_POWER),
            },
        }


def _ac_state(state: State) -> AcState:
    return AcState(
        mode=state.state,
        setpoint=to_float(state.attributes.get("temperature")),
        fan=state.attributes.get("fan_mode"),
    )


def _lower_first(text: str) -> str:
    """'Pre-cooling on spare solar' -> 'pre-cooling on spare solar'."""
    return text[:1].lower() + text[1:]
