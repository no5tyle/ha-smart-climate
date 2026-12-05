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
    assert services["set_temperature"][-1].data == {"entity_id": CLIMATE, "temperature": 21.0}
    assert hass.states.get(REASON).state == "Cooling to comfort (cool to 21 °C)"


async def test_regression_2026_12_05_paid_to_import_on_mild_day_cools(hass: HomeAssistant, services, forecast_high):
    forecast_high["value"] = 25.3
    set_ac(hass, temp=21.5)
    set_house(hass, price=-0.28, feed_in=-0.10, grid_kw=2.0)
    await setup_entry(hass, enabled=True)
    assert services["set_hvac_mode"][-1].data["hvac_mode"] == "cool"
    assert all(c.data["hvac_mode"] != "heat" for c in services["set_hvac_mode"])
    assert services["notify"], "should notify when paid to use power"
    assert "paid to import" in services["notify"][-1].data["message"]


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
    set_ac(hass, temp=24.5)
    set_house(hass)
    await setup_entry(hass, enabled=True)
    assert not services["set_hvac_mode"]
    await hass.services.async_call(
        "number", "set_value", {"entity_id": "number.smart_climate_ac_day_maximum", "value": 24}, blocking=True
    )
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=5))
    await hass.async_block_till_done()
    assert services["set_temperature"][-1].data["temperature"] == 21.0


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
