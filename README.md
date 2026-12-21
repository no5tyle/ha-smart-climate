# Smart Climate for Home Assistant

Energy-aware control of a ducted (or any) air conditioner from Home Assistant:
electricity prices, solar and battery, the forecast, open windows and the time of
day, kept inside a comfort range you set.

> **Status:** early development (0.1.0). Working integration with a setup screen,
> tested end to end in Home Assistant's test harness.

**Installing with an AI agent?** Point it at [AGENT_INSTALL.md](AGENT_INSTALL.md): it
asks about your AC, power management, battery and solar forecasts before setting anything up.

## What it does

Smart Climate is cooling-first. The comfort range is the limits; the **target** (day
23 °C, night 21.5 °C by default) is where the house normally sits. Only cheap power cools
below the target, to the bottom of the range, storing cool for the evening. Heating is
off unless you turn on the **Heating** switch.

The engine looks at one snapshot of the house and returns a decision. The first
rule that applies wins:

| # | Situation | Decision |
|---|-----------|----------|
| 1 | No indoor temperature | Do nothing |
| 2 | Night and the AC is off | Leave it off; never start the AC at night |
| 3 | Paid to import (negative price while importing, or exports cost money) | Run hard: cool to the bottom of the range (fan high), or with heating on in heating season heat to the middle. Allowed with windows open and in the evening. Skipped when the house is already at or below the bottom of the range and not heating (the AC would only run its fan), and never cools on a cool day |
| 4 | A window is open | Switch off what Smart Climate started; if that would be a cooling run and the house is above the target, run fan only instead (the AC's own, or one off) until the windows shut or cooling is no longer wanted (a run started while a window was already open, i.e. being paid, first finishes its 15-minute minimum). If the rules below would otherwise cool or heat, the reason says so ("Window open, holding off: ...") and, with Control on, a "Close the windows" phone notification goes out once the block has held about 5 minutes: once per open-window episode (a restart doesn't start a new one; the windows must be seen shut), and not when the window opened during our run (that "Turned the AC off" notice asks instead) |
| 5 | Price spike (retailer flag or price over the spike setting) | Fan only, unless more than 2 °C outside the range (never starts the AC in the evening) |
| 6 | After the evening off time (default 18:00) until sunrise | At the off time, switch the AC off whoever started it; then don't start it |
| 7 | Cheap power: spare solar, or grid at or below the cheap price without draining the battery, once it's warmer outside than in, and not on a cool day | Pre-cool to the bottom of the range. If the price forecast shows an expensive period within the look-ahead window, start sooner (from the middle of the range on any day, or on hot days). With heating on, pre-heat in heating season. A pre-cool Smart Climate started keeps going for 15 minutes after the cheap power stops, so flickering curtailment doesn't flip it between pre-cooling and comfort |
| 8 | Cooler outside than in (by 3 °C), house not cold and not above the day maximum | Switch off what Smart Climate started and suggest opening up; above the maximum it cools as usual |
| 9 | Night and the AC is cooling | Cool to the night target (a heating run is left alone unless heating is on) |
| 10 | Too warm | Normally: once 1 °C over the target, cool to the target and hold it; a pre-cooled house drifts back up to it. Coasting (the battery powering the house, not just exporting, or peak price) or a cool day: only cool once above the range, just back inside it, then stop. On a hot day (forecast high 30 °C or more) a run Smart Climate started is left on at the top of the range instead, so it doesn't stop and restart at full power |
| 11 | Too cold (heating on, heating season only) | Heat to 1 °C inside the bottom of the range, then stop |
| 12 | Comfortable | Switch off what Smart Climate started |

**Protecting the compressor.** Once Smart Climate starts the AC it runs for at least 15 minutes, and once the AC stops it stays off for at least 10, so a jumpy price or flickering curtailment can't short-cycle it. Only a window opened during the run, the evening off time or a price spike ends a run early. Decisions use a 30-minute average of the import price (being paid to import still acts at once), battery and grid flows averaged over 5 minutes, and curtailment only once it has held for 3 minutes.

**Fan speed.** Runs use auto at the setpoint, medium while closing in, and high when
storing cool on cheap power. Night and coasting cap the fan at medium. If the house is
running away (1.5 °C or more off the setpoint and not improving after the AC has run for
15 minutes) the fan goes to boost (`focus`, or high on units without it) until the house
is clearly coming back. Both numbers are adjustable.

The idea: store cool in the house while power is cheap, then coast through the
evening on the cool house instead of the battery. At peak price with a low battery
the range also widens by 1 °C each way.

### Cool days

On a **cool day** (today's forecast high below 24 °C, the `cool_day_c` setting) the
house doesn't need storing cool and cheap or paid power would only make it cold. So
Smart Climate doesn't pre-cool or cool for being paid, and only cools once the house
is above the comfort range, back to just inside it.

### Heating guard rails

> **Heating isn't tested or finalised yet.** It is off by default; turn it on at your own risk.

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
| Battery power | Coasting when the battery is powering the house (discharge sold to the grid doesn't count) (W or kW; positive = discharging, or tick the invert box) |
| Price forecast | Pre-cooling before expensive periods (a sensor with a `forecasts` list, e.g. Amber's General Forecast) |
| Windows | Stops runs it started when a window opens; warns when the AC runs with one open; asks you to close up when an open window is stopping a planned run |
| Night mode switches | Night range; never starts the AC at night |
| Weather | Today's forecast high (hot days, cool days, heating season) and outdoor temperature |
| Notify service | Phone notifications |

It creates one device with:

- **Control** switch: on, it drives the AC; off, it only shows what it would do. Starts off.
- **Heating** switch: off (the default), it only ever cools; on, it may heat in heating season.
- **Evening off** switch and **Evening off time** (default on, 18:00): switches the AC off at that time
  whoever started it, and doesn't start it again until sunrise (except when paid to use power).
- **Reason** sensor: what it is doing and why, with every input and the full decision as attributes.
- **Rule** sensor: which rule applies (for automations and history).
- **Paused until** sensor and **Resume now** button: after someone changes the AC by hand
  (app, Apple Home, wall panel), it leaves the AC alone for 2 hours (configurable).
- Comfort range and target numbers (day/night min/max/target) and threshold numbers (spike price, solar
  surplus, heating-season and outdoor limits, cheap price, look-ahead hours, cooler-outside margin).
- **Planned AC power** and **House load without AC** sensors, for a battery optimiser such as
  PowerSync (see [The AC in a battery optimiser's load forecast](#the-ac-in-a-battery-optimisers-load-forecast)).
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
    acload.py        House load without the AC, and the AC's planned draw (pure Python)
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

## The Smart Climate card

Smart Climate works out a plan for the next day from the price and weather forecasts
(the **Plan** sensor) by running the same rules over each forecast period, assuming the
house is warm. The card ships with the integration and loads on every dashboard:

```yaml
type: custom:smart-climate-card
entity: sensor.smart_climate_<name>_plan
hours_back: 12
```

It is drawn in the PowerSync dashboard's style (same colours, fonts and card layout)
and follows Home Assistant's light or dark theme. It has four parts:

- **Smart Climate**: whether it's on, show only or paused, what it's doing and why,
  what the plan does now and next, live readings (inside, target, AC, AC today, import
  and feed-in prices, solar, battery) and the factors behind the decision.
- **Plan**: a timeline with the plan strip (past rules and planned windows), when the AC
  ran, inside/outside temperatures against the comfort range and target, and
  import/feed-in prices against the cheap, peak and spike thresholds. Solid before
  now, dashed planned.
- **Planned windows** and the **House model**.

For a full page like PowerSync's dashboard, put the card alone in a **panel** view with
`layout: board`. It then fills the page with PowerSync's background and lanes and adds
native controls: the AC (setpoint, mode, fan), zone dampers and a fan-only entity if you
list them, Smart Climate's switches and evening off time, and steppers for the comfort
range and thresholds.

```yaml
type: custom:smart-climate-card
entity: sensor.smart_climate_<name>_plan
layout: board
zones: [cover.living, cover.master]   # optional
fan: fan.ac_fan                       # optional
```

## The house model

Every night (and two minutes after start) Smart Climate fits a small model of the house
to up to 30 days of Home Assistant's history (as much as the recorder keeps; its default is 10 days, so raise `purge_keep_days`):

    warming with the AC off (°C/h) = loss × (outside − inside) + sun × solar kW + offset

It uses only periods when the AC has been off (fan only doesn't count) for 45 minutes and the windows are shut.

**Open windows and wind.** With a window open the house follows the outside temperature
faster (it heats up faster on a hot day and cools down faster on a cool evening), and
faster again in a breeze. From the periods when the AC was off and a window was open
the whole time, it learns two more numbers on top of the shut-house fit:

    loss with windows open = loss + open loss + open wind × wind km/h

The wind comes from the weather entity (`wind_speed`, converted to km/h; the hourly
forecast for the plan). Without wind data only the flat open loss is learned. The
open-window part is used only once both fits are good (R² 0.2 or better, with at least
6 hours of open-window data); until then it is shown in diagnostics
(`open_loss_per_h`, `open_wind_per_h`, `open_r2`, `open_reliable`) and in the learning
status, but has no effect. Once used, the plan assumes the windows stay as they are now.
The sun is the actual solar output, skipping periods when solar is curtailed (the
reading is capped then); without a solar sensor, the weather's UV index. With the AC power sensor it also learns the AC's typical draw. Everything is
read from Home Assistant: Solcast is never called.

The plan uses the model and PowerSync's Solcast forecast to predict the inside
temperature through the day (shown dashed on the card), and estimates the energy and
cost of each pre-cool window. With an AC energy meter, the card shows today's AC
energy and cost: free while solar is curtailed, the import price when importing,
and otherwise the feed-in price you gave up. A meter that hasn't reported for 30
minutes is treated as offline (some keep their last reading when they drop off Wi-Fi):
its power is ignored, the gap isn't counted in today's total, and diagnostics show
`ac_meter_stale`.

**Curtailment.** With a curtailment entity (PowerSync's DC Solar Curtailment), solar
being curtailed counts as free power: the AC pre-cools regardless of the solar and
battery readings, which wobble while the battery balances. Battery flows under
0.5 kW never count as running on the battery.

## The AC in a battery optimiser's load forecast

A battery optimiser that learns the house's load from history (PowerSync does) sees an
"average AC day": it expects the AC at the times it usually ran, not when Smart Climate's
plan will run it. Two sensors let it see the AC separately:

- **House load without AC** (kW): solar + grid import + battery discharge, less what the AC
  draws now, never below zero. Updated every 30 seconds. It needs the grid power sensor
  (solar and battery power count as 0 when not set). While the AC power meter has dropped out
  (no report for 30 minutes) it is unavailable if the AC may be running, and the whole
  house load while the AC is off.
- **Planned AC power** (kW): the AC's planned draw now, with a `planned_load` attribute
  listing `{start, end, power_kw}` windows from now to 48 hours ahead (not recorded). The
  plan's periods come first, each at what the AC was learned to draw in that kind of period
  (blast, pre-cool, hold, coast and so on) at that outdoor temperature (5 °C bands). Past the
  plan's end (it runs to about 04:30), each half-hour gets the AC's typical draw for that hour
  of the day. With **Control** off only the typical day is used.

The draws are learned nightly with the house model, from the AC power sensor and the Plan
sensor's history while Control was on (a kind needs 2 hours of data, an hour of the day 8
quarter-hours). Until then a pre-cool or blast counts as the AC's learned cooling draw (3 kW
before that's learned), a hold as half, a coast as a quarter, and a price spike, open-up or
evening as nothing. The learning status is the sensor's `learned` attribute.

In PowerSync, point the optimiser's load sensor at **House load without AC** and its planned
EV load sensor at **Planned AC power**, together, once the first has about a week of history
(PowerSync learns the load from it). Changing only one counts the AC twice or not at all.
PowerSync reads the planned load only in its optimiser.
