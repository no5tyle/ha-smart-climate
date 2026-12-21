"""End-to-end tests: Smart Climate running inside Home Assistant with a fake AC."""

from __future__ import annotations

from datetime import timedelta

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.smart_climate.const import CONF_CLIMATE, DOMAIN

from .conftest import CLIMATE, set_ac, set_house, setup_entry

REASON = "sensor.smart_climate_ac_reason"
RULE = "sensor.smart_climate_ac_rule"
PAUSED = "sensor.smart_climate_ac_paused_until"
SWITCH = "switch.smart_climate_ac_control"


async def test_setup_screen_creates_entry(hass: HomeAssistant, services):
    set_ac(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_CLIMATE: CLIMATE})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Smart Climate AC"
    assert result["options"][CONF_CLIMATE] == CLIMATE


async def test_off_by_default_only_reports(hass: HomeAssistant, services):
    set_ac(hass, temp=27)
    set_house(hass)
    await setup_entry(hass)
    assert hass.states.get(SWITCH).state == "off"
    assert hass.states.get(REASON).state.startswith("Off. Would do: Cooling to comfort")
    assert hass.states.get(RULE).state == "cooling"
    assert not services["set_hvac_mode"] and not services["set_temperature"]


async def test_cools_when_too_warm(hass: HomeAssistant, services):
    set_ac(hass, temp=26.2)
    set_house(hass)
    await setup_entry(hass, enabled=True)
    assert services["set_hvac_mode"][-1].data == {"entity_id": CLIMATE, "hvac_mode": "cool"}
    assert services["set_temperature"][-1].data == {"entity_id": CLIMATE, "temperature": 23.0}
    assert hass.states.get(REASON).state == "Cooling to comfort (cool to 23 °C)"


async def test_regression_2026_12_05_paid_to_import_on_mild_day_cools(hass: HomeAssistant, services, forecast_high):
    forecast_high["value"] = 25.3
    set_ac(hass, temp=21.5)
    set_house(hass, price=-0.28, feed_in=-0.10, grid_kw=2.0)
    await setup_entry(hass, enabled=True)
    assert services["set_hvac_mode"][-1].data["hvac_mode"] == "cool"
    assert all(c.data["hvac_mode"] != "heat" for c in services["set_hvac_mode"])
    assert services["notify"], "should notify when paid to use power"
    assert "paid to import" in services["notify"][-1].data["message"]


async def test_2026_12_09_paid_notice_quotes_the_price_it_acted_on(hass: HomeAssistant, services, freezer):
    """One 5-minute price went to -7.1 c after half an hour near +4.5 c. The AC started
    (correctly) but the notice quoted the half-hour average: "4.3 c/kWh, so you're paid".
    Simon's day minimum is 19 °C and the house was 21.3 °C; the test defaults use 21 °C."""
    set_ac(hass, temp=22.3)
    set_house(hass, price=0.047, feed_in=-0.06, solar_kw=5.0, battery=97)
    await setup_entry(hass, enabled=True)
    freezer.tick(timedelta(minutes=25))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert not services["notify"]
    hass.states.async_set("sensor.import_price", "-0.071438", {"unit_of_measurement": "$/kWh"})
    hass.states.async_set("sensor.export_price", "-0.1674576", {"unit_of_measurement": "$/kWh"})
    await hass.async_block_till_done()
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=5))
    await hass.async_block_till_done()
    assert services["set_hvac_mode"], hass.states.get(REASON).state
    assert services["set_hvac_mode"][-1].data["hvac_mode"] == "cool"
    message = services["notify"][-1].data["message"]
    assert "-7.1 c/kWh" in message, message


async def test_own_change_does_not_pause(hass: HomeAssistant, services):
    set_ac(hass, temp=26.2)
    set_house(hass)
    await setup_entry(hass, enabled=True)
    # The AC reports what Smart Climate asked for, via a passing fan_only state.
    set_ac(hass, mode="fan_only", temp=26.2, setpoint=22)
    set_ac(hass, mode="cool", temp=26.2, setpoint=22)
    set_ac(hass, mode="cool", temp=26.2, setpoint=24)
    await hass.async_block_till_done()
    assert hass.states.get(PAUSED).state == "unknown"


async def test_manual_change_pauses_then_resumes(hass: HomeAssistant, services, freezer):
    set_ac(hass, temp=26.2)
    set_house(hass)
    await setup_entry(hass, enabled=True)
    set_ac(hass, mode="cool", temp=26.2, setpoint=24)
    await hass.async_block_till_done()

    # Someone switches to heat straight away: paused.
    set_ac(hass, mode="heat", temp=26.2, setpoint=24)
    await hass.async_block_till_done()
    assert hass.states.get(PAUSED).state != "unknown"
    assert hass.states.get(REASON).state.startswith("Manual change: paused until")
    calls_before = len(services["set_hvac_mode"])

    # While paused, the 5-minute check doesn't touch the AC.
    freezer.tick(timedelta(minutes=6))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert len(services["set_hvac_mode"]) == calls_before

    # The resume button ends the pause and Smart Climate acts again.
    await hass.services.async_call(
        "button", "press", {"entity_id": "button.smart_climate_ac_resume_now"}, blocking=True
    )
    await hass.async_block_till_done()
    assert hass.states.get(PAUSED).state == "unknown"
    assert services["set_hvac_mode"][-1].data["hvac_mode"] == "cool"


async def test_setpoint_change_after_settling_pauses(hass: HomeAssistant, services, freezer):
    set_ac(hass, temp=26.2)
    set_house(hass)
    await setup_entry(hass, enabled=True)
    set_ac(hass, mode="cool", temp=26.2, setpoint=24)
    await hass.async_block_till_done()
    freezer.tick(timedelta(minutes=3))
    set_ac(hass, mode="cool", temp=25.8, setpoint=20)  # someone wants it colder
    await hass.async_block_till_done()
    assert hass.states.get(PAUSED).state != "unknown"


async def test_night_never_turns_ac_on(hass: HomeAssistant, services):
    set_ac(hass, temp=27)
    set_house(hass, night="on")
    await setup_entry(hass, enabled=True)
    assert not services["set_hvac_mode"]
    assert hass.states.get(RULE).state == "night_off"


async def test_window_open_turns_off_only_its_own_run(hass: HomeAssistant, services):
    set_ac(hass, temp=26.2)
    set_house(hass)
    await setup_entry(hass, enabled=True)
    set_ac(hass, mode="cool", temp=26.2, setpoint=24)
    await hass.async_block_till_done()
    hass.states.async_set("binary_sensor.window", "on", {"friendly_name": "Kitchen Window"})
    await hass.async_block_till_done()
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=5))
    await hass.async_block_till_done()
    assert services["set_hvac_mode"][-1].data["hvac_mode"] == "fan_only"  # 26.2 °C: above target, fan on

    # Below the target there's nothing to cool for: off.
    set_ac(hass, mode="fan_only", temp=22.0, setpoint=23)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=6))
    await hass.async_block_till_done()
    assert services["set_hvac_mode"][-1].data["hvac_mode"] == "off"


async def test_window_warning_when_someone_else_runs_the_ac(hass: HomeAssistant, services):
    set_ac(hass, mode="cool", temp=23, setpoint=23)
    set_house(hass)
    await setup_entry(hass)  # switch off: only the warning applies
    hass.states.async_set("binary_sensor.window", "on", {"friendly_name": "Kitchen Window"})
    await hass.async_block_till_done()
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=1))
    await hass.async_block_till_done()
    messages = [c.data["message"] for c in services["notify"]]
    assert any("Kitchen Window open while the AC is in cool mode" in m for m in messages)


async def test_settings_numbers_change_the_decision(hass: HomeAssistant, services):
    set_ac(hass, temp=23.8)
    set_house(hass)
    await setup_entry(hass, enabled=True)
    assert not services["set_hvac_mode"]
    await hass.services.async_call(
        "number", "set_value", {"entity_id": "number.smart_climate_ac_day_target", "value": 21.5}, blocking=True
    )
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=5))
    await hass.async_block_till_done()
    assert services["set_temperature"][-1].data["temperature"] == 21.5


async def test_switch_state_survives_restart(hass: HomeAssistant, services):
    set_ac(hass, temp=23)
    set_house(hass)
    entry = await setup_entry(hass, enabled=True)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(SWITCH).state == "on"


async def test_regression_2026_12_05_evening_forecast_keeps_the_days_high(
    hass: HomeAssistant, services, forecast_high, freezer
):
    """At 22:53 the weather service's 'today' high had dropped to 16 °C (rest of day only)."""
    forecast_high["value"] = 25.3
    set_ac(hass, temp=20.5)
    set_house(hass)
    entry = await setup_entry(hass)
    controller = entry.runtime_data
    assert controller.last_inputs.forecast_high_c == 25.3
    forecast_high["value"] = 16.0
    freezer.tick(timedelta(minutes=40))  # past the forecast refresh
    await controller.async_evaluate()
    assert controller.last_inputs.forecast_high_c == 25.3
    assert controller.last_decision.mode != "heat"


async def test_heating_switch_is_off_by_default_and_survives_restart(hass: HomeAssistant, services, forecast_high):
    forecast_high["value"] = 12
    set_ac(hass, temp=17)
    set_house(hass)
    hass.states.async_set("weather.home", "cloudy", {"temperature": 10})
    entry = await setup_entry(hass, enabled=True)
    heating = "switch.smart_climate_ac_heating"
    assert hass.states.get(heating).state == "off"
    assert not any(c.data["hvac_mode"] == "heat" for c in services["set_hvac_mode"])
    await hass.services.async_call("switch", "turn_on", {"entity_id": heating}, blocking=True)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=5))
    await hass.async_block_till_done()
    assert services["set_hvac_mode"][-1].data["hvac_mode"] == "heat"
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(heating).state == "on"


async def test_evening_off_time_switches_off_your_run(hass: HomeAssistant, services, freezer):
    set_ac(hass, mode="cool", temp=23.5, setpoint=22)
    set_house(hass)
    await setup_entry(hass, enabled=True)
    assert hass.states.get("time.smart_climate_ac_evening_off_time").state == "18:00:00"
    freezer.move_to("2026-12-06T18:00:00+10:30")
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()
    assert services["set_hvac_mode"][-1].data == {"entity_id": CLIMATE, "hvac_mode": "off"}
    assert "off for the evening" in services["notify"][-1].data["message"]
    set_ac(hass, mode="off", temp=23.5, setpoint=22)
    set_ac(hass, mode="off", temp=27, setpoint=22)
    entry = hass.config_entries.async_entries("smart_climate")[0]
    await entry.runtime_data.async_evaluate()
    assert hass.states.get(RULE).state == "evening_off"
    assert services["set_hvac_mode"][-1].data["hvac_mode"] == "off"  # not started again


async def test_evening_off_can_be_switched_off(hass: HomeAssistant, services, freezer):
    set_ac(hass, mode="cool", temp=23.5, setpoint=22)
    set_house(hass)
    await setup_entry(hass, enabled=True)
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": "switch.smart_climate_ac_evening_off"}, blocking=True
    )
    calls = len(services["set_hvac_mode"])
    freezer.move_to("2026-12-06T18:00:00+10:30")
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()
    assert all(c.data["hvac_mode"] != "off" for c in services["set_hvac_mode"][calls:])


async def test_pre_cools_from_price_forecast(hass: HomeAssistant, services, forecast_high):
    """Cheap midday power with a $11/kWh period forecast for 14:30."""
    from custom_components.smart_climate.const import CONF_PRICE_FORECAST

    forecast_high["value"] = 29
    set_ac(hass, temp=23)
    set_house(hass, price=0.02)
    hass.states.async_set(
        "sensor.price_forecast",
        "0.02",
        {
            "forecasts": [
                {"per_kwh": 0.02, "start_time": "2026-12-06T01:30:01+00:00"},
                {"per_kwh": 11.18, "start_time": "2026-12-06T04:00:01+00:00"},
                {"per_kwh": 0.30, "start_time": "2026-12-06T09:00:01+00:00"},
            ]
        },
    )
    entry = await setup_entry(hass)
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_PRICE_FORECAST: "sensor.price_forecast"}
    )
    await hass.async_block_till_done()
    await hass.services.async_call("switch", "turn_on", {"entity_id": "switch.smart_climate_ac_control"}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get(RULE).state == "pre_cool"
    assert hass.states.get(REASON).state.startswith("Pre-cooling on cheap power (2 c/kWh) before 1118 c/kWh at 14:30")
    assert services["set_temperature"][-1].data["temperature"] == 21.0
    assert "Pre-cooling" in services["notify"][-1].data["message"]


async def test_plan_sensor_projects_the_forecast(hass: HomeAssistant, services, forecast_high):
    """Cheap midday, a spike mid-afternoon, then the evening off time."""
    from custom_components.smart_climate.const import CONF_EXPORT_FORECAST, CONF_PRICE_FORECAST

    forecast_high["value"] = 33
    set_ac(hass, temp=23)
    set_house(hass, price=0.25)
    start = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)  # 11:30 local
    prices = [0.05, 0.05, 0.30, 0.30, 0.40, 0.40, 9.0, 9.0] + [0.30] * 20
    hass.states.async_set(
        "sensor.price_forecast",
        "0.25",
        {
            "forecasts": [
                {
                    "per_kwh": p,
                    "start_time": (start + timedelta(minutes=30 * i)).isoformat(),
                    "end_time": (start + timedelta(minutes=30 * (i + 1))).isoformat(),
                    "spike_status": "spike" if p > 1 else "none",
                }
                for i, p in enumerate(prices)
            ]
        },
    )
    hass.states.async_set("sensor.feed_in_forecast", "0.05", {"forecasts": []})
    entry = await setup_entry(hass)
    hass.config_entries.async_update_entry(
        entry,
        options={
            **entry.options,
            CONF_PRICE_FORECAST: "sensor.price_forecast",
            CONF_EXPORT_FORECAST: "sensor.feed_in_forecast",
        },
    )
    await hass.async_block_till_done()
    await hass.config_entries.async_entries("smart_climate")[0].runtime_data.async_evaluate()
    await hass.async_block_till_done()
    state = hass.states.get("sensor.smart_climate_ac_plan")
    assert state.state == "pre_cool"
    kinds = [w["kind"] for w in state.attributes["windows"]]
    assert kinds == ["pre_cool", "hold", "coast", "spike", "hold", "evening"]
    assert state.attributes["windows"][-1]["start"].startswith("2026-12-06T07:30:00")  # 18:00 local
    assert len(state.attributes["slots"]) == 27  # the 11:30 period ended at noon
    assert state.attributes["next"]["kind"] == "hold"


async def test_2026_12_06_stale_ac_meter_ignored(hass: HomeAssistant, services, freezer):
    """The Shelly EM dropped off Wi-Fi at 16:15 and kept its last reading (3.39 kW, 74.75 kWh).

    A meter that hasn't reported for 30 minutes is treated as offline: no AC power, and
    today's kWh doesn't price the jump when it comes back.
    """
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    from custom_components.smart_climate.const import CONF_AC_ENERGY, CONF_AC_POWER

    from .conftest import OPTIONS

    set_ac(hass, temp=22.0)
    set_house(hass)
    hass.states.async_set("sensor.ac_power", "3386.97", {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.ac_energy", "74.75", {"unit_of_measurement": "kWh"})
    options = {**OPTIONS, CONF_AC_POWER: "sensor.ac_power", CONF_AC_ENERGY: "sensor.ac_energy"}
    entry = MockConfigEntry(domain=DOMAIN, title="Smart Climate AC", data={}, options=options, unique_id=CLIMATE)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    controller = entry.runtime_data
    assert controller.last_inputs.ac_kw == 3.38697
    assert controller.ac_meter_stale is False

    # Everything else keeps reporting; the meter goes quiet.
    for _ in range(7):
        freezer.tick(timedelta(minutes=5))
        set_house(hass)
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert controller.last_inputs.ac_kw is None
    assert controller.ac_meter_stale is True
    assert controller.snapshot()["ac_meter_stale"] is True

    # It comes back 3 kWh later: the gap isn't counted (or priced) as today's use.
    hass.states.async_set("sensor.ac_energy", "77.75", {"unit_of_measurement": "kWh"})
    hass.states.async_set("sensor.ac_power", "0", {"unit_of_measurement": "W"})
    freezer.tick(timedelta(minutes=5))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert controller.ac_meter_stale is False
    assert controller.last_inputs.ac_kw == 0
    assert controller.today["kwh"] == 0


async def test_2026_12_06_precool_holds_through_curtailment_flicker(hass: HomeAssistant, services, freezer):
    """16:06: cheap power stopped mid pre-cool and came back at 16:31; the setpoint flipped each time.

    Now a pre-cool Smart Climate started keeps going for 15 minutes after the cheap power stops.
    """

    def hot_afternoon(feed_in: float) -> None:
        set_house(hass, feed_in=feed_in, solar_kw=5.0, grid_kw=-0.5)
        hass.states.async_set("weather.home", "sunny", {"temperature": 33})

    set_ac(hass, temp=24.5)
    hot_afternoon(-0.01)
    await setup_entry(hass, enabled=True)
    assert hass.states.get(RULE).state == "spare_solar"
    assert services["set_temperature"][-1].data["temperature"] == 21.0
    set_ac(hass, mode="cool", temp=24.3, setpoint=21.0, fan="high")
    await hass.async_block_till_done()

    # Feed-in goes positive again: no longer cheap, but the pre-cool carries on.
    for minutes in (5, 10):
        freezer.tick(timedelta(minutes=5))
        hot_afternoon(0.08)
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        assert hass.states.get(RULE).state == "pre_cool", minutes
        assert hass.states.get(REASON).state.startswith("Still pre-cooling: cheap power stopped")
    assert services["set_temperature"][-1].data["temperature"] == 21.0

    # Past 15 minutes: back to the normal rules.
    freezer.tick(timedelta(minutes=10))
    hot_afternoon(0.08)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(RULE).state != "pre_cool"


def _close_up(services) -> list[str]:
    return [c.data["message"] for c in services["notify"] if c.data.get("title") == "Close the windows"]


async def _five_minutes(hass: HomeAssistant, freezer) -> None:
    freezer.tick(timedelta(minutes=5))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()


async def test_close_windows_reminder_once_per_open_window(hass: HomeAssistant, services, freezer):
    set_ac(hass, temp=26.2)
    set_house(hass, window="on")
    await setup_entry(hass, enabled=True)
    assert services["set_hvac_mode"][-1].data["hvac_mode"] == "fan_only"
    assert hass.states.get(REASON).state.startswith("Window open, fan only: Cooling to comfort")
    assert not _close_up(services), "waits a few minutes in case it's only a flicker"

    await _five_minutes(hass, freezer)
    assert _close_up(services) == [
        "Kitchen Window is open, so Smart Climate is running the fan only. "
        "Close up and it will start cooling to comfort (cool to 23 °C)."
    ]
    await _five_minutes(hass, freezer)
    await _five_minutes(hass, freezer)
    assert len(_close_up(services)) == 1, "one reminder per open-window episode"

    # Shut and opened again: a new episode, so a new reminder.
    hass.states.async_set("binary_sensor.window", "off", {"friendly_name": "Kitchen Window"})
    await _five_minutes(hass, freezer)
    hass.states.async_set("binary_sensor.window", "on", {"friendly_name": "Kitchen Window"})
    await _five_minutes(hass, freezer)
    await _five_minutes(hass, freezer)
    assert len(_close_up(services)) == 2


async def test_no_close_windows_reminder_when_nothing_is_planned(hass: HomeAssistant, services, freezer):
    set_ac(hass, temp=22.0)
    set_house(hass, window="on")
    await setup_entry(hass, enabled=True)
    await _five_minutes(hass, freezer)
    await _five_minutes(hass, freezer)
    assert not _close_up(services)


async def test_no_close_windows_reminder_when_control_is_off(hass: HomeAssistant, services, freezer):
    set_ac(hass, temp=26.2)
    set_house(hass, window="on")
    await setup_entry(hass)
    await _five_minutes(hass, freezer)
    await _five_minutes(hass, freezer)
    assert not _close_up(services)


async def test_turning_our_run_off_for_a_window_is_the_reminder(hass: HomeAssistant, services, freezer):
    set_ac(hass, temp=26.2)
    set_house(hass)
    await setup_entry(hass, enabled=True)
    set_ac(hass, mode="cool", temp=26.2, setpoint=23)
    await hass.async_block_till_done()
    hass.states.async_set("binary_sensor.window", "on", {"friendly_name": "Kitchen Window"})
    await hass.async_block_till_done()
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=5))
    await hass.async_block_till_done()
    assert services["set_hvac_mode"][-1].data["hvac_mode"] == "fan_only"
    messages = [c.data["message"] for c in services["notify"]]
    assert any(
        m.startswith("A window is open, so the AC is on fan only. Close it and I'll carry on: cooling to comfort")
        for m in messages
    )
    await _five_minutes(hass, freezer)
    await _five_minutes(hass, freezer)
    assert not _close_up(services), "already asked when it switched off"


async def test_close_windows_reminder_names_the_windows_inside_a_group(hass: HomeAssistant, services, freezer):
    """Simon's windows are one group (binary_sensor.windows); name the open ones, not "Windows"."""
    set_ac(hass, temp=26.2)
    set_house(hass)
    hass.states.async_set("binary_sensor.bedroom", "on", {"friendly_name": "Bedroom Window"})
    hass.states.async_set("binary_sensor.study", "off", {"friendly_name": "Study Window"})
    group = {"friendly_name": "Windows", "entity_id": ["binary_sensor.bedroom", "binary_sensor.study"]}
    hass.states.async_set("binary_sensor.window", "on", group)
    await setup_entry(hass, enabled=True)
    await _five_minutes(hass, freezer)
    assert _close_up(services)[0].startswith("Bedroom Window is open, so Smart Climate is running the fan only.")


async def test_2026_12_15_restart_with_window_open_does_not_ask_again(hass: HomeAssistant, services, freezer):
    """15 Dec: HA restarted four times in 90 minutes with the bedroom window open all morning.

    Each restart would have started a new episode and asked again. The window sensor goes
    unavailable/unknown during a restart; only seeing it shut starts a new episode.
    """
    set_ac(hass, temp=26.2)
    set_house(hass, window="on")
    entry = await setup_entry(hass, enabled=True)
    await _five_minutes(hass, freezer)
    assert len(_close_up(services)) == 1

    hass.states.async_set("binary_sensor.window", "unknown", {"friendly_name": "Kitchen Window"})
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    hass.states.async_set("binary_sensor.window", "on", {"friendly_name": "Kitchen Window"})
    await _five_minutes(hass, freezer)
    await _five_minutes(hass, freezer)
    assert len(_close_up(services)) == 1


def test_fan_only_is_not_learned_as_ac_off():
    """Fan only while windows block a cool (0.15.0) must not count as the house drifting on its own."""
    from custom_components.smart_climate.house import ac_off_for_learning

    assert ac_off_for_learning("off") is True
    assert ac_off_for_learning("fan_only") is False
    assert ac_off_for_learning("cool") is False
    assert ac_off_for_learning("unavailable") is None


PLANNED = "sensor.smart_climate_ac_planned_ac_power"
HOUSE_LOAD = "sensor.smart_climate_ac_house_load_without_ac"


async def _entry_with_ac_meter(hass: HomeAssistant, ac_w: str = "3900"):
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    from custom_components.smart_climate.const import CONF_AC_POWER, CONF_BATTERY_POWER

    from .conftest import OPTIONS

    hass.states.async_set("sensor.ac_power", ac_w, {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.battery_power", "-2.076", {"unit_of_measurement": "kW"})
    options = {**OPTIONS, CONF_AC_POWER: "sensor.ac_power", CONF_BATTERY_POWER: "sensor.battery_power"}
    entry = MockConfigEntry(domain=DOMAIN, title="Smart Climate AC", data={}, options=options, unique_id=CLIMATE)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_house_load_without_ac_takes_the_ac_off(hass: HomeAssistant, services, freezer):
    """The 16 Dec numbers: 7.001 kW solar, 0.033 kW import, 2.076 kW into the battery, AC 3.9 kW."""
    set_ac(hass, mode="cool", temp=24)
    set_house(hass, solar_kw=7.001, grid_kw=0.033)
    await _entry_with_ac_meter(hass)
    state = hass.states.get(HOUSE_LOAD)
    assert float(state.state) == 1.058
    assert state.attributes["unit_of_measurement"] == "kW"
    assert state.attributes["state_class"] == "measurement"

    # The meter drops out while cooling: no number rather than a wrong one.
    for _ in range(7):
        freezer.tick(timedelta(minutes=5))
        set_house(hass, solar_kw=7.001, grid_kw=0.033)
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert hass.states.get(HOUSE_LOAD).state == "unavailable"

    # With the AC off there's nothing to take off.
    set_ac(hass, mode="off", temp=24)
    freezer.tick(timedelta(seconds=31))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert float(hass.states.get(HOUSE_LOAD).state) == round(7.001 + 0.033 - 2.076, 3)


async def test_planned_ac_power_follows_the_plan(hass: HomeAssistant, services, forecast_high):
    """Pre-cool now, then the rest of the plan; 48 hours of windows in PowerSync's planned-load format."""
    from custom_components.smart_climate.const import CONF_EXPORT_FORECAST, CONF_PRICE_FORECAST

    forecast_high["value"] = 33
    set_ac(hass, temp=23)
    set_house(hass, price=0.25)
    start = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
    prices = [0.05, 0.05, 0.30, 0.30, 0.40, 0.40, 9.0, 9.0] + [0.30] * 20
    hass.states.async_set(
        "sensor.price_forecast",
        "0.25",
        {
            "forecasts": [
                {
                    "per_kwh": p,
                    "start_time": (start + timedelta(minutes=30 * i)).isoformat(),
                    "end_time": (start + timedelta(minutes=30 * (i + 1))).isoformat(),
                    "spike_status": "spike" if p > 1 else "none",
                }
                for i, p in enumerate(prices)
            ]
        },
    )
    hass.states.async_set("sensor.feed_in_forecast", "0.05", {"forecasts": []})
    entry = await _entry_with_ac_meter(hass, ac_w="0")
    hass.config_entries.async_update_entry(
        entry,
        options={
            **entry.options,
            CONF_PRICE_FORECAST: "sensor.price_forecast",
            CONF_EXPORT_FORECAST: "sensor.feed_in_forecast",
        },
    )
    await hass.async_block_till_done()
    controller = hass.config_entries.async_entries("smart_climate")[0].runtime_data
    await hass.services.async_call("switch", "turn_on", {"entity_id": SWITCH}, blocking=True)
    await controller.async_evaluate()
    await hass.async_block_till_done()

    state = hass.states.get(PLANNED)
    assert state.attributes["unit_of_measurement"] == "kW"
    windows = state.attributes["planned_load"]
    assert float(state.state) == 3.0  # pre-cool at the default 3 kW until the draw is learned
    assert windows[0]["power_kw"] == 3.0
    assert windows[0]["start"] == dt_util.utcnow().isoformat()
    assert windows[-1]["end"] == (dt_util.utcnow() + timedelta(hours=48)).isoformat()
    for a, b in zip(windows, windows[1:], strict=False):
        assert a["end"] == b["start"]
    assert 0.0 in [w["power_kw"] for w in windows]  # the spike and the evening

    # Control off: the plan isn't what the AC will do, so only the typical day (nothing learned: 0).
    await hass.services.async_call("switch", "turn_off", {"entity_id": SWITCH}, blocking=True)
    await hass.async_block_till_done()
    state = hass.states.get(PLANNED)
    assert float(state.state) == 0.0
    assert [w["power_kw"] for w in state.attributes["planned_load"]] == [0.0]


async def test_house_load_sensor_needs_a_grid_meter(hass: HomeAssistant, services):
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    from custom_components.smart_climate.const import CONF_GRID_POWER

    from .conftest import OPTIONS

    set_ac(hass)
    set_house(hass)
    options = {k: v for k, v in OPTIONS.items() if k != CONF_GRID_POWER}
    entry = MockConfigEntry(domain=DOMAIN, title="Smart Climate AC", data={}, options=options, unique_id=CLIMATE)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(HOUSE_LOAD) is None
    assert hass.states.get(PLANNED) is not None


async def test_2026_12_19_restart_is_not_a_manual_change(hass: HomeAssistant, services, freezer):
    """19 Dec: HA restarted 26 times in an afternoon and evening. After each one the AC
    appeared in the state machine (no old state) and Smart Climate, with no command on
    record yet, took that as someone changing it: a new 2-hour pause, or a longer one.
    20 Dec 03:01 a pause even started from nothing.
    """
    set_house(hass)
    entry = await setup_entry(hass, enabled=True)  # the AC isn't loaded yet
    set_ac(hass, mode="cool", temp=24.0, setpoint=22)  # AirTouch reports in
    await hass.async_block_till_done()
    assert hass.states.get(PAUSED).state == "unknown"

    # A real pause survives a restart without being stretched.
    set_ac(hass, mode="cool", temp=24.0, setpoint=19)
    freezer.tick(timedelta(minutes=3))
    set_ac(hass, mode="heat", temp=24.0, setpoint=19)
    await hass.async_block_till_done()
    paused = hass.states.get(PAUSED).state
    assert paused != "unknown"
    hass.states.async_remove(CLIMATE)
    freezer.tick(timedelta(minutes=10))
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    set_ac(hass, mode="heat", temp=24.0, setpoint=19)
    await hass.async_block_till_done()
    assert hass.states.get(PAUSED).state == paused
