/**
 * Smart Climate card
 *
 * Explains what Smart Climate is doing now, what it plans for the next day,
 * and what it did over the last hours: a "right now" summary with live
 * readings and the factors behind the decision, a shared timeline with the
 * plan strip, temperatures and prices, the planned windows and the house
 * model.
 *
 * Drawn in the PowerSync dashboard's skin (same colour tokens, fonts and card
 * chrome) so the two read as one system. It follows Home Assistant's light or
 * dark theme.
 *
 *   type: custom:smart-climate-card
 *   entity: sensor.smart_climate_<name>_plan
 *   hours_back: 12        # history shown before now (default 12)
 *
 * As a full page, like PowerSync's dashboard (use it in a panel view), with
 * the AC, zone and Smart Climate controls drawn natively:
 *
 *   type: custom:smart-climate-card
 *   entity: sensor.smart_climate_<name>_plan
 *   layout: board
 *   zones:                # optional damper covers, front to back
 *     - cover.living
 *   fan: fan.ac_fan       # optional fan-only entity
 */

// Plan kinds, coloured with PowerSync's palette tokens.
const KINDS = {
  pre_cool: { label: 'Pre-cool', tag: 'Pre-cool', c: '--blue' },
  coast: { label: 'Coast', tag: 'Coast', c: '--amber' },
  hold: { label: 'Hold target', tag: 'Hold', c: '--green' },
  spike: { label: 'Price spike', tag: 'Spike', c: '--red' },
  blast: { label: 'Paid to use power', tag: 'Paid', c: '--purple' },
  open_up: { label: 'Cooler outside', tag: 'Open up', c: '--cyan' },
  evening: { label: 'Evening off', tag: 'Off', c: '--hold', text: '--fg-2' },
  night: { label: 'Night', tag: 'Night', c: '--twilight', text: '--fg-2' },
};

// Past rules → the plan kind they correspond to.
const RULE_KIND = {
  paid_to_import: 'blast',
  pre_cool: 'pre_cool',
  spare_solar: 'pre_cool',
  price_spike: 'spike',
  price_spike_too_hot: 'spike',
  price_spike_too_cold: 'spike',
  evening_off: 'evening',
  cooler_outside: 'open_up',
  coasting: 'coast',
  cooling: 'hold',
  heating: 'hold',
  comfortable: 'hold',
  night_off: 'night',
  night_hold: 'night',
  window_open: 'open_up',
  min_run: 'hold',
  min_off: 'coast',
};

// Series colours follow PowerSync: home purple, import cyan, export red.
const SERIES = {
  inside: { label: 'Inside', c: '--purple' },
  outside: { label: 'Outside', c: '--amber' },
  setpoint: { label: 'AC setpoint', c: '--fg-2' },
  import: { label: 'Import', c: '--cyan' },
  export: { label: 'Feed-in', c: '--red' },
};

// PowerSync's design tokens (powersync.cc/app), dark and light.
const DARK_TOKENS = `
  --bg: #060a14; --bg-2: #0b1120; --card: #0f1629; --card-hi: #141c35;
  --fg: #e8edf5; --fg-2: #8892a8; --muted: #63708c;
  --blue: #3b82f6; --cyan: #00d4ff; --green: #00e68a; --yellow: #fbbf24; --red: #ff4d6a; --amber: #f59e0b; --purple: #a78bfa;
  --past: #ffffff05; --grid-line: #3b82f61a; --hold: #44506e; --twilight: #3b4a7a;
  --border: #3b82f624; --border-hi: #3b82f647; --border-subtle: #ffffff0f; --on-accent: #0a0e1a;
  --tint-green: #00e68a12; --tint-amber: #f59e0b14; --tint-red: #ff4d6a14; --tint-cyan: #00d4ff12;
  --shadow: 0 1px 3px #0000004d, 0 0 0 1px #3b82f60f;
  --pop: #121a31; --pop-shadow: 0 18px 50px #00000080, 0 2px 8px #00000060;
  --bg-image: radial-gradient(120% 60% at 50% 0%, #3b82f608 0%, transparent 70%), linear-gradient(#060a14, #080d1a);
  color-scheme: dark;`;
const LIGHT_TOKENS = `
  --bg: #f4f7fb; --bg-2: #edf2f8; --card: #ffffff; --card-hi: #e8eef7;
  --fg: #17243a; --fg-2: #354963; --muted: #485c76;
  --blue: #2878f0; --cyan: #009dcc; --green: #00b86b; --yellow: #d99a00; --red: #ff3158; --amber: #e08600; --purple: #9455ed;
  --past: #334c700a; --grid-line: #334c701f; --hold: #b8c4d6; --twilight: #b7c4dc;
  --border: #334c7038; --border-hi: #334c7066; --border-subtle: #334c701f; --on-accent: #ffffff;
  --tint-green: #00b86b14; --tint-amber: #ef930014; --tint-red: #ff315812; --tint-cyan: #009dcc12;
  --shadow: 0 1px 4px #1e325014, 0 0 0 1px #334c700a;
  --pop: #ffffff; --pop-shadow: 0 18px 50px #17243a2e, 0 2px 8px #17243a1a;
  --bg-image: linear-gradient(#f4f7fb, #eaf0f8);
  color-scheme: light;`;

// The same tokens as plain values, for SVG attributes: no computed-style lookups.
const parseTokens = (str) =>
  Object.fromEntries(
    str
      .split(';')
      .map((part) => part.trim().match(/^(--[\w-]+):\s*(.+)$/))
      .filter(Boolean)
      .map((m) => [m[1], m[2].trim()]),
  );
const TOKENS = { dark: parseTokens(DARK_TOKENS), light: parseTokens(LIGHT_TOKENS) };

const FONTS_ID = 'power-sync-board-fonts'; // shared with PowerSync, loaded once
const FONTS_URL =
  'https://fonts.googleapis.com/css2?family=DM+Sans:opsz,wght@9..40,400;9..40,500;9..40,600;9..40,700&family=JetBrains+Mono:wght@400;500;600&display=swap';

const HISTORY_REFRESH_MS = 5 * 60 * 1000;
const SVG_NS = 'http://www.w3.org/2000/svg';

function esc(value) {
  return String(value ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
}

function num(value) {
  const n = typeof value === 'number' ? value : parseFloat(value);
  return Number.isFinite(n) ? n : null;
}

// Price in $/kWh as text: "12.3c", or dollars from $1.
function cents(price, digits = 1) {
  if (price === null || price === undefined) return '–';
  if (Math.abs(price) >= 1) return `$${price.toFixed(2)}`;
  return `${(price * 100).toFixed(digits)}c`;
}

function fix(value, digits = 1) {
  return value === null || value === undefined || !Number.isFinite(value) ? '–' : value.toFixed(digits);
}

function kwText(kw) {
  if (kw === null || kw === undefined) return '–';
  const a = Math.abs(kw);
  return a < 1 ? `${Math.round(a * 1000)} W` : `${a.toFixed(1)} kW`;
}

function duration(mins) {
  if (mins < 60) return `${mins} min`;
  const h = Math.floor(mins / 60);
  const r = mins % 60;
  return r ? `${h} h ${r} min` : `${h} h`;
}

class SmartClimateCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: 'open' });
    this._history = null;
    this._historyAt = 0;
    this._historyLoading = false;
    this._signature = '';
    this._renderQueued = false;
    this._pending = {}; // entity_id -> { v, at }: values sent but not yet reported back
    this.shadowRoot.addEventListener('click', (e) => this._onClick(e));
    this.shadowRoot.addEventListener('change', (e) => this._onChange(e));
    this.shadowRoot.addEventListener('input', (e) => this._onInput(e));
  }

  static getStubConfig(hass) {
    const plan = Object.keys(hass.states).find((id) => id.startsWith('sensor.smart_climate_') && id.endsWith('_plan'));
    return { entity: plan || 'sensor.smart_climate_plan' };
  }

  setConfig(config) {
    if (!config.entity) throw new Error('Set entity to the Smart Climate plan sensor');
    this._config = { hours_back: 12, ...config };
    this._signature = '';
    this._history = null;
    this._scheduleRender();
  }

  set hass(hass) {
    this._hass = hass;
    const theme = hass?.themes?.darkMode === false ? 'light' : 'dark';
    if (this.getAttribute('data-theme') !== theme) this.setAttribute('data-theme', theme);
    const ids = this._ids();
    const sig = ids
      ? [ids.plan, ids.reason, ids.control, this._snapshot()?.entities?.climate, ...(this._board() ? this._watchIds() : [])]
          .map((id) => hass.states[id]?.last_updated)
          .join('|') + theme
      : '';
    if (sig !== this._signature) {
      this._signature = sig;
      this._scheduleRender();
    }
    if (Date.now() - this._historyAt > HISTORY_REFRESH_MS) this._loadHistory();
  }

  getCardSize() {
    return 16;
  }

  getGridOptions() {
    return { columns: 'full', min_columns: 6 };
  }

  _board() {
    return this._config?.layout === 'board';
  }

  connectedCallback() {
    this._scheduleRender();
    if (!document.getElementById(FONTS_ID)) {
      const link = document.createElement('link');
      link.id = FONTS_ID;
      link.rel = 'stylesheet';
      link.href = FONTS_URL;
      document.head.appendChild(link);
    }
    if (!this._resize && 'ResizeObserver' in window) {
      let lastWidth = 0;
      this._resize = new ResizeObserver((entries) => {
        const w = Math.round(entries[0]?.contentRect?.width || 0);
        if (w && w !== lastWidth) {
          lastWidth = w;
          this._scheduleRender();
        }
      });
      this._resize.observe(this);
    }
  }

  disconnectedCallback() {
    this._resize?.disconnect();
    this._resize = null;
  }

  // ---------------------------------------------------------------- data

  _ids() {
    const plan = this._config?.entity;
    if (!plan) return null;
    const base = plan.replace(/^sensor\./, '').replace(/_plan$/, '');
    return {
      plan,
      reason: `sensor.${base}_reason`,
      rule: `sensor.${base}_rule`,
      control: `switch.${base}_control`,
    };
  }

  _snapshot() {
    const ids = this._ids();
    return ids && this._hass?.states[ids.reason]?.attributes;
  }

  _use12h() {
    const fmt = this._hass?.locale?.time_format;
    if (fmt === '12') return true;
    if (fmt === '24') return false;
    try {
      return new Intl.DateTimeFormat(this._hass?.locale?.language || undefined, { hour: 'numeric' }).resolvedOptions().hour12 === true;
    } catch (_) {
      return false;
    }
  }

  // Time in Home Assistant's time zone, 12 or 24 hour as the user set it,
  // with the weekday in front when it isn't today (as PowerSync does).
  _fmtTime(date, withDay = false) {
    const tz = this._hass?.config?.time_zone;
    const lang = this._hass?.locale?.language || 'en-AU';
    const h12 = this._use12h();
    const time = new Intl.DateTimeFormat(lang, { hour: h12 ? 'numeric' : '2-digit', minute: '2-digit', hour12: h12, timeZone: tz }).format(date);
    if (!withDay) return time;
    const day = new Intl.DateTimeFormat(lang, { weekday: 'short', timeZone: tz }).format(date);
    const today = new Intl.DateTimeFormat(lang, { weekday: 'short', timeZone: tz }).format(new Date());
    return day === today ? time : `${day} ${time}`;
  }

  async _loadHistory() {
    const snap = this._snapshot();
    const ids = this._ids();
    if (!this._hass || !snap?.entities || this._historyLoading) return;
    this._historyLoading = true;
    this._historyAt = Date.now();
    const e = snap.entities;
    const wanted = [e.climate, e.indoor, e.outdoor || e.weather, e.import_price, e.export_price, ids.rule].filter(Boolean);
    const start = new Date(Date.now() - this._config.hours_back * 3600 * 1000);
    try {
      const result = await this._hass.callWS({
        type: 'history/history_during_period',
        start_time: start.toISOString(),
        end_time: new Date().toISOString(),
        entity_ids: wanted,
        minimal_response: false,
        no_attributes: false,
        significant_changes_only: false,
      });
      this._history = this._parseHistory(result || {}, e, ids);
    } catch (err) {
      console.warn('Smart Climate card: history unavailable', err);
      this._history = this._history || null;
    } finally {
      this._historyLoading = false;
      this._scheduleRender();
    }
  }

  _rows(result, id) {
    let attrs = {};
    return (result[id] || []).map((row) => {
      if (row.a) attrs = row.a;
      return { t: new Date((row.lu ?? row.lc) * 1000), s: row.s, a: attrs };
    });
  }

  _parseHistory(result, e, ids) {
    const climate = this._rows(result, e.climate);
    const inside = e.indoor
      ? this._rows(result, e.indoor).map((r) => ({ t: r.t, v: num(r.s) }))
      : climate.map((r) => ({ t: r.t, v: num(r.a.current_temperature) }));
    const outside = e.outdoor
      ? this._rows(result, e.outdoor).map((r) => ({ t: r.t, v: num(r.s) }))
      : this._rows(result, e.weather).map((r) => ({ t: r.t, v: num(r.a.temperature) }));
    const setpoint = climate.map((r) => ({
      t: r.t,
      v: ['off', 'fan_only', 'unavailable', 'unknown'].includes(r.s) ? null : num(r.a.temperature),
    }));
    const running = climate.map((r) => ({ t: r.t, v: r.s }));
    const imp = this._rows(result, e.import_price).map((r) => ({ t: r.t, v: num(r.s) }));
    const exp = this._rows(result, e.export_price).map((r) => ({ t: r.t, v: num(r.s) }));
    const rules = this._rows(result, ids.rule).map((r) => ({ t: r.t, v: RULE_KIND[r.s] || null }));
    return { inside, outside, setpoint, running, imp, exp, rules };
  }

  // -------------------------------------------------------------- render

  _scheduleRender() {
    if (this._renderQueued) return;
    this._renderQueued = true;
    // A microtask, not requestAnimationFrame: rAF pauses in background tabs
    // and some app web views (PowerSync's cards do the same).
    queueMicrotask(() => {
      this._renderQueued = false;
      if (this.isConnected) this._render();
    });
  }

  _render() {
    if (!this._hass || !this._config) return;
    const ids = this._ids();
    const planState = this._hass.states[ids.plan];
    const snap = this._snapshot();
    if (!planState || !snap) {
      this.shadowRoot.innerHTML = `<style>${this._css()}</style><ha-card><div class="wrap"><section class="card"><p class="empty">Smart Climate entities not found (${esc(ids.plan)}).</p></section></div></ha-card>`;
      return;
    }
    const plan = planState.attributes;
    const windows = (plan.windows || []).map((w) => ({ ...w, startD: new Date(w.start), endD: new Date(w.end) }));
    const slots = (plan.slots || []).map((s) => ({ ...s, startD: new Date(s.start), endD: new Date(s.end) }));
    const updated = plan.generated_at ? this._fmtTime(new Date(plan.generated_at)) : null;

    if (this._board()) {
      this._renderBoard(snap, windows, updated);
    } else this._apply(`
      <style>${this._css()}</style>
      <ha-card>
        <div class="wrap">
          <section class="card">
            <div class="card-h"><h2>Smart Climate</h2>${updated ? `<span class="meta">Updated <span class="num">${esc(updated)}</span></span>` : ''}</div>
            ${this._now(snap, windows)}
          </section>
          <section class="card">
            <div class="card-h"><h2>Plan</h2><span class="meta">Last ${esc(this._config.hours_back)} h and the forecast ahead</span></div>
            <div class="legend">${this._legend(windows)}</div>
            <div class="chart" id="chart" style="min-height:${this._chartH || 0}px"></div>
          </section>
          <div class="foot-grid">
            <section class="card">
              <div class="card-h"><h2>Planned windows</h2><span class="meta">From the price and weather forecasts</span></div>
              <div class="windows">${windows.map((w) => this._window(w)).join('') || '<p class="empty">No price forecast yet.</p>'}</div>
              <p class="hint">Each window's rule assumes a warm house; the predicted inside temperature comes from the house model. Live decisions use the real temperature and battery.</p>
            </section>
            ${this._houseModel(snap)}
          </div>
        </div>
      </ha-card>`);
    const chart = this.shadowRoot.getElementById('chart');
    try {
      this._drawChart(chart, snap, slots);
    } catch (err) {
      // Say why on the card rather than leaving a blank space.
      console.error('Smart Climate card: chart failed', err);
      chart.innerHTML = `<p class="empty">The chart couldn’t be drawn: ${esc(err?.message || err)}</p>`;
    }
  }

  // Update the shadow DOM in place: only nodes that changed are touched, so
  // a tap on a control doesn't rebuild the page under your finger (which
  // lost the scroll position in some browsers). The chart keeps its element
  // and is redrawn inside it.
  _apply(html) {
    const root = this.shadowRoot;
    const tpl = document.createElement('template');
    tpl.innerHTML = html;
    if (!root.firstChild) {
      root.appendChild(tpl.content);
      return;
    }
    const morph = (a, b) => {
      if (a.nodeType !== b.nodeType || a.nodeName !== b.nodeName) {
        a.replaceWith(b);
        return;
      }
      if (a.nodeType !== Node.ELEMENT_NODE) {
        if (a.nodeValue !== b.nodeValue) a.nodeValue = b.nodeValue;
        return;
      }
      for (const { name } of [...a.attributes]) if (!b.hasAttribute(name)) a.removeAttribute(name);
      for (const { name, value } of [...b.attributes]) if (a.getAttribute(name) !== value) a.setAttribute(name, value);
      if (a.nodeName === 'INPUT' && a.value !== b.getAttribute('value') && a !== root.activeElement) a.value = b.getAttribute('value') ?? '';
      if (a.id === 'chart') return;
      morphChildren(a, b);
    };
    const morphChildren = (a, b) => {
      const ac = [...a.childNodes];
      const bc = [...b.childNodes];
      if (ac.length !== bc.length) {
        a.replaceChildren(...bc);
        return;
      }
      ac.forEach((n, i) => morph(n, bc[i]));
    };
    morphChildren(root, tpl.content);
  }

  // ---------------------------------------------------------------- board

  // Smart Climate's own entities, found by translation key on the plan
  // sensor's device, with the usual entity IDs as a fallback.
  _ents() {
    const hass = this._hass;
    const base = this._config.entity.replace(/^sensor\./, '').replace(/_plan$/, '');
    const reg = hass.entities || {};
    const device = reg[this._config.entity]?.device_id;
    const byKey = {};
    for (const e of Object.values(reg)) {
      if (e.platform === 'smart_climate' && e.translation_key && (!device || e.device_id === device)) byKey[e.translation_key] = e.entity_id;
    }
    const guess = {
      control: `switch.${base}_control`,
      heating: `switch.${base}_heating`,
      evening_off: `switch.${base}_evening_off`,
      off_time: `time.${base}_evening_off_time`,
      resume: `button.${base}_resume_now`,
      paused_until: `sensor.${base}_paused_until`,
      day_target_c: `number.${base}_day_target`,
      night_target_c: `number.${base}_night_target`,
      day_min_c: `number.${base}_day_minimum`,
      day_max_c: `number.${base}_day_maximum`,
      night_min_c: `number.${base}_night_minimum`,
      night_max_c: `number.${base}_night_maximum`,
      cheap_price: `number.${base}_cheap_price`,
      spike_price: `number.${base}_spike_price`,
      lookahead_h: `number.${base}_look_ahead_for_expensive_prices`,
      surplus_kw: `number.${base}_solar_surplus`,
      cooler_outside_c: `number.${base}_cooler_outside_by`,
      cool_day_c: `number.${base}_cool_day_when_forecast_high_below`,
      runaway_over_c: `number.${base}_running_away_above_setpoint_by`,
      runaway_minutes: `number.${base}_running_away_after`,
      heat_season_max_c: `number.${base}_heat_only_when_forecast_high_below`,
      no_heat_above_outdoor_c: `number.${base}_no_heating_when_outside_above`,
    };
    const out = {};
    for (const [key, id] of Object.entries(guess)) out[key] = byKey[key] || (hass.states[id] ? id : null);
    return out;
  }

  _watchIds() {
    const e = this._ents();
    return [...Object.values(e), ...(this._config.zones || []), this._config.fan].filter(Boolean);
  }

  _lanes() {
    const w = this.getBoundingClientRect().width || 1200;
    return w >= 1180 ? 3 : w >= 760 ? 2 : 1;
  }

  _renderBoard(snap, windows, updated) {
    const cards = {
      ac: this._acCard(snap),
      zones: this._zonesCard(),
      sc: this._scCard(snap),
      comfort: this._comfortCard(),
      thresholds: this._thresholdsCard(),
      windows: `
        <section class="card">
          <div class="card-h"><h2>Planned windows</h2><span class="meta">From the price and weather forecasts</span></div>
          <div class="windows">${windows.map((w) => this._window(w)).join('') || '<p class="empty">No price forecast yet.</p>'}</div>
          <p class="hint">Each window's rule assumes a warm house; the predicted inside temperature comes from the house model. Live decisions use the real temperature and battery.</p>
        </section>`,
      house: this._houseModel(snap),
    };
    const layout = {
      3: [['ac', 'zones', 'house'], ['sc', 'comfort', 'thresholds'], ['windows']],
      2: [['ac', 'zones', 'sc', 'comfort'], ['windows', 'thresholds', 'house']],
      1: [['ac', 'sc', 'windows', 'zones', 'comfort', 'thresholds', 'house']],
    }[this._lanes()];
    this._apply(`
      <style>${this._css()}</style>
      <ha-card class="board">
        <div class="wrap">
          <section class="card">
            <div class="card-h"><h2>Smart Climate</h2>${updated ? `<span class="meta">Updated <span class="num">${esc(updated)}</span></span>` : ''}</div>
            ${this._now(snap, windows)}
          </section>
          <section class="card">
            <div class="card-h"><h2>Plan</h2><span class="meta">Last ${esc(this._config.hours_back)} h and the forecast ahead</span></div>
            <div class="legend">${this._legend(windows)}</div>
            <div class="chart" id="chart" style="min-height:${this._chartH || 0}px"></div>
          </section>
          <div class="lanes" style="--lanes:${layout.length}">
            ${layout.map((lane) => `<div class="lane">${lane.map((k) => cards[k]).join('')}</div>`).join('')}
          </div>
        </div>
      </ha-card>`);
  }

  // Value shown for an entity: a pending (just sent) value wins for 8 s.
  _val(id) {
    const p = this._pending[id];
    if (p && Date.now() - p.at < 8000) return p.v;
    delete this._pending[id];
    return this._hass.states[id]?.state;
  }

  _pv(key) {
    const p = this._pending[key];
    return p && Date.now() - p.at < 8000 ? p.v : undefined;
  }

  _row(label, hint, control) {
    return `<div class="row2"><span class="lab">${esc(label)}${hint ? `<small>${esc(hint)}</small>` : ''}</span>${control}</div>`;
  }

  _switch(id) {
    if (!id) return '';
    const on = this._val(id) === 'on';
    return `<button class="switch" type="button" role="switch" aria-checked="${on}" data-act="toggle" data-id="${esc(id)}"></button>`;
  }

  // A stepper for a number entity; $/kWh values are shown in cents.
  _stepper(id, opts = {}) {
    const st = this._hass.states[id];
    if (!st) return '<span class="hint">–</span>';
    const a = st.attributes || {};
    const v = num(this._val(id));
    const unit = a.unit_of_measurement || '';
    const priced = unit === '$/kWh';
    const text = v == null ? '–' : priced ? `${Math.round(v * 100)}c` : `${Number.isInteger(v) ? v : v.toFixed(1)}${unit === '°C' ? '°' : unit ? ` ${unit}` : ''}`;
    const step = opts.step ?? a.step ?? 1;
    return `<div class="stepper">
        <button type="button" data-act="step" data-id="${esc(id)}" data-d="-1" ${v != null && v - step < (a.min ?? -Infinity) - 1e-9 ? 'disabled' : ''} aria-label="Lower">−</button>
        <output class="num">${esc(text)}</output>
        <button type="button" data-act="step" data-id="${esc(id)}" data-d="1" ${v != null && v + step > (a.max ?? Infinity) + 1e-9 ? 'disabled' : ''} aria-label="Raise">+</button>
      </div>`;
  }

  _acCard(snap) {
    const id = snap.entities?.climate;
    const st = id && this._hass.states[id];
    if (!st) return '';
    const a = st.attributes;
    const mode = this._val(id);
    const MODES = { off: 'Off', cool: 'Cool', heat: 'Heat', heat_cool: 'Auto', dry: 'Dry', fan_only: 'Fan' };
    const modes = Object.keys(MODES).filter((m) => (a.hvac_modes || []).includes(m));
    const fanNow = this._pv(`${id}#fan`) ?? a.fan_mode;
    const temp = num(this._pv(`${id}#temp`) ?? a.temperature);
    const seg = (items, cur, act) =>
      `<div class="seg" style="--n:${items.length}">${items
        .map(([v, label]) => `<button type="button" aria-pressed="${v === cur}" data-act="${act}" data-id="${esc(id)}" data-v="${esc(v)}">${esc(label)}</button>`)
        .join('')}</div>`;
    const fanItem = (f) => [f, f === 'focus' ? 'Boost' : f.charAt(0).toUpperCase() + f.slice(1)];
    return `
      <section class="card">
        <div class="card-h"><h2>Air conditioning</h2><span class="meta">${esc(a.friendly_name || id)}</span></div>
        <div class="ac-top">
          <div class="stat"><span class="k">Inside</span><span class="v num" style="color:var(--purple)">${esc(fix(num(a.current_temperature)))}<small>°C</small></span></div>
          <div class="field"><span class="lab">Setpoint</span>
            <div class="stepper big">
              <button type="button" data-act="temp" data-id="${esc(id)}" data-d="-1" ${mode === 'off' ? 'disabled' : ''} aria-label="Lower">−</button>
              <output class="num">${temp == null ? '–' : `${temp}°`}</output>
              <button type="button" data-act="temp" data-id="${esc(id)}" data-d="1" ${mode === 'off' ? 'disabled' : ''} aria-label="Raise">+</button>
            </div>
          </div>
        </div>
        <div class="field"><span class="lab">Mode</span>${seg(modes.map((m) => [m, MODES[m]]), mode, 'mode')}</div>
        ${(a.fan_modes || []).length ? `<div class="field"><span class="lab">Fan</span>${seg(a.fan_modes.map(fanItem), fanNow, 'fan')}</div>` : ''}
        ${snap.owns_ac ? '<p class="hint">Smart Climate set this. A change here pauses it for a while.</p>' : '<p class="hint">A change here pauses Smart Climate for a while.</p>'}
      </section>`;
  }

  _zonesCard() {
    const zones = (this._config.zones || []).filter((z) => this._hass.states[z]);
    const fan = this._config.fan && this._hass.states[this._config.fan];
    if (!zones.length && !fan) return '';
    const rows = zones.map((z) => {
      const st = this._hass.states[z];
      const pos = num(this._val(`${z}#pos`) ?? st.attributes.current_position) ?? (st.state === 'open' ? 100 : 0);
      const name = (st.attributes.friendly_name || z).replace(/\s*damper$/i, '');
      return `<div class="zone">
          <div class="row2"><span class="lab">${esc(name)}</span><output class="num">${esc(Math.round(pos))}%</output></div>
          <input type="range" min="0" max="100" step="5" value="${esc(pos)}" data-act="pos" data-id="${esc(z)}" aria-label="${esc(name)} damper">
        </div>`;
    });
    let fanRow = '';
    if (fan) {
      const id = this._config.fan;
      const on = this._val(id) === 'on';
      const pct = num(this._pv(`${id}#pct`) ?? fan.attributes.percentage) ?? 0;
      const speeds = [
        [33, 'Low'],
        [67, 'Med'],
        [100, 'High'],
      ];
      const cur = on ? speeds.reduce((a, b) => (Math.abs(b[0] - pct) < Math.abs(a[0] - pct) ? b : a))[0] : null;
      fanRow = `<div class="zone">
          ${this._row('Fan only', 'Air moves without cooling', this._switch(id))}
          <div class="seg" style="--n:3">${speeds
            .map(([v, l]) => `<button type="button" aria-pressed="${v === cur}" data-act="pct" data-id="${esc(id)}" data-v="${v}">${l}</button>`)
            .join('')}</div>
        </div>`;
    }
    return `
      <section class="card">
        <div class="card-h"><h2>Zones</h2><span class="meta">Damper opening</span></div>
        <div class="zones">${rows.join('')}${fanRow}</div>
      </section>`;
  }

  _scCard(snap) {
    const e = this._ents();
    const paused = snap.on_hold && snap.hold_until;
    const offTime = String(this._val(e.off_time) || '').slice(0, 5);
    return `
      <section class="card">
        <div class="card-h"><h2>Smart Climate controls</h2></div>
        <div class="switch-list">
          ${this._row('Smart Climate', snap.enabled ? 'Controls the AC' : 'Show only: plans but sends nothing', this._switch(e.control))}
          ${paused ? `<div class="callout amber"><b>Paused until ${esc(this._fmtTime(new Date(snap.hold_until), true))}</b><span>The AC was changed by hand.</span></div>
            ${e.resume ? `<button type="button" class="btn quiet" data-act="press" data-id="${esc(e.resume)}">Resume now</button>` : ''}` : ''}
          ${this._row('Switch off in the evening', 'AC off until sunrise', this._switch(e.evening_off))}
          ${e.off_time ? this._row('Off at', '', `<input type="time" class="timing-input clock num" value="${esc(offTime)}" data-act="time" data-id="${esc(e.off_time)}">`) : ''}
          ${this._row('Allow heating', 'Only on cold days', this._switch(e.heating))}
        </div>
      </section>`;
  }

  _comfortCard() {
    const e = this._ents();
    const pair = (label, k) => (e[k] ? this._row(label, '', this._stepper(e[k])) : '');
    return `
      <section class="card">
        <div class="card-h"><h2>Comfort</h2><span class="meta">°C</span></div>
        <div class="opt-section first"><span class="opt-h">Day</span>
          ${pair('Target', 'day_target_c')}${pair('Minimum', 'day_min_c')}${pair('Maximum', 'day_max_c')}
        </div>
        <div class="opt-section"><span class="opt-h">Night</span>
          ${pair('Target', 'night_target_c')}${pair('Minimum', 'night_min_c')}${pair('Maximum', 'night_max_c')}
        </div>
      </section>`;
  }

  _thresholdsCard() {
    const e = this._ents();
    const row = (label, hint, k) => (e[k] ? this._row(label, hint, this._stepper(e[k])) : '');
    return `
      <section class="card">
        <div class="card-h"><h2>Thresholds</h2></div>
        <div class="opt-section first"><span class="opt-h">Prices and solar</span>
          ${row('Cheap price', 'Cool freely at or below', 'cheap_price')}
          ${row('Spike price', 'Treat as a price spike from', 'spike_price')}
          ${row('Look ahead', 'For expensive prices', 'lookahead_h')}
          ${row('Solar surplus', 'Spare solar to use', 'surplus_kw')}
        </div>
        <div class="opt-section"><span class="opt-h">Weather</span>
          ${row('Cooler outside by', 'Open up instead of cooling', 'cooler_outside_c')}
          ${row('Cool day below', 'Forecast high; no pre-cooling', 'cool_day_c')}
        </div>
        <div class="opt-section"><span class="opt-h">Fan boost</span>
          ${row('When off the setpoint by', '', 'runaway_over_c')}
          ${row('After', 'Not improving for', 'runaway_minutes')}
        </div>
        <div class="opt-section"><span class="opt-h">Heating</span>
          ${row('Heat only if forecast below', '', 'heat_season_max_c')}
          ${row('No heat if outside above', '', 'no_heat_above_outdoor_c')}
        </div>
      </section>`;
  }

  // -------------------------------------------------------------- actions

  _send(domain, service, data) {
    return this._hass.callService(domain, service, data).catch((err) => {
      console.error('Smart Climate card:', err);
      this._pending = {};
      this._scheduleRender();
    });
  }

  _hold(key, v) {
    this._pending[key] = { v, at: Date.now() };
    this._signature = '';
    this._scheduleRender();
  }

  _onClick(e) {
    const b = e.target.closest?.('[data-act]');
    if (!b || b.disabled || !this._hass) return;
    const { act, id } = b.dataset;
    const st = this._hass.states[id];
    if (act === 'toggle') {
      const on = this._val(id) === 'on';
      this._hold(id, on ? 'off' : 'on');
      this._send(id.split('.')[0], on ? 'turn_off' : 'turn_on', { entity_id: id });
    } else if (act === 'step' && st) {
      const a = st.attributes;
      const cur = num(this._val(id)) ?? num(st.state) ?? 0;
      const step = a.step ?? 1;
      const next = Math.round((cur + Number(b.dataset.d) * step) / step) * step;
      const v = Math.min(a.max ?? Infinity, Math.max(a.min ?? -Infinity, Number(next.toFixed(4))));
      this._hold(id, String(v));
      this._send('number', 'set_value', { entity_id: id, value: v });
    } else if (act === 'temp' && st) {
      const a = st.attributes;
      const step = a.target_temp_step || 0.5;
      const cur = num(this._pv(`${id}#temp`) ?? a.temperature) ?? 21;
      const v = Math.min(a.max_temp ?? 35, Math.max(a.min_temp ?? 10, cur + Number(b.dataset.d) * step));
      this._hold(`${id}#temp`, v);
      this._send('climate', 'set_temperature', { entity_id: id, temperature: v });
    } else if (act === 'mode') {
      this._hold(id, b.dataset.v);
      this._send('climate', 'set_hvac_mode', { entity_id: id, hvac_mode: b.dataset.v });
    } else if (act === 'fan') {
      this._hold(`${id}#fan`, b.dataset.v);
      this._send('climate', 'set_fan_mode', { entity_id: id, fan_mode: b.dataset.v });
    } else if (act === 'pct') {
      this._hold(`${id}#pct`, Number(b.dataset.v));
      this._hold(id, 'on');
      this._send('fan', 'set_percentage', { entity_id: id, percentage: Number(b.dataset.v) });
    } else if (act === 'press') {
      this._send('button', 'press', { entity_id: id });
    }
  }

  _onInput(e) {
    const el = e.target;
    if (el?.dataset?.act === 'pos') {
      const out = el.closest('.zone')?.querySelector('output');
      if (out) out.textContent = `${el.value}%`;
    }
  }

  _onChange(e) {
    const el = e.target;
    const { act, id } = el?.dataset || {};
    if (act === 'pos') {
      this._hold(`${id}#pos`, Number(el.value));
      this._send('cover', 'set_cover_position', { entity_id: id, position: Number(el.value) });
    } else if (act === 'time' && el.value) {
      this._hold(id, `${el.value}:00`);
      this._send('time', 'set_value', { entity_id: id, time: `${el.value}:00` });
    }
  }

  // "Right now": mode pill, headline, lead, live readings and factors.
  _now(snap, windows) {
    const s = snap.settings || {};
    const i = snap.inputs || {};
    const d = snap.decision || {};
    const h = snap.house || {};
    const reason = this._hass.states[this._ids().reason]?.state || d.reason || '';

    let pill;
    let modeText;
    if (snap.on_hold && snap.hold_until) {
      pill = '<span class="pill override">Paused</span>';
      modeText = `The AC was changed by hand; back in charge at ${this._fmtTime(new Date(snap.hold_until), true)}`;
    } else if (snap.enabled) {
      pill = '<span class="pill on">Smart Climate on</span>';
      modeText = snap.owns_ac ? 'Smart Climate is running the AC' : 'Smart Climate is controlling the AC';
    } else {
      pill = '<span class="pill mon">Show only</span>';
      modeText = 'Smart Climate plans but doesn’t send AC commands';
    }

    const wx = i.outdoor_c != null || i.forecast_high_c != null
      ? `<span class="wx-chip">${this._thermo()}${i.outdoor_c != null ? `<span class="num">${esc(fix(i.outdoor_c))}°</span>` : ''}${i.forecast_high_c != null ? `<span class="hl">High <b class="num">${esc(fix(i.forecast_high_c))}°</b></span>` : ''}</span>`
      : '';

    // Lead: what the plan does now and next, and the fan.
    const nowW = windows[0];
    const nextW = windows[1];
    const lead = [];
    if (nowW) lead.push(`${esc(KINDS[nowW.kind]?.label || nowW.kind)} until <span class="num">${esc(this._fmtTime(nowW.endD, true))}</span>.`);
    if (nextW) lead.push(`Next: ${esc((KINDS[nextW.kind]?.label || nextW.kind).toLowerCase())} at <span class="num">${esc(this._fmtTime(nextW.startD, true))}</span>${nextW.setpoint != null ? ` (<span class="num">${esc(nextW.setpoint)} °C</span>)` : ''}.`);
    if (d.fan_reason) lead.push(`Fan ${esc(d.fan)}: ${esc(d.fan_reason.charAt(0).toLowerCase() + d.fan_reason.slice(1))}.`);

    const target = d.target ?? s.day_target_c;
    const range = d.range || [s.day_min_c, s.day_max_c];
    const trend = i.trend_c_per_h != null ? `${i.trend_c_per_h > 0 ? '+' : ''}${i.trend_c_per_h} °C/h` : '';
    const drift = h.drift_now != null && h.model?.reliable ? `off: ${h.drift_now > 0 ? '+' : ''}${fix(h.drift_now)} °C/h` : '';
    const acOn = i.hvac_mode && i.hvac_mode !== 'off';
    const acSub = [acOn ? i.hvac_mode : 'Off', i.fan_mode ? `fan ${i.fan_mode}${d.fan && d.fan !== i.fan_mode && d.action === 'run' ? ` → ${d.fan}` : ''}` : '', snap.owns_ac ? 'ours' : '']
      .filter(Boolean)
      .join(' · ');
    const t = snap.today;
    const batt = i.battery_kw == null ? '' : i.battery_kw > 0.05 ? `Discharging ${kwText(i.battery_kw)}` : i.battery_kw < -0.05 ? `Charging ${kwText(i.battery_kw)}` : 'Idle';

    const read = (label, c, value, unit, sub, active = true) =>
      `<div class="read${active ? '' : ' zero'}" style="--c:var(${c})"><span class="k">${esc(label)}</span><span class="v num">${esc(value)}${unit ? `<small>${esc(unit)}</small>` : ''}</span><span class="s">${esc(sub || ' ')}</span></div>`;
    const reads = [
      read('Inside', SERIES.inside.c, fix(i.indoor_c), '°C', [trend, drift].filter(Boolean).join(' · ')),
      read('Target', '--green', target != null ? String(target) : '–', '°C', range[0] != null ? `Range ${range[0]}–${range[1]} °C` : ''),
      read('AC', '--blue', i.ac_kw != null ? fix(i.ac_kw) : acOn ? 'On' : 'Off', i.ac_kw != null ? 'kW' : '', acSub, acOn || (i.ac_kw ?? 0) > 0.1),
      read('AC today', '--blue', t?.kwh ? fix(t.kwh) : '0.0', 'kWh', t?.kwh ? `${cents(t.cost, 0).replace(/^0c$/, '$0')}${t.free_kwh ? ` · ${fix(t.free_kwh)} kWh free` : ''}` : ''),
      read('Import', SERIES.import.c, i.import_price_now != null ? fix(i.import_price_now * 100) : fix(i.import_price != null ? i.import_price * 100 : null), 'c/kWh', i.import_price != null ? `30 min avg ${cents(i.import_price)}` : ''),
      read('Feed-in', SERIES.export.c, fix(i.export_price != null ? i.export_price * 100 : null), 'c/kWh', i.curtailed ? 'Solar curtailed' : ''),
      read('Solar', '--yellow', i.solar_kw != null ? fix(i.solar_kw) : '–', 'kW', i.grid_kw != null ? (i.grid_kw < -0.05 ? `Exporting ${kwText(i.grid_kw)}` : i.grid_kw > 0.05 ? `Importing ${kwText(i.grid_kw)}` : 'Grid idle') : '', (i.solar_kw ?? 0) > 0.05),
      read('Battery', '--green', i.battery_pct != null ? String(Math.round(i.battery_pct)) : '–', '%', batt),
    ].join('');

    const factors = [
      [`Hot day${i.forecast_high_c != null ? ` (${i.forecast_high_c}°)` : ''}`, d.hot_day, `Forecast high ${s.hot_day_c}° or more`],
      [`Cool day${i.forecast_high_c != null ? ` (${i.forecast_high_c}°)` : ''}`, d.cool_day, `Forecast high below ${s.cool_day_c}°: only cool above the range`],
      ['Curtailed', i.curtailed, 'Solar is being curtailed: the AC runs on power that would be thrown away'],
      ['Spare solar', d.spare_solar, 'Exporting a surplus with a full battery, or exporting costs money'],
      ['Cheap power', d.cheap, `Spare solar, or grid at ${cents(s.cheap_price, 0)} or less without draining the battery`],
      [`Expensive ahead${d.expensive_ahead && i.price_ahead_at ? ` (${cents(i.price_ahead_max, 0)} at ${i.price_ahead_at})` : ''}`, d.expensive_ahead, `${cents(s.peak_price, 0)} or more within ${s.lookahead_h} h`],
      ['Coasting', d.coasting, 'Battery powering the house, or peak price: only cool above the range'],
      ['Compressor', ['min_run', 'min_off'].includes(d.rule), `Short-cycle guard: at least ${s.min_off_minutes ?? 10} min off, and ${s.min_run_minutes ?? 15} min per run`],
      ['Cooler outside', i.outdoor_c != null && i.indoor_c != null && i.outdoor_c <= i.indoor_c - (s.cooler_outside_c ?? 3), `${s.cooler_outside_c}° cooler outside than in`],
      ['Window open', i.window_open, 'A window is open'],
      ['Evening', i.after_off_time, 'Between the evening off time and sunrise'],
      ['Night', i.night, 'Night mode on'],
      ['Running away', d.fan === 'focus', `${s.runaway_over_c}° off the setpoint and not improving after ${s.runaway_minutes} min: boost fan`],
    ];
    const on = factors.filter((f) => f[1]);
    const off = factors.filter((f) => !f[1]);
    const chip = ([label, active, help]) =>
      `<span class="factor${active ? ' on' : ''}" title="${esc(help)}">${active ? '<i></i>' : ''}${esc(label)}</span>`;

    const callouts = [];
    if (snap.ac_meter_stale) callouts.push('<div class="callout amber"><b>AC meter frozen</b><span>The AC power reading hasn’t changed; it is ignored until it updates.</span></div>');

    return `
      <div class="now-top">
        <div class="mode">${pill}<span>${esc(modeText)}</span></div>
        ${wx}
      </div>
      <h1>${esc(reason)}</h1>
      ${lead.length ? `<p class="lead">${lead.join(' ')}</p>` : ''}
      ${callouts.join('')}
      <div class="power">${reads}</div>
      <div class="factors">${on.map(chip).join('')}${off.map(chip).join('')}</div>`;
  }

  _thermo() {
    return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M14 14.76V4a2 2 0 0 0-4 0v10.76a4 4 0 1 0 4 0z"/></svg>';
  }

  _houseModel(snap) {
    const h = snap.house;
    if (!h) return '';
    const m = h.model;
    const fitted = h.fitted_at ? `Fitted <span class="num">${esc(this._fmtTime(new Date(h.fitted_at), true))}</span>` : '';
    const rows = [];
    if (m) {
      rows.push(['Warming per °C hotter outside', `${fix(m.loss_per_h, 2)} °C/h`]);
      if (m.sun_per_h) rows.push(['Warming per kW of sun', `${fix(m.sun_per_h, 2)} °C/h`]);
      if (m.cool_kw) rows.push(['AC draw when cooling', `${m.cool_kw} kW`]);
      if (h.drift_now != null && m.reliable) rows.push(['With the AC off now', `${h.drift_now > 0 ? '+' : ''}${fix(h.drift_now)} °C/h`]);
      if (m.r2 != null) rows.push(['Fit', `R² ${fix(m.r2, 2)}`]);
    }
    return `
      <section class="card">
        <div class="card-h"><h2>House model</h2>${fitted ? `<span class="meta">${fitted}</span>` : ''}</div>
        ${rows.length ? `<dl class="kv">${rows.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join('')}</dl>` : ''}
        <p class="hint">${esc(h.status || '')}</p>
      </section>`;
  }

  _legend(windows) {
    const used = new Set(windows.map((w) => w.kind));
    for (const r of this._history?.rules || []) if (r.v) used.add(r.v);
    const kinds = Object.keys(KINDS).filter((k) => used.has(k));
    const key = (c, label, cls = '') => `<span><i class="${cls}" style="--c:var(${c})"></i>${esc(label)}</span>`;
    return [
      ...kinds.map((k) => key(KINDS[k].c, KINDS[k].label)),
      key(SERIES.inside.c, 'Inside', 'line'),
      key(SERIES.outside.c, 'Outside', 'line'),
      key(SERIES.setpoint.c, 'AC setpoint', 'line'),
      key(SERIES.import.c, 'Import', 'line'),
      key(SERIES.export.c, 'Feed-in', 'line'),
      '<span class="note">Solid before now, dashed planned</span>',
    ].join('');
  }

  _window(w) {
    const k = KINDS[w.kind] || KINDS.hold;
    const mins = Math.round((w.endD - w.startD) / 60000);
    const temps = [
      w.setpoint != null ? `Setpoint ${w.setpoint} °C` : 'AC off',
      w.outdoor ? `${Math.round(w.outdoor.min)}–${Math.round(w.outdoor.max)}° outside` : '',
      w.predicted?.start != null && w.predicted?.end != null ? `inside ${w.predicted.start.toFixed(1)} → ${w.predicted.end.toFixed(1)}°` : '',
      w.estimate ? `≈ ${w.estimate.kwh} kWh, ${w.estimate.cost ? `≈ $${w.estimate.cost.toFixed(2)}` : 'free'}` : '',
    ].filter(Boolean).join(' · ');
    const price = (st, label) =>
      st ? `<span><b>${esc(fix(st.avg * 100))}</b><small>c</small> <em>${esc(label)}</em></span>` : '';
    return `
      <div class="win" style="--k:var(${k.c});--kt:var(${k.text || k.c})">
        <span class="tag">${esc(k.tag)}</span>
        <div>
          <div><b>${esc(this._fmtTime(w.startD, true))} – ${esc(this._fmtTime(w.endD, true))}</b> <span class="d">${esc(duration(mins))}</span></div>
          <div class="r">${esc(w.reason)}</div>
          <div class="d">${esc(temps)}</div>
        </div>
        <div class="c">${price(w.import, 'import')}${price(w.export, 'feed-in')}</div>
      </div>`;
  }

  // --------------------------------------------------------------- chart

  _drawChart(host, snap, slots) {
    const measured = Math.floor(host.getBoundingClientRect().width || host.clientWidth || this.getBoundingClientRect().width - 38);
    if (!(measured > 0)) {
      // Not laid out yet: draw once the card has a size.
      if ((this._waits = (this._waits || 0) + 1) <= 50) setTimeout(() => this._scheduleRender(), 200);
      return;
    }
    this._waits = 0;
    const tokens = TOKENS[this.getAttribute('data-theme') === 'light' ? 'light' : 'dark'];
    const col = (name) => tokens[name] || 'currentColor';
    const width = Math.max(260, measured);
    const now = new Date();
    const t0 = new Date(now - this._config.hours_back * 3600 * 1000);
    const t1 = slots.length ? slots[slots.length - 1].endD : new Date(+now + 24 * 3600 * 1000);
    const L = 44;
    const R = 8;
    const plotW = width - L - R;
    const x = (t) => L + ((t - t0) / (t1 - t0)) * plotW;
    const H = { strip: 20, ac: 6, gap: 10, temp: 170, price: 140, axis: 22 };
    const y0Strip = 4;
    const y0Ac = y0Strip + H.strip + 4;
    const y0Temp = y0Ac + H.ac + H.gap + 16;
    const y0Price = y0Temp + H.temp + H.gap + 14;
    const height = y0Price + H.price + H.axis;
    const svg = document.createElementNS(SVG_NS, 'svg');
    // Drawn at the measured size but scaled to the box, so it can never
    // spill past the card if the layout settles narrower after drawing.
    svg.setAttribute('viewBox', `0 0 ${width} ${height}`);
    svg.setAttribute('preserveAspectRatio', 'xMinYMin meet');
    svg.setAttribute('role', 'img');
    svg.setAttribute('aria-label', 'Smart Climate timeline: plan, temperatures and prices');
    const add = (tag, attrs, parent = svg) => {
      const el = document.createElementNS(SVG_NS, tag);
      for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
      parent.appendChild(el);
      return el;
    };
    const text = (str, attrs) => {
      // A halo in the card colour keeps labels readable over lines.
      const el = add('text', {
        fill: col('--muted'),
        stroke: col('--card'),
        'stroke-width': 3,
        'paint-order': 'stroke',
        ...attrs,
      });
      el.textContent = str;
      return el;
    };
    const h = this._history || {};
    const s = snap.settings || {};
    const d = snap.decision || {};

    // Past shading, as on PowerSync's charts.
    add('rect', { x: L, y: y0Temp, width: Math.max(0, x(now) - L), height: y0Price + H.price - y0Temp, fill: col('--past') });

    // --- plan strip: past from the rule history, future from the plan
    const segs = [];
    const rules = (h.rules || []).filter((r) => r.t <= now);
    rules.forEach((r, idx) => {
      const end = idx + 1 < rules.length ? rules[idx + 1].t : now;
      if (r.v) segs.push({ a: new Date(Math.max(r.t, t0)), b: end, kind: r.v, past: true });
    });
    for (const sl of slots) segs.push({ a: sl.startD, b: sl.endD, kind: sl.kind });
    const merged = [];
    for (const sg of segs) {
      const last = merged[merged.length - 1];
      if (last && last.kind === sg.kind && last.past === sg.past && Math.abs(last.b - sg.a) < 60000) last.b = sg.b;
      else merged.push({ ...sg });
    }
    text('Plan', { x: L - 8, y: y0Strip + 14, 'text-anchor': 'end', class: 'lbl' });
    for (const sg of merged) {
      const xa = Math.max(L, x(sg.a));
      const xb = Math.min(L + plotW, x(sg.b));
      if (xb - xa < 0.5) continue;
      const k = KINDS[sg.kind] || KINDS.hold;
      add('rect', {
        x: xa + 1,
        y: y0Strip,
        width: Math.max(0.5, xb - xa - 2),
        height: H.strip,
        rx: 5,
        fill: col(k.c),
        opacity: sg.past ? 0.45 : 0.9,
      });
      if (xb - xa > 64) {
        const t = add('text', { x: xa + 7, y: y0Strip + 14, fill: col(k.text ? '--fg' : '--on-accent'), 'font-weight': 600, class: 'lbl', 'pointer-events': 'none' });
        t.textContent = k.label;
      }
    }
    // --- AC running strip
    text('AC', { x: L - 8, y: y0Ac + 6, 'text-anchor': 'end', class: 'lbl' });
    add('rect', { x: L, y: y0Ac, width: plotW, height: H.ac, rx: 3, fill: col('--border-subtle') });
    const running = h.running || [];
    running.forEach((r, idx) => {
      const end = idx + 1 < running.length ? running[idx + 1].t : now;
      if (!['cool', 'heat', 'heat_cool', 'dry', 'fan_only'].includes(r.v)) return;
      const xa = Math.max(L, x(r.t));
      const xb = Math.min(L + plotW, x(end));
      if (xb > xa)
        add('rect', {
          x: xa,
          y: y0Ac,
          width: xb - xa,
          height: H.ac,
          rx: 3,
          fill: r.v === 'fan_only' ? col('--muted') : r.v === 'heat' ? col('--amber') : col('--blue'),
        });
    });

    // --- temperature panel
    const temps = [
      ...(h.inside || []).map((p) => p.v),
      ...(h.outside || []).map((p) => p.v),
      ...slots.map((sl) => sl.outdoor),
      ...slots.map((sl) => sl.predicted),
      s.day_min_c,
      s.day_max_c,
    ].filter((v) => v != null);
    let tMin = Math.floor(Math.min(...temps) - 1);
    let tMax = Math.ceil(Math.max(...temps) + 1);
    if (!Number.isFinite(tMin)) [tMin, tMax] = [15, 35];
    const yT = (v) => y0Temp + H.temp - ((v - tMin) / (tMax - tMin)) * H.temp;
    text('°C', { x: L - 8, y: y0Temp - 4, 'text-anchor': 'end' });
    const tStep = tMax - tMin > 16 ? 5 : 2;
    for (let v = Math.ceil(tMin / tStep) * tStep; v <= tMax; v += tStep) {
      add('line', { x1: L, x2: L + plotW, y1: yT(v), y2: yT(v), stroke: col('--grid-line'), 'stroke-width': 1 });
      text(String(v), { x: L - 8, y: yT(v) + 3.5, 'text-anchor': 'end' });
    }
    // comfort range band and target
    const range = d.range || [s.day_min_c, s.day_max_c];
    if (range[0] != null) {
      add('rect', {
        x: L,
        y: yT(range[1]),
        width: plotW,
        height: Math.max(0, yT(range[0]) - yT(range[1])),
        fill: col('--green'),
        opacity: 0.07,
      });
      text(`range ${range[0]}–${range[1]}°`, { x: L + 4, y: yT(range[1]) + 12 });
    }
    const target = d.target ?? s.day_target_c;
    if (target != null) {
      add('line', { x1: L, x2: L + plotW, y1: yT(target), y2: yT(target), stroke: col('--green'), 'stroke-dasharray': '2 3', 'stroke-width': 1, opacity: 0.7 });
      text(`target ${target}°`, { x: L + plotW - 4, y: yT(target) - 4, 'text-anchor': 'end' });
    }
    const path = (pts, yf, attrs, step = false) => {
      let dStr = '';
      let prev = null;
      for (const p of pts) {
        if (p.v == null || p.t < t0 || p.t > t1) {
          prev = null;
          continue;
        }
        const px = x(p.t);
        const py = yf(p.v);
        if (!prev) dStr += `M${px.toFixed(1)},${py.toFixed(1)}`;
        else if (step) dStr += `H${px.toFixed(1)}V${py.toFixed(1)}`;
        else dStr += `L${px.toFixed(1)},${py.toFixed(1)}`;
        prev = p;
      }
      if (dStr) add('path', { d: dStr, fill: 'none', 'stroke-width': 1.75, 'stroke-linejoin': 'round', 'stroke-linecap': 'round', ...attrs });
      return dStr;
    };
    const extendToNow = (pts) => (pts.length ? [...pts, { t: now, v: pts[pts.length - 1].v }] : pts);
    const stepPts = (rows, key) => rows.flatMap((sl) => [{ t: sl.startD, v: sl[key] }, { t: sl.endD, v: sl[key] }]);
    const dash = { 'stroke-dasharray': '4 3' };
    path(extendToNow(h.setpoint || []), yT, { stroke: col(SERIES.setpoint.c), 'stroke-width': 1.25 }, true);
    path(stepPts(slots, 'setpoint'), yT, { stroke: col(SERIES.setpoint.c), 'stroke-width': 1.25, ...dash });
    path(extendToNow(h.outside || []), yT, { stroke: col(SERIES.outside.c) });
    path(stepPts(slots, 'outdoor'), yT, { stroke: col(SERIES.outside.c), ...dash });
    path(extendToNow(h.inside || []), yT, { stroke: col(SERIES.inside.c), 'stroke-width': 2.5 });
    const predicted = [{ t: now, v: snap.inputs?.indoor_c }, ...slots.filter((sl) => sl.predicted != null).map((sl) => ({ t: sl.endD, v: sl.predicted }))];
    if (predicted.length > 1) path(predicted, yT, { stroke: col(SERIES.inside.c), 'stroke-width': 2, 'stroke-dasharray': '5 4' });

    // --- price panel: linear around the thresholds that drive decisions; a
    // spike above the cap is clipped and labelled with its peak.
    const pVals = [
      ...(h.imp || []).map((p) => p.v),
      ...(h.exp || []).map((p) => p.v),
      ...slots.flatMap((sl) => [sl.import, sl.export]),
    ].filter((v) => v != null);
    const cap = Math.max((s.spike_price ?? 0.6) * 1.5, (s.peak_price ?? 0.35) * 2, 0.5);
    const rawMax = pVals.length ? Math.max(...pVals) : 0.5;
    const rawMin = pVals.length ? Math.min(...pVals) : 0;
    const pTop = Math.min(Math.max(rawMax, (s.peak_price ?? 0.35) + 0.05), cap);
    const pBot = Math.min(0, Math.floor(rawMin * 20) / 20);
    const yP = (v) => y0Price + H.price - ((Math.min(Math.max(v, pBot), pTop) - pBot) / (pTop - pBot)) * H.price;
    text('c/kWh', { x: L - 8, y: y0Price - 5, 'text-anchor': 'end' });
    const span = pTop - pBot;
    const pStep = span > 1.2 ? 0.25 : span > 0.6 ? 0.2 : 0.1;
    for (let v = Math.ceil(pBot / pStep) * pStep; v <= pTop + 1e-9; v += pStep) {
      const vv = Math.round(v * 100) / 100;
      add('line', { x1: L, x2: L + plotW, y1: yP(vv), y2: yP(vv), stroke: col('--grid-line'), 'stroke-width': 1 });
      text(`${Math.round(vv * 100)}c`, { x: L - 8, y: yP(vv) + 3.5, 'text-anchor': 'end' });
    }
    if (pBot < 0) {
      add('line', { x1: L, x2: L + plotW, y1: yP(0), y2: yP(0), stroke: col('--muted'), 'stroke-width': 1 });
    }
    for (const [label, v] of [
      ['cheap', s.cheap_price],
      ['peak', s.peak_price],
      ['spike', s.spike_price],
    ]) {
      if (v == null || v < pBot || v > pTop) continue;
      add('line', { x1: L, x2: L + plotW, y1: yP(v), y2: yP(v), stroke: col('--muted'), 'stroke-dasharray': '2 3', 'stroke-width': 1, opacity: 0.8 });
      text(`${label} ${cents(v, 0)}`, { x: L + 4, y: yP(v) - 4 });
    }
    if (rawMax > pTop) {
      // Label the highest clipped price where it happens.
      const all = [
        ...(h.imp || []).map((p) => ({ t: p.t, v: p.v })),
        ...slots.map((sl) => ({ t: sl.startD, v: sl.import })),
        ...slots.map((sl) => ({ t: sl.startD, v: sl.export })),
      ].filter((p) => p.v != null && p.t >= t0 && p.t <= t1);
      const peak = all.reduce((a, b) => (b.v > a.v ? b : a), all[0]);
      if (peak) {
        text(`↑ ${cents(peak.v)}/kWh`, { x: Math.min(x(peak.t) + 4, L + plotW - 74), y: y0Price + 11, fill: col('--red'), 'font-weight': 600 });
      }
    }
    // Import gets PowerSync's soft fill under the line.
    const impPast = extendToNow(h.imp || []);
    const impD = path(impPast, yP, { stroke: col(SERIES.import.c) }, true);
    if (impD && impPast.length) {
      const first = impPast.find((p) => p.v != null && p.t >= t0);
      if (first) {
        add('path', {
          d: `${impD}V${yP(Math.max(0, pBot)).toFixed(1)}H${Math.max(L, x(first.t)).toFixed(1)}Z`,
          fill: col(SERIES.import.c),
          opacity: 0.12,
          stroke: 'none',
        });
      }
    }
    path(stepPts(slots, 'import'), yP, { stroke: col(SERIES.import.c), ...dash });
    path(extendToNow(h.exp || []), yP, { stroke: col(SERIES.export.c), 'stroke-width': 1.25 }, true);
    path(stepPts(slots, 'export'), yP, { stroke: col(SERIES.export.c), 'stroke-width': 1.25, ...dash });

    // --- time axis and now line
    const axisY = y0Price + H.price;
    // Hour labels at least ~48 px apart.
    const hoursSpan = (t1 - t0) / 3600000;
    const stepH = [1, 2, 3, 6, 12].find((n) => (plotW / hoursSpan) * n >= 52) || 24;
    const first = new Date(t0);
    first.setMinutes(0, 0, 0);
    for (let t = new Date(first); t <= t1; t = new Date(+t + 3600000)) {
      const hour = Number(new Intl.DateTimeFormat('en-AU', { hour: 'numeric', hour12: false, timeZone: this._hass.config.time_zone }).format(t));
      if (t < t0 || hour % stepH !== 0) continue;
      add('line', { x1: x(t), x2: x(t), y1: y0Temp, y2: axisY, stroke: col('--grid-line'), 'stroke-width': 1 });
      text(this._fmtTime(t), { x: x(t), y: axisY + 15, 'text-anchor': 'middle' });
    }
    add('line', { x1: x(now), x2: x(now), y1: y0Strip, y2: axisY, stroke: col('--fg'), 'stroke-width': 1.25, opacity: 0.8 });
    text('now', { x: x(now) + 4, y: y0Temp - 4, fill: col('--fg'), 'font-weight': 600, class: 'lbl' });

    // --- hover: one crosshair, one readout for every series
    const hair = add('line', { y1: y0Strip, y2: axisY, stroke: col('--cyan'), 'stroke-width': 1, 'stroke-dasharray': '2 3', opacity: 0, 'pointer-events': 'none' });
    const hit = add('rect', { x: L, y: 0, width: plotW, height: axisY, fill: 'transparent' });
    host.innerHTML = '';
    host.appendChild(svg);
    // Keep the chart's height reserved across re-renders: an empty chart
    // shrinks the page for a moment and the browser scrolls back to the top.
    this._chartH = Math.ceil(svg.getBoundingClientRect().height) || this._chartH;
    const tip = document.createElement('div');
    tip.className = 'tip';
    host.appendChild(tip);
    const at = (pts, t) => {
      let v = null;
      for (const p of pts || []) {
        if (p.t <= t) v = p.v;
        else break;
      }
      return v;
    };
    const slotAt = (t) => slots.find((sl) => sl.startD <= t && t < sl.endD);
    const kindAt = (t) => (t > now ? slotAt(t)?.kind : at(h.rules, t));
    const fmtT = (v) => (v == null ? '–' : `${Math.round(v * 10) / 10} °C`);
    const show = (evt) => {
      const rect = svg.getBoundingClientRect();
      const scale = rect.width ? rect.width / width : 1;
      const px = Math.min(Math.max((evt.clientX - rect.left) / scale, L), L + plotW);
      const t = new Date(+t0 + ((px - L) / plotW) * (t1 - t0));
      const future = t > now;
      const sl = future ? slotAt(t) : null;
      const kind = kindAt(t);
      const rows = [
        ['Plan', kind ? KINDS[kind]?.label : '–', kind ? KINDS[kind].c : null],
        [future ? 'Inside (predicted)' : 'Inside', fmtT(future ? sl?.predicted : at(h.inside, t)), SERIES.inside.c],
        ['Outside', fmtT(future ? sl?.outdoor : at(h.outside, t)), SERIES.outside.c],
        [future ? 'Planned setpoint' : 'AC setpoint', fmtT(future ? sl?.setpoint : at(h.setpoint, t)), SERIES.setpoint.c],
        ['Import', cents(future ? sl?.import : at(h.imp, t)), SERIES.import.c],
        ['Feed-in', cents(future ? sl?.export : at(h.exp, t)), SERIES.export.c],
      ];
      tip.replaceChildren();
      const head = document.createElement('div');
      head.className = 'tip-head';
      head.textContent = `${this._fmtTime(t, true)}${future ? ' · plan' : ''}`;
      tip.appendChild(head);
      for (const [label, value, color] of rows) {
        const row = document.createElement('div');
        row.className = 'tip-row';
        const key = document.createElement('i');
        if (color) key.style.setProperty('--c', `var(${color})`);
        const lab = document.createElement('span');
        lab.textContent = label;
        const val = document.createElement('b');
        val.textContent = value;
        row.append(key, lab, val);
        tip.appendChild(row);
      }
      hair.setAttribute('x1', px);
      hair.setAttribute('x2', px);
      hair.setAttribute('opacity', 1);
      tip.style.display = 'flex';
      const tw = tip.offsetWidth;
      const sx = px * scale;
      const box = rect.width || width;
      tip.style.left = `${Math.min(Math.max(sx + 14, 4), box - tw - 4)}px`;
      if (sx + 14 + tw > box) tip.style.left = `${Math.max(4, sx - tw - 14)}px`;
      tip.style.top = `${y0Temp * scale}px`;
    };
    const hide = () => {
      hair.setAttribute('opacity', 0);
      tip.style.display = 'none';
    };
    hit.addEventListener('pointermove', show);
    hit.addEventListener('pointerdown', show);
    hit.addEventListener('pointerleave', hide);
  }

  _css() {
    return `
      :host { display: block; ${DARK_TOKENS}
        --r: 10px; --r-lg: 16px;
        --sans: "DM Sans", -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
        --mono: "JetBrains Mono", ui-monospace, "SF Mono", Menlo, monospace;
      }
      :host([data-theme="light"]) { ${LIGHT_TOKENS} }
      * { box-sizing: border-box; }
      h1, h2, p, dl { margin: 0; }
      ha-card { display: block; background: none; border: 0; box-shadow: none; border-radius: 0; overflow: visible;
        container-type: inline-size; color: var(--fg); font-family: var(--sans); font-size: 15px; line-height: 1.5;
        -webkit-font-smoothing: antialiased; }
      .wrap { display: flex; flex-direction: column; gap: 16px; }
      .num { font-family: var(--mono); font-variant-numeric: tabular-nums; letter-spacing: -0.01em; }
      .card { background: var(--card); border: 1px solid var(--border); border-radius: var(--r-lg); box-shadow: var(--shadow);
        padding: 18px; display: flex; flex-direction: column; gap: 14px; min-width: 0; position: relative; }
      .card-h { display: flex; align-items: baseline; gap: 6px 12px; flex-wrap: wrap; }
      .card-h h2 { font-size: 16px; font-weight: 600; letter-spacing: -0.01em; }
      .card-h .meta { font-size: 12.5px; color: var(--muted); }
      .hint, .empty { color: var(--muted); font-size: 13px; }
      .foot-grid { display: grid; grid-template-columns: minmax(0, 1.5fr) minmax(0, 1fr); gap: 16px; align-items: start; }

      /* Right now */
      .now-top { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-bottom: -4px; }
      .mode { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; font-size: 13px; color: var(--fg-2); flex: 1 1 auto; min-width: 0; }
      .pill { border: 1px solid; padding: 2px 10px; border-radius: 999px; font-weight: 500; font-size: 13px; }
      .pill.mon { color: var(--cyan); border-color: #00d4ff44; background: var(--tint-cyan); }
      .pill.on { color: var(--green); border-color: #00e68a44; background: var(--tint-green); }
      .pill.override { color: var(--amber); border-color: #f59e0b55; background: var(--tint-amber); }
      .wx-chip { display: inline-flex; align-items: center; gap: 7px; border: 1px solid var(--border); background: var(--bg-2);
        border-radius: 999px; padding: 3px 11px 3px 8px; font-size: 13px; white-space: nowrap; margin-left: auto; }
      .wx-chip svg { width: 16px; height: 16px; color: var(--amber); }
      .wx-chip .hl { color: var(--fg-2); }
      .wx-chip .hl b { color: var(--fg); font-weight: 500; }
      h1 { font-size: clamp(24px, 3vw, 36px); line-height: 1.12; font-weight: 600; letter-spacing: -0.025em; text-wrap: balance; }
      .lead { color: var(--fg-2); font-size: 16px; max-width: 70ch; text-wrap: pretty; margin-top: -4px; }
      .lead .num { color: var(--fg); }
      .power { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; }
      .read { display: flex; flex-direction: column; gap: 1px; min-width: 0; padding: 10px 12px; background: var(--bg-2);
        border: 1px solid var(--border-subtle); border-radius: 14px; }
      .read .k { font-size: 13px; color: var(--fg-2); display: flex; align-items: center; gap: 7px; }
      .read .k::before { content: ""; flex: none; width: 8px; height: 8px; border-radius: 2px; background: var(--c); }
      .read .v { font-size: 26px; font-weight: 500; color: var(--c); line-height: 1.15; white-space: nowrap; }
      .read .v small { font-size: 13px; color: var(--muted); margin-left: 3px; font-weight: 400; }
      .read.zero .v { color: var(--muted); }
      .read .s { font-size: 12.5px; color: var(--muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
      .factors { display: flex; flex-wrap: wrap; gap: 6px; }
      .factor { display: inline-flex; align-items: center; gap: 6px; font-size: 13px; padding: 3px 10px; border-radius: 8px;
        color: var(--muted); border: 1px dashed var(--border); cursor: help; }
      .factor.on { color: var(--fg); background: var(--tint-green); border: 1px solid #00e68a44; font-weight: 500; }
      .factor i { width: 7px; height: 7px; border-radius: 50%; background: var(--green); }
      .callout { padding: 10px 12px; border-radius: var(--r); font-size: 13px; display: flex; flex-direction: column; gap: 2px; border: 1px solid; }
      .callout b { font-weight: 600; }
      .callout span { color: var(--fg-2); }
      .callout.amber { background: var(--tint-amber); border-color: #f59e0b44; }
      .callout.amber b { color: var(--amber); }

      /* Plan chart */
      .legend { display: flex; flex-wrap: wrap; gap: 6px 14px; font-size: 12.5px; color: var(--fg-2); }
      .legend span { display: inline-flex; align-items: center; gap: 6px; }
      .legend i { width: 14px; height: 8px; border-radius: 2px; background: var(--c); display: inline-block; }
      .legend i.line { height: 2px; border-radius: 1px; }
      .legend .note { color: var(--muted); }
      .chart { position: relative; }
      .chart { overflow: hidden; }
      .chart svg { display: block; width: 100%; height: auto; touch-action: pan-y; cursor: crosshair; }
      .chart svg text { font-family: var(--mono); font-size: 10.5px; }
      .chart svg text.lbl { font-family: var(--sans); font-size: 11.5px; }
      .tip { position: absolute; display: none; flex-direction: column; gap: 3px; pointer-events: none; background: var(--pop);
        border: 1px solid var(--border-hi); border-radius: 12px; padding: 10px 12px; font-size: 12.5px;
        box-shadow: var(--pop-shadow); color: var(--fg); min-width: 190px; z-index: 2; }
      .tip-head { font-weight: 600; font-family: var(--mono); margin-bottom: 3px; }
      .tip-row { display: grid; grid-template-columns: 10px minmax(0, 1fr) auto; align-items: center; gap: 8px; }
      .tip-row i { width: 10px; height: 3px; border-radius: 2px; background: var(--c, transparent); }
      .tip-row span { color: var(--fg-2); }
      .tip-row b { font-family: var(--mono); font-weight: 500; text-align: right; }

      /* Planned windows */
      .windows { display: flex; flex-direction: column; gap: 8px; max-height: 560px; overflow-y: auto; }
      .win { display: grid; grid-template-columns: 76px minmax(0, 1fr) auto; gap: 4px 14px; align-items: center; padding: 10px 12px;
        border-radius: var(--r); background: var(--bg-2); border: 1px solid var(--border-subtle); }
      .win .tag { font-size: 12px; font-weight: 600; text-align: center; white-space: nowrap; padding: 3px 8px; border-radius: 7px;
        color: var(--kt, var(--k)); background: color-mix(in srgb, var(--k) 12%, transparent); border: 1px solid color-mix(in srgb, var(--k) 30%, transparent); }
      .win b { font-weight: 600; font-family: var(--mono); font-variant-numeric: tabular-nums; }
      .win .r { font-size: 14px; }
      .win .d { font-size: 12.5px; color: var(--fg-2); }
      .win .c { display: flex; flex-direction: column; gap: 2px; text-align: right; font-size: 13px; }
      .win .c b { font-weight: 500; }
      .win .c small { color: var(--muted); margin-left: 1px; }
      .win .c em { font-style: normal; color: var(--muted); font-size: 11.5px; }

      /* House model */
      .kv { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 8px 16px; font-size: 14px; align-items: baseline; }
      .kv dt { color: var(--fg-2); margin: 0; }
      .kv dd { margin: 0; text-align: right; font-family: var(--mono); font-variant-numeric: tabular-nums; }

      /* Full-page board, as PowerSync's */
      ha-card.board { background: var(--bg); background-image: var(--bg-image); min-height: 100vh; }
      ha-card.board .wrap { max-width: 1440px; margin: 0 auto; padding: 18px 16px 48px; }
      .lanes { display: grid; grid-template-columns: repeat(var(--lanes, 3), minmax(0, 1fr)); gap: 16px; align-items: start; }
      .lane { display: flex; flex-direction: column; gap: 16px; min-width: 0; }
      .stat { display: flex; flex-direction: column; gap: 1px; min-width: 0; }
      .stat .k { font-size: 13px; color: var(--fg-2); }
      .stat .v { font-size: 26px; font-weight: 500; line-height: 1.15; }
      .stat .v small { font-size: 13px; color: var(--muted); margin-left: 3px; font-weight: 400; }
      .ac-top { display: flex; align-items: flex-end; justify-content: space-between; gap: 16px; flex-wrap: wrap; }
      .field { display: flex; flex-direction: column; gap: 8px; }
      .field > .lab { font-size: 13px; color: var(--fg-2); }
      .seg { display: grid; grid-template-columns: repeat(var(--n, 3), 1fr); background: var(--bg-2); border: 1px solid var(--border); border-radius: var(--r); padding: 3px; gap: 2px; }
      .seg button { border: 0; background: none; padding: 7px 6px; border-radius: 7px; cursor: pointer; font: inherit; font-size: 13px; color: var(--fg-2); min-width: 0; }
      .seg button[aria-pressed="true"] { background: var(--cyan); color: var(--on-accent); font-weight: 600; }
      .seg button:hover:not([aria-pressed="true"]) { color: var(--fg); }
      .row2 { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
      .row2 .lab { font-size: 14px; min-width: 0; }
      .row2 .lab small { display: block; color: var(--muted); font-size: 12.5px; }
      .row2 output { font-family: var(--mono); font-size: 14px; }
      .stepper { display: inline-flex; align-items: center; border: 1px solid var(--border); border-radius: 8px; overflow: hidden; flex: none; }
      .stepper button { width: 32px; height: 32px; border: 0; background: var(--bg-2); color: var(--fg); cursor: pointer; font: inherit; font-size: 17px; }
      .stepper button:disabled { opacity: .35; cursor: default; }
      .stepper output { min-width: 64px; text-align: center; font-size: 14px; }
      .stepper.big button { width: 44px; height: 44px; font-size: 20px; }
      .stepper.big output { min-width: 80px; font-size: 24px; font-weight: 500; }
      .switch { position: relative; width: 44px; height: 26px; border-radius: 13px; border: 0; background: var(--hold); cursor: pointer; flex: none; transition: background .2s; padding: 0; }
      .switch::after { content: ""; position: absolute; top: 3px; left: 3px; width: 20px; height: 20px; border-radius: 50%; background: #fff; transition: transform .2s; }
      .switch[aria-checked="true"] { background: var(--green); }
      .switch[aria-checked="true"]::after { transform: translateX(18px); }
      .switch-list { display: flex; flex-direction: column; gap: 12px; }
      .opt-section { display: flex; flex-direction: column; gap: 10px; padding-top: 14px; border-top: 1px solid var(--border-subtle); }
      .opt-section.first { padding-top: 0; border-top: 0; }
      .opt-h { font-size: 12.5px; font-weight: 600; color: var(--muted); letter-spacing: .04em; text-transform: uppercase; }
      .zones { display: flex; flex-direction: column; gap: 14px; }
      .zone { display: flex; flex-direction: column; gap: 6px; }
      .zone input[type=range] { width: 100%; margin: 0; height: 28px; accent-color: var(--cyan); cursor: pointer; }
      .timing-input { width: 8.5em; padding: 7px; border: 1px solid var(--border); border-radius: 6px; background: var(--bg-2); color: var(--fg); font: inherit; text-align: center; }
      .btn { border-radius: var(--r); padding: 10px 12px; font: inherit; font-weight: 600; cursor: pointer; border: 1px solid transparent; font-size: 14px; }
      .btn.quiet { background: var(--bg-2); border-color: var(--border); color: var(--fg); }

      @container (max-width: 900px) {
        .foot-grid { grid-template-columns: minmax(0, 1fr); }
      }
      @container (max-width: 620px) {
        .power { grid-template-columns: repeat(2, minmax(0, 1fr)); }
        .card { padding: 14px; }
        .win { grid-template-columns: auto minmax(0, 1fr); }
        .win .c { grid-column: 1 / -1; flex-direction: row; gap: 16px; text-align: left; }
      }
    `;
  }
}

if (!customElements.get('smart-climate-card')) {
  customElements.define('smart-climate-card', SmartClimateCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: 'smart-climate-card',
    name: 'Smart Climate',
    description: 'What Smart Climate is doing, why, and its plan for the next day.',
    preview: false,
  });
}
