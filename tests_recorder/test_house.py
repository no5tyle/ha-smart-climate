"""Learning the house model from a real recorder."""

import math
from datetime import timedelta

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from tests_ha.conftest import set_ac, set_house, setup_entry


async def test_learns_the_house_from_recorder_history(recorder_mock, hass: HomeAssistant, services, freezer):
    """16 hours of an AC-off house warming in the sun: the model is learned from the recorder."""
    from pytest_homeassistant_custom_component.components.recorder.common import async_wait_recording_done

    start = dt_util.parse_datetime("2026-12-05T06:00:00+10:30")
    t_in = 20.0
    for k in range(16 * 4):
        now = start + timedelta(minutes=15 * k)
        freezer.move_to(now)
        hour = 6 + k / 4
        t_out = 20 + 12 * math.sin((hour - 9) / 24 * 2 * math.pi)
        sun = max(0.0, 9 * math.sin((hour - 6) / 12 * math.pi))
        set_ac(hass, mode="off", temp=round(t_in, 2))
        hass.states.async_set("weather.home", "sunny", {"temperature": round(t_out, 1)})
        hass.states.async_set("sensor.solar_power", str(round(sun * 1000)), {"unit_of_measurement": "W"})
        hass.states.async_set("binary_sensor.window", "off")
        await hass.async_block_till_done()
        t_in += (0.12 * (t_out - t_in) + 0.2 * sun + 0.05) * 0.25
        await async_wait_recording_done(hass)
    freezer.move_to(start + timedelta(hours=16, minutes=5))

    await hass.config.async_set_time_zone("Australia/Adelaide")
    set_house(hass)
    await setup_entry(hass)
    controller = hass.config_entries.async_entries("smart_climate")[0].runtime_data
    await controller.house.async_learn()
    model = controller.house.model
    assert model is not None, controller.house.status
    assert model.reliable, controller.house.status
    assert abs(model.loss_per_h - 0.12) < 0.03
    assert abs(model.sun_per_h - 0.2) < 0.05
    assert controller.house.status.startswith("Learned from")


async def test_learns_open_windows_and_wind_from_recorder_history(
    recorder_mock, hass: HomeAssistant, services, freezer
):
    """Two days, windows open through the middle of each, wind from the weather entity's attributes."""
    from pytest_homeassistant_custom_component.components.recorder.common import async_wait_recording_done

    start = dt_util.parse_datetime("2026-12-05T00:00:00+10:30")
    t_in = 20.0
    for k in range(48 * 4):
        now = start + timedelta(minutes=15 * k)
        freezer.move_to(now)
        hour = (k / 4) % 24
        t_out = 22 + 12 * math.sin((hour - 9) / 24 * 2 * math.pi)
        sun = max(0.0, 9 * math.sin((hour - 6) / 12 * math.pi)) if 6 <= hour <= 18 else 0.0
        is_open = 9 <= hour < 21
        wind = 5 + (k // 4 * 7) % 25  # changes hourly, 5-29 km/h
        set_ac(hass, mode="off", temp=round(t_in, 2))
        hass.states.async_set(
            "weather.home",
            "sunny",
            {"temperature": round(t_out, 1), "wind_speed": wind, "wind_speed_unit": "km/h"},
        )
        hass.states.async_set("sensor.solar_power", str(round(sun * 1000)), {"unit_of_measurement": "W"})
        hass.states.async_set("binary_sensor.window", "on" if is_open else "off")
        await hass.async_block_till_done()
        loss = 0.12 + ((0.25 + 0.01 * wind) if is_open else 0.0)
        t_in += (loss * (t_out - t_in) + 0.2 * sun + 0.05) * 0.25
        await async_wait_recording_done(hass)
    freezer.move_to(start + timedelta(hours=48, minutes=5))

    await hass.config.async_set_time_zone("Australia/Adelaide")
    set_house(hass)
    await setup_entry(hass)
    controller = hass.config_entries.async_entries("smart_climate")[0].runtime_data
    await controller.house.async_learn()
    model = controller.house.model
    assert model is not None and model.reliable, controller.house.status
    assert model.open_reliable, controller.house.status
    assert abs(model.open_loss_per_h - 0.25) < 0.1
    assert abs(model.open_wind_per_h - 0.01) < 0.005
    assert "Windows open: learned from" in controller.house.status


async def test_learns_the_acs_draw_per_plan_kind(recorder_mock, hass: HomeAssistant, services, freezer):
    """A day of plan kinds and AC power: each kind's draw and the hour-of-day profile come from the recorder."""
    from pytest_homeassistant_custom_component.common import MockConfigEntry
    from pytest_homeassistant_custom_component.components.recorder.common import async_wait_recording_done

    from custom_components.smart_climate.const import CONF_AC_POWER, DOMAIN
    from tests_ha.conftest import CLIMATE, OPTIONS

    start = dt_util.parse_datetime("2026-12-05T06:00:00+10:30")
    freezer.move_to(start)
    await hass.config.async_set_time_zone("Australia/Adelaide")
    set_ac(hass, mode="off", temp=24)
    set_house(hass)
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Smart Climate AC",
        data={},
        options={**OPTIONS, CONF_AC_POWER: "sensor.ac_power"},
        unique_id=CLIMATE,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await hass.services.async_call("switch", "turn_on", {"entity_id": "switch.smart_climate_ac_control"}, blocking=True)
    await hass.async_block_till_done()

    # 06:00-12:00 pre-cool at ~4 kW in 36 °C, 12:00-18:00 hold at ~1.5 kW, 18:00-22:00 evening off.
    for k in range(16 * 4):
        freezer.move_to(start + timedelta(minutes=15 * k))
        await hass.async_block_till_done()  # let the controller's own timers run (they write the plan sensor)
        hour = 6 + k / 4
        kind, kw = ("pre_cool", 4.0) if hour < 12 else ("hold", 1.5) if hour < 18 else ("evening", 0.0)
        hass.states.async_set("sensor.ac_power", str(kw * 1000 + (k % 2) * 10), {"unit_of_measurement": "W"})
        hass.states.async_set("weather.home", "sunny", {"temperature": 36.0})
        await hass.async_block_till_done()
        # Stand in for the plan: written last, as the controller rewrites its sensors on each input.
        hass.states.async_set("sensor.smart_climate_ac_plan", kind)
        await hass.async_block_till_done()
        await async_wait_recording_done(hass)
    freezer.move_to(start + timedelta(hours=16, minutes=5))

    controller = entry.runtime_data
    await controller.house.async_learn()
    model = controller.house.ac_load
    assert model is not None, controller.house.ac_load_status
    assert abs(model.kw_for("pre_cool", 36.0, None) - 4.0) < 0.05
    assert abs(model.kw_for("hold", 36.0, None) - 1.5) < 0.05
    assert model.kw_for("evening", 36.0, None) < 0.05
    assert model.by_hour[9][0] > 3.9  # one day is four samples an hour: too few to use yet
    assert model.typical_at(9) == model.overall[0]
    assert controller.house.ac_load_status.startswith("Learned from")
    # Kept across a restart, but not in the Reason sensor's attributes.
    assert "ac_load" not in controller.snapshot()["house"]
    saved = await controller.house._store.async_load()
    assert saved["ac_load"]["by_kind"]["hold"][1] >= 8
