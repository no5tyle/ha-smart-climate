# Installing Smart Climate: a guide for AI agents

This page is for an AI agent (Claude, ChatGPT, Copilot or similar) helping someone
install and set up Smart Climate in their Home Assistant. If you are a person, the
[README](README.md) is the better read; you can also hand this page to your agent.

Smart Climate fits a lot of different houses, and most of its rules only switch on
when it is given the right entity. So **don't install it blind. Ask about the
person's setup first**, then map what they have onto the setup screen, and leave
anything they don't have empty.

## 1. Ask about their setup

Ask these in plain language, a few at a time, and skip any the person has already
answered. Where you can read their Home Assistant (an MCP server, the REST API or
the person pasting states), check the answers against live entities rather than
guessing entity ids.

**Home Assistant**

- What version of Home Assistant are they on? Smart Climate needs 2026.11 or later.
- Do they have HACS installed? (It is the easy way to install and update.)
- How long does their recorder keep history (`purge_keep_days`, 10 days by default)?
  The house model learns from up to 30 days, so more is better.

**Air conditioning**

- What AC do they have: ducted, split system, heat pump, evaporative? Brand and model?
- How does Home Assistant control it? For example AirTouch, MyAir/Advantage Air,
  Daikin, Mitsubishi (MELCloud), Fujitsu, ESPHome or an IR blaster (Broadlink,
  SmartIR), or a third-party integration. Which `climate.*` entity is it?
- Does that climate entity offer `cool`, `fan_only` and `off` modes, and which fan
  modes (`auto`, `low`, `medium`, `high`, `focus`/boost)? Smart Climate uses whichever exist.
- Is it zoned? Which zone entities (usually `cover.*` dampers) are there, and is
  there a separate fan entity?
- Is there a better indoor temperature sensor than the AC's own return-air reading
  (a room sensor in the main living area)?
- Do they measure what the AC draws: a power meter (W or kW) and/or an energy meter
  (kWh) on the AC circuit, such as a Shelly EM or a smart breaker? Installing a new
  meter on a mains circuit needs a licensed electrician in most countries.
- Do they want it ever to heat, or only cool? Heating is off by default, and
  **heating isn't tested or finalised yet**: say so, and recommend leaving it off
  for now.

**Electricity price**

- Who is their retailer, and are they on a wholesale or dynamic tariff (Amber
  Electric, Octopus Agile, Tibber, Flow Power) or a fixed time-of-use plan?
- Which entities give the current **import price** and **feed-in (export) price**?
  $/kWh and c/kWh both work.
- Is there a **price forecast** entity with a `forecasts` list (Amber's General
  Forecast and Feed In Forecast use `per_kwh` and `start_time`; `price` or `value`
  also work)?
- Is there a **price spike** binary sensor (Amber has one)?
- On a flat or time-of-use plan without a price entity, the price rules simply stay
  off. Mention that a template sensor for the current price would enable them.

**Solar, battery and power management**

- Do they have solar? Which entity is current solar output (W or kW)?
- Which entity is **grid power**, and is it positive when importing? (If it is
  negative when importing, tick the invert box.)
- Do they have a home battery (Tesla Powerwall, Sigenergy, Alpha ESS, SolarEdge,
  Sungrow, etc.)? Which entities give its **level** (%) and **power**, and is power
  positive when discharging?
- What manages the battery? For example **PowerSync**, Amber SmartShift, Tesla's own
  app, EMHASS, Predbat, Battery Sim or nothing. This matters for two things:
  - **Curtailment.** Does anything curtail solar when feed-in goes negative?
    PowerSync's DC Solar Curtailment entity can be given to Smart Climate so it
    treats curtailed solar as free cooling.
  - **Load forecasting.** If the optimiser learns the house's load from history,
    Smart Climate's *House load without AC* and *Planned AC power* sensors let it
    see the AC separately. See
    [The AC in a battery optimiser's load forecast](README.md#the-ac-in-a-battery-optimisers-load-forecast).
    Don't switch an optimiser over until the new load sensor has about a week of
    history, and change both of its sensors together.

**Solar and weather forecasts**

- Which **weather** entity do they use (Met.no, BOM, Open-Meteo, Pirate Weather)?
  It needs to answer `weather.get_forecasts` for today's high.
- Is there a better **outdoor temperature** sensor than the weather entity's?
- Where does their **solar forecast** come from: Solcast (via PowerSync or the
  Solcast integration), Forecast.Solar, or nothing? Smart Climate reads a forecast
  entity with `raw_forecast_values_kw` or `forecast_values_kw` (PowerSync's Solar
  Forecast) and a "solar potential now" entity (PowerSync's Solar Forecast Current).
  **Smart Climate never calls Solcast itself, and neither should you.** The free
  Solcast tier has a small daily call limit that the person's existing integration
  already uses. Only reuse forecast entities that are already in Home Assistant.

**The house and the people in it**

- Which window and door sensors should stop the AC when open?
- Is there a switch or `input_boolean` that means "night" or "bedtime"?
- What comfort range do they like by day and by night (defaults: day target 23 °C,
  night 21.5 °C)? When should the AC be switched off in the evening (default 18:00)?
- Which phone should get notifications (`notify.mobile_app_...`)?
- What's the climate like? The defaults suit a hot, dry Australian summer. In a
  humid or cold climate, the cool-day and heating-season thresholds may need moving.

## 2. Install

With HACS:

1. HACS → three-dot menu → **Custom repositories** → add
   `https://github.com/no5tyle/ha-smart-climate` as type **Integration**.
2. Find **Smart Climate** in HACS and download it.
3. Restart Home Assistant.

Without HACS, copy `custom_components/smart_climate` into the person's
`config/custom_components/` folder and restart.

Restarting interrupts every integration, including the AC and battery ones, so
check with the person first and avoid times when they are relying on them (an
evening peak, for example).

## 3. Set it up

**Settings → Devices & services → Add integration → Smart Climate.** Only the air
conditioner is required. Fill in the entities the person confirmed in step 1 and
leave the rest empty; every field can be changed later under **Configure**. The
table in the README's [In Home Assistant](README.md#in-home-assistant) section says
what each entity turns on.

Then set the comfort range, target and evening off time on the new device's number
and time entities, to what the person asked for.

## 4. Watch before it drives

The **Control** switch starts **off**: Smart Climate only shows what it would do.
Leave it off for a day or so and go through the **Reason** and **Rule** sensors and
the Plan with the person, so they can see it would behave the way they expect. Only
turn Control on when they say so.

Add the card to a dashboard to make this easier (see
[The Smart Climate card](README.md#the-smart-climate-card)):

```yaml
type: custom:smart-climate-card
entity: sensor.smart_climate_<name>_plan
```

## 5. Check it

- Download the entry's **diagnostics** (the device page → three-dot menu) and check
  the latest inputs: no `None` where the person gave an entity, prices in $/kWh,
  grid and battery power with the right sign.
- If grid or battery power has the wrong sign, use the invert boxes under
  **Configure**; don't build template sensors to flip them.
- The house model needs a few days of history (AC off, windows shut) before its
  predictions are reliable. Its learning status is on the card and in diagnostics.

## Things to leave to the person

Ask before you:

- turn on **Control** or **Heating** (heating isn't tested or finalised yet, so
  make sure they know that first),
- change any battery or battery-optimiser settings (reserve, grid charging, export,
  which load sensors it uses),
- restart Home Assistant,
- install hardware, or anything that touches mains wiring (that needs a licensed
  electrician).
