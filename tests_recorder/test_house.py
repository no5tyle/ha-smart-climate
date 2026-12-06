"""Learning the house model from a real recorder."""

import math
from datetime import timedelta

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from tests_ha.conftest import set_ac, set_house, setup_entry


async def test_learns_the_house_from_recorder_history(recorder_mock, hass: HomeAssistant, services, freezer):
    """16 hours of an AC-off house warming in the sun: the model is learned from the recorder."""
    from pytest_homeassistant_custom_component.components.recorder.common import async_wait_recording_done

    from custom_components.smart_climate.const import CONF_SOLAR_POTENTIAL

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
        hass.states.async_set("sensor.solar_potential", str(round(sun, 2)), {"unit_of_measurement": "kW"})
        hass.states.async_set("binary_sensor.window", "off")
        await hass.async_block_till_done()
        t_in += (0.12 * (t_out - t_in) + 0.2 * sun + 0.05) * 0.25
        await async_wait_recording_done(hass)
    freezer.move_to(start + timedelta(hours=16, minutes=5))

    await hass.config.async_set_time_zone("Australia/Adelaide")
    set_house(hass)
    entry = await setup_entry(hass)
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_SOLAR_POTENTIAL: "sensor.solar_potential"}
    )
    await hass.async_block_till_done()
    controller = hass.config_entries.async_entries("smart_climate")[0].runtime_data
    await controller.house.async_learn()
    model = controller.house.model
    assert model is not None, controller.house.status
    assert model.reliable, controller.house.status
    assert abs(model.loss_per_h - 0.12) < 0.03
    assert abs(model.sun_per_h - 0.2) < 0.05
    assert controller.house.status.startswith("Learned from")
