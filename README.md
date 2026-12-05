# Smart Climate for Home Assistant

Energy-aware control of a ducted (or any) air conditioner from Home Assistant:
electricity prices, solar and battery, the forecast, open windows and the time of
day, kept inside a comfort range you set.

> **Status:** early development (0.1.0). Working integration with a setup screen,
> tested end to end in Home Assistant's test harness.

## What it does

Smart Climate is cooling-first. Whenever it cools, it cools to the **bottom** of the
comfort range. Heating is off unless you turn on the **Heating** switch.

The engine looks at one snapshot of the house and returns a decision. The first
rule that applies wins:

| # | Situation | Decision |
|---|-----------|----------|
| 1 | No indoor temperature | Do nothing |
| 2 | Night and the AC is off | Leave it off; never start the AC at night |
| 3 | Paid to import (negative price while importing, or exports cost money) | Run hard: cool to the bottom of the range, or (heating on, heating season) heat to the middle. Allowed with windows open |
| 4 | A window is open | Switch off what Smart Climate started |
| 5 | Price spike (retailer flag or price over the spike setting) | Fan only, unless more than 2 °C outside the range |
| 6 | Spare solar (big export with the battery full, or negative feed-in), daytime | Pre-cool on hot or warm days; with heating on in heating season, pre-heat to the middle |
| 7 | Night and the AC is cooling | Cool to the bottom of the night range (a heating run is left alone unless heating is on) |
| 8 | Too warm (above the top of the range) | Cool to the bottom of the range, then stop |
| 9 | Too cold (heating on, heating season only) | Heat to 1 °C inside the bottom of the range, then stop |
| 10 | Comfortable | Switch off what Smart Climate started |

At peak price with a low battery the range widens by 1 °C each way: cooling starts
later, but still aims for the normal bottom of the range.

### Heating guard rails

Heating is off by default (the **Heating** switch). When it is on, hot air from
ceiling vents is still uncomfortable on a warm day, so heating is only
ever chosen when **today's forecast high is 20 °C or below** and **it is under
22 °C outside**, and it never aims above the **middle** of the comfort range.
These are settings (`heat_season_max_c`, `no_heat_above_outdoor_c`).

## In Home Assistant

Set up under **Settings → Devices & services → Add integration → Smart Climate**. Only the
air conditioner is required; each extra entity enables more rules:

| Entity | Used for |
|--------|----------|
| Air conditioner (climate) | What it controls. Its current temperature is the indoor reading unless you pick a sensor |
| Import / export price | Paid-to-import, price spikes, peak-price range widening ($/kWh or c/kWh) |
| Price spike (binary sensor) | The retailer's spike flag |
| Grid power, solar power, battery level | Spare-solar pre-cooling (W or kW; grid positive = importing, or tick the invert box) |
| Windows | Stops runs it started when a window opens; warns when the AC runs with one open |
| Night mode switches | Night range; never starts the AC at night |
| Weather | Today's forecast high (hot days, heating season) and outdoor temperature |
| Notify service | Phone notifications |

It creates one device with:

- **Control** switch: on, it drives the AC; off, it only shows what it would do. Starts off.
- **Heating** switch: off (the default), it only ever cools; on, it may heat in heating season.
- **Reason** sensor: what it is doing and why, with every input and the full decision as attributes.
- **Rule** sensor: which rule applies (for automations and history).
- **Paused until** sensor and **Resume now** button: after someone changes the AC by hand
  (app, Apple Home, wall panel), it leaves the AC alone for 2 hours (configurable).
- Comfort range numbers (day/night min/max) and threshold numbers (spike price, solar
  surplus, heating-season and outdoor limits).
- A diagnostics download with the configuration, latest inputs, decision and command history.

It tells its own changes from manual ones by remembering what it asked for, because some
AC integrations report changes later from the device with a fresh context.

## Layout

```
custom_components/smart_climate/
    engine.py        Decision engine (pure Python)
    tracker.py       Own-command vs manual-change tracking (pure Python)
    readings.py      State parsing and unit conversion (pure Python)
    controller.py    Reads entities, asks the engine, drives the AC, notifications
    config_flow.py   Setup and options screens
    switch.py number.py sensor.py button.py diagnostics.py
tests/               Pure-Python tests, no Home Assistant needed
tests_ha/            End-to-end tests in Home Assistant's test harness
```

## Development

```bash
pip install pytest ruff
pytest                       # engine, tracker, readings
ruff check .

pip install pytest-homeassistant-custom-component pytest-freezer
pytest -p no:cacheprovider tests_ha   # runs the integration inside Home Assistant
```

Each bug found in real use gets a regression test named after the date it was seen.

## Licence

Copyright (c) 2026 Simon Fuller. All rights reserved; see [LICENSE](LICENSE).
An open licence may be chosen later.

## Roadmap

- Per-room control with zone temperature sensors and dampers.
- Learning how fast the house heats and cools to time pre-cooling.
