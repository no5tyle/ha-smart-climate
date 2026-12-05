# Smart Climate for Home Assistant

Energy-aware control of a ducted (or any) air conditioner from Home Assistant:
electricity prices, solar and battery, the forecast, open windows and the time of
day, kept inside a comfort range you set.

> **Status:** early development. The decision engine and its tests are in place;
> the Home Assistant integration layer is next.

## What it does

The engine looks at one snapshot of the house and returns a decision. The first
rule that applies wins:

| # | Situation | Decision |
|---|-----------|----------|
| 1 | No indoor temperature | Do nothing |
| 2 | Night and the AC is off | Leave it off; never start the AC at night |
| 3 | Paid to import (negative price while importing, or exports cost money) | Run hard: cool to the bottom of the range, or in heating season heat to the middle. Allowed with windows open |
| 4 | A window is open | Switch off what Smart Climate started |
| 5 | Price spike (retailer flag or price over the spike setting) | Fan only, unless more than 2 °C outside the range |
| 6 | Spare solar (big export with the battery full, or negative feed-in), daytime | Pre-cool on hot or warm days; in heating season, pre-heat to the middle |
| 7 | Night and the AC is running | Hold the night range using the AC's own thermostat |
| 8 | Too warm | Cool to 1 °C inside the top of the range, then stop |
| 9 | Too cold, heating season only | Heat to 1 °C inside the bottom of the range, then stop |
| 10 | Comfortable | Switch off what Smart Climate started |

At peak price with a low battery the range widens by 1 °C each way.

### Heating guard rails

Hot air from ceiling vents is uncomfortable on a warm day, so heating is only
ever chosen when **today's forecast high is 20 °C or below** and **it is under
22 °C outside**, and it never aims above the **middle** of the comfort range.
These are settings (`heat_season_max_c`, `no_heat_above_outdoor_c`).

## Layout

```
custom_components/smart_climate/
    engine.py        Pure-Python decision engine (no Home Assistant imports)
tests/
    test_engine.py   Scenario tests, including regressions from real runs
```

## Development

```bash
pip install pytest
pytest
```

The engine has no dependencies, so the tests run anywhere. Each bug found in real
use gets a regression test named after the date it was seen.

## Licence

Copyright (c) 2026 Simon Fuller. All rights reserved; see [LICENSE](LICENSE).
An open licence may be chosen later.

## Roadmap

- Home Assistant layer: config flow (pick the climate, price, solar, battery,
  window, forecast and night-mode entities), an on/off switch, comfort and
  threshold number entities, mode/reason sensors, diagnostics.
- Own-command tracking so manual changes (app, Apple Home, wall panel) pause it
  reliably without mistaking its own changes for manual ones.
- Per-room control with zone temperature sensors and dampers.
- Learning how fast the house heats and cools to time pre-cooling.
