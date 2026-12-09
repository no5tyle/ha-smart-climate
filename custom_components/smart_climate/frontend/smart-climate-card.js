/**
 * Smart Climate card
 *
 * Explains what Smart Climate is doing now, what it plans for the next day,
 * and what it did over the last hours: status chips, the reasons behind the
 * current decision, planned windows, and a shared timeline with the plan
 * strip, temperatures and prices.
 *
 *   type: custom:smart-climate-card
 *   entity: sensor.smart_climate_<name>_plan
 *   hours_back: 12        # history shown before now (default 12)
 */

const KINDS = {
  pre_cool: { label: 'Pre-cool', tag: 'PRE-COOL', light: '#257de0', dark: '#338ced' },
  coast: { label: 'Coast', tag: 'COAST', light: '#f47230', dark: '#e76624' },
  hold: { label: 'Hold target', tag: 'HOLD', light: '#00b894', dark: '#00a888' },
  spike: { label: 'Price spike', tag: 'SPIKE', light: '#f2a600', dark: '#d28e05' },
  blast: { label: 'Paid to use power', tag: 'BLAST', light: '#ee7fac', dark: '#e24d8b' },
  open_up: { label: 'Cooler outside', tag: 'OPEN UP', light: '#008a17', dark: '#0aac23' },
  evening: { label: 'Evening off', tag: 'OFF', light: '#9e9e9e', dark: '#6f6f6f' },
  night: { label: 'Night', tag: 'NIGHT', light: '#bdbdbd', dark: '#555555' },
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

const SERIES = {
  inside: { label: 'Inside', light: '#257de0', dark: '#338ced' },
  outside: { label: 'Outside', light: '#f47230', dark: '#e76624' },
  import: { label: 'Import', light: '#257de0', dark: '#338ced' },
  export: { label: 'Feed-in', light: '#f47230', dark: '#e76624' },
};

const HISTORY_REFRESH_MS = 5 * 60 * 1000;
const SVG_NS = 'http://www.w3.org/2000/svg';

function esc(value) {
  return String(value ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
}

function num(value) {
  const n = typeof value === 'number' ? value : parseFloat(value);
  return Number.isFinite(n) ? n : null;
}

function cents(price, digits = 1) {
  if (price === null || price === undefined) return '–';
  if (Math.abs(price) >= 1) return `$${price.toFixed(2)}`;
  const c = price * 100;
  return `${c.toFixed(digits)}c`;
}

// Prices run from a few cents negative to $15/kWh in a spike: a sign-keeping
// square root keeps both readable on one axis.
const pScale = (p) => Math.sign(p) * Math.sqrt(Math.abs(p));

class SmartClimateCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: 'open' });
    this._history = null;
    this._historyAt = 0;
    this._historyLoading = false;
    this._signature = '';
    this._renderQueued = false;
    this._hover = null;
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
    const ids = this._ids();
    const sig = ids
      ? [ids.plan, ids.reason, ids.control, this._snapshot()?.entities?.climate]
          .map((id) => hass.states[id]?.last_updated)
          .join('|')
      : '';
    if (sig !== this._signature) {
      this._signature = sig;
      this._scheduleRender();
    }
    if (Date.now() - this._historyAt > HISTORY_REFRESH_MS) this._loadHistory();
  }

  getCardSize() {
    return 14;
  }

  getGridOptions() {
    return { columns: 'full', min_columns: 6 };
  }

  connectedCallback() {
    if (!this._resize && 'ResizeObserver' in window) {
      this._resize = new ResizeObserver(() => this._scheduleRender());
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

  _dark() {
    return Boolean(this._hass?.themes?.darkMode);
  }

  _color(def) {
    return this._dark() ? def.dark : def.light;
  }

  _fmtTime(date, withDay = false) {
    const tz = this._hass?.config?.time_zone;
    const opts = { hour: '2-digit', minute: '2-digit', hour12: false, timeZone: tz };
    const time = new Intl.DateTimeFormat('en-AU', opts).format(date);
    if (!withDay) return time;
    const day = new Intl.DateTimeFormat('en-AU', { weekday: 'short', timeZone: tz }).format(date);
    const today = new Intl.DateTimeFormat('en-AU', { weekday: 'short', timeZone: tz }).format(new Date());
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
    requestAnimationFrame(() => {
      this._renderQueued = false;
      this._render();
    });
  }

  _render() {
    if (!this._hass || !this._config) return;
    const ids = this._ids();
    const planState = this._hass.states[ids.plan];
    const snap = this._snapshot();
    if (!planState || !snap) {
      this.shadowRoot.innerHTML = `<ha-card><div class="empty">Smart Climate entities not found (${esc(ids.plan)}).</div></ha-card>`;
      return;
    }
    const plan = planState.attributes;
    const windows = (plan.windows || []).map((w) => ({ ...w, startD: new Date(w.start), endD: new Date(w.end) }));
    const slots = (plan.slots || []).map((s) => ({ ...s, startD: new Date(s.start), endD: new Date(s.end) }));

    this.shadowRoot.innerHTML = `
      <style>${this._css()}</style>
      <ha-card>
        <div class="head">
          <div>
            <div class="title">Smart Climate</div>
            <div class="sub">What it's doing, why, and the plan for the next day from the price and weather forecasts</div>
          </div>
        </div>
        <div class="chips">${this._chips(snap, windows)}</div>
        ${this._why(snap)}
        <div class="section">Timeline</div>
        <div class="legend">${this._legend(windows)}</div>
        <div class="chart" id="chart"></div>
        <div class="section">Planned windows</div>
        <div class="windows">${windows.map((w) => this._window(w, snap)).join('') || '<div class="empty">No price forecast yet.</div>'}</div>
        ${this._houseModel(snap)}
        <div class="foot">Plan updated ${plan.generated_at ? esc(this._fmtTime(new Date(plan.generated_at))) : '–'}. Each window's rule assumes a warm house; the predicted inside temperature comes from the house model. Live decisions use the real temperature and battery.</div>
      </ha-card>`;
    this._drawChart(this.shadowRoot.getElementById('chart'), snap, slots);
  }

  _chips(snap, windows) {
    const s = snap.settings || {};
    const i = snap.inputs || {};
    const d = snap.decision || {};
    const nowW = windows[0];
    const nextW = windows[1];
    let mode = snap.enabled ? 'Active' : 'Show only';
    if (snap.on_hold && snap.hold_until) mode = `Paused until ${this._fmtTime(new Date(snap.hold_until))}`;
    const target = d.target ?? s.day_target_c;
    const range = d.range || [s.day_min_c, s.day_max_c];
    const chips = [
      ['Mode', mode],
      ['Now', nowW ? KINDS[nowW.kind]?.label : '–'],
      ['Next', nextW ? `${KINDS[nextW.kind]?.label} ${this._fmtTime(nextW.startD, true)}` : '–'],
      ['Inside', i.indoor_c != null ? `${i.indoor_c} °C` : '–'],
      ['Target', target != null ? `${target} °C` : '–'],
      ['Range', `${range[0]}–${range[1]} °C`],
      ['AC', i.hvac_mode ? `${i.hvac_mode}${snap.owns_ac ? ' (ours)' : ''}` : '–'],
      ['Fan', i.fan_mode ? `${i.fan_mode}${d.fan && d.fan !== i.fan_mode && d.action === 'run' ? ` → ${d.fan}` : ''}` : '–'],
      ['Evening off', snap.evening_off ? snap.off_time : 'Off'],
    ];
    const t = snap.today;
    if (t && t.kwh) chips.push(['AC today', `${t.kwh.toFixed(1)} kWh · ${cents(t.cost, 0).replace(/^0c$/, '$0')}${t.free_kwh ? ` (${t.free_kwh.toFixed(1)} kWh free)` : ''}`]);
    return chips.map(([k, v]) => `<span class="chip"><b>${esc(k)}:</b> ${esc(v)}</span>`).join('');
  }

  _why(snap) {
    const i = snap.inputs || {};
    const d = snap.decision || {};
    const s = snap.settings || {};
    const reason = this._hass.states[this._ids().reason]?.state || d.reason || '';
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
      ['Evening', i.after_off_time, 'Between the evening off time and sunrise'],
      ['Night', i.night, 'Night mode on'],
      ['Running away', d.fan === 'focus', `${s.runaway_over_c}° off the setpoint and not improving after ${s.runaway_minutes} min: boost fan`],
    ];
    const readings = [
      ['Inside', i.indoor_c != null ? `${i.indoor_c} °C${i.trend_c_per_h != null ? ` (${i.trend_c_per_h > 0 ? '+' : ''}${i.trend_c_per_h} °C/h)` : ''}` : '–'],
      ['Outside', i.outdoor_c != null ? `${i.outdoor_c} °C` : '–'],
      ['Import', `${cents(i.import_price)} (30 min avg)${i.import_price_now != null ? ` · now ${cents(i.import_price_now)}` : ''}`],
      ['Feed-in', cents(i.export_price)],
      ['Solar', i.solar_kw != null ? `${i.solar_kw.toFixed(1)} kW` : '–'],
      ['AC', i.ac_kw != null ? `${i.ac_kw.toFixed(1)} kW` : '–'],
      ['Off, the house would', snap.house?.drift_now != null && snap.house?.model?.reliable ? `${snap.house.drift_now > 0 ? 'warm' : 'cool'} ${Math.abs(snap.house.drift_now).toFixed(1)} °C/h` : '–'],
      ['Battery', i.battery_pct != null ? `${Math.round(i.battery_pct)}% ${i.battery_kw > 0.05 ? '↓' : i.battery_kw < -0.05 ? '↑' : ''}${i.battery_kw != null ? ` ${Math.abs(i.battery_kw).toFixed(1)} kW` : ''}` : '–'],
    ];
    return `
      <div class="why">
        <div class="why-reason">${esc(reason)}</div>
        ${d.fan_reason ? `<div class="muted small fan">Fan: ${esc(d.fan)}, ${esc(d.fan_reason.charAt(0).toLowerCase() + d.fan_reason.slice(1))}</div>` : ''}
        <div class="factors">${factors
          .map(([label, on, help]) => `<span class="factor ${on ? 'on' : ''}" title="${esc(help)}"><span class="tick">${on ? '✓' : '✗'}</span>${esc(label)}</span>`)
          .join('')}</div>
        <div class="readings">${readings.map(([k, v]) => `<span><span class="muted">${esc(k)}</span> ${esc(v)}</span>`).join('')}</div>
      </div>`;
  }

  _houseModel(snap) {
    const h = snap.house;
    if (!h) return '';
    const m = h.model;
    let body = esc(h.status || '');
    if (m) {
      const parts = [
        `With the AC off the house warms <b>${esc(m.loss_per_h.toFixed(2))} °C/h</b> for every degree hotter outside`,
        m.sun_per_h ? `and <b>${esc(m.sun_per_h.toFixed(2))} °C/h</b> per kW of sun` : '',
      ];
      body = `${parts.filter(Boolean).join(' ')}.${m.cool_kw ? ` The AC typically draws <b>${esc(m.cool_kw)} kW</b> when cooling.` : ''} <span class="muted">${esc(h.status)}${h.fitted_at ? `, ${esc(this._fmtTime(new Date(h.fitted_at), true))}` : ''}.</span>`;
    }
    return `<div class="section">House model</div><div class="house">${body}</div>`;
  }

  _legend(windows) {
    const used = new Set(windows.map((w) => w.kind));
    for (const r of this._history?.rules || []) if (r.v) used.add(r.v);
    const kinds = Object.keys(KINDS).filter((k) => used.has(k));
    const swatch = (color, label, line = false) =>
      line === 'dash'
        ? `<span class="key"><span class="line dash" style="color:${color}"></span>${esc(label)}</span>`
        : `<span class="key"><span class="${line ? 'line' : 'box'}" style="background:${color}"></span>${esc(label)}</span>`;
    return [
      ...kinds.map((k) => swatch(this._color(KINDS[k]), KINDS[k].label)),
      '<span class="gap"></span>',
      swatch(this._color(SERIES.inside), 'Inside', true),
      swatch(this._color(SERIES.outside), 'Outside', true),
      swatch(this._color(SERIES.inside), 'Inside (predicted)', 'dash'),
      swatch('var(--secondary-text-color)', 'AC setpoint / plan', true),
      swatch(this._color(SERIES.import), 'Import price', true),
      swatch(this._color(SERIES.export), 'Feed-in price', true),
    ].join('');
  }

  _window(w, snap) {
    const k = KINDS[w.kind] || KINDS.hold;
    const color = this._color(k);
    const mins = Math.round((w.endD - w.startD) / 60000);
    const dur = mins >= 60 ? `${Math.floor(mins / 60)}h${mins % 60 ? ` ${mins % 60}m` : ''}` : `${mins}m`;
    const price = (label, st) =>
      st
        ? `<div class="price"><b>${esc(cents(st.avg))}</b> <span class="muted">${esc(label)}</span><div class="range"><span class="lo">${esc(cents(st.min))}</span> – <span class="hi">${esc(cents(st.max))}</span></div></div>`
        : '';
    const temps = [
      w.outdoor ? `${Math.round(w.outdoor.min)}–${Math.round(w.outdoor.max)}° outside` : '',
      w.predicted?.start != null && w.predicted?.end != null ? `inside ${w.predicted.start.toFixed(1)} → ${w.predicted.end.toFixed(1)}°` : '',
      w.estimate ? `≈ ${w.estimate.kwh} kWh, ≈ ${w.estimate.cost ? '$' + w.estimate.cost.toFixed(2) : 'free'}` : '',
    ].filter(Boolean).join(' · ');
    return `
      <div class="window" style="--k:${color}">
        <span class="tag">${esc(k.tag)}</span>
        <div class="wmain">
          <div class="wtime">${esc(this._fmtTime(w.startD, true))} – ${esc(this._fmtTime(w.endD, true))} <span class="muted">${esc(dur)}</span></div>
          <div class="wreason">${esc(w.reason)}</div>
          <div class="muted small">${w.setpoint != null ? `Setpoint ${esc(w.setpoint)} °C` : 'AC off'}${temps ? ` · ${esc(temps)}` : ''}</div>
        </div>
        <div class="wprices">${price('import', w.import)}${price('feed-in', w.export)}</div>
      </div>`;
  }

  // --------------------------------------------------------------- chart

  _drawChart(host, snap, slots) {
    const card = this.shadowRoot.querySelector('ha-card');
    const measured = host.clientWidth || (card ? card.clientWidth - 32 : 0);
    if (!measured) {
      // Not laid out yet: draw once the card has a size.
      setTimeout(() => this._scheduleRender(), 100);
      return;
    }
    const width = Math.max(260, measured);
    const now = new Date();
    const t0 = new Date(now - this._config.hours_back * 3600 * 1000);
    const t1 = slots.length ? slots[slots.length - 1].endD : new Date(+now + 24 * 3600 * 1000);
    const L = 44;
    const R = 12;
    const plotW = width - L - R;
    const x = (t) => L + ((t - t0) / (t1 - t0)) * plotW;
    const H = { strip: 18, ac: 8, gap: 10, temp: 170, price: 140, axis: 22 };
    const y0Strip = 4;
    const y0Ac = y0Strip + H.strip + 3;
    const y0Temp = y0Ac + H.ac + H.gap + 6;
    const y0Price = y0Temp + H.temp + H.gap + 14;
    const height = y0Price + H.price + H.axis;
    const svg = document.createElementNS(SVG_NS, 'svg');
    svg.setAttribute('width', width);
    svg.setAttribute('height', height);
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
        'font-size': 10,
        fill: 'var(--secondary-text-color)',
        stroke: 'var(--ha-card-background, var(--card-background-color, #fff))',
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
    text('Plan', { x: L - 6, y: y0Strip + 13, 'text-anchor': 'end' });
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
        rx: 3,
        fill: this._color(k),
        opacity: sg.past ? 0.55 : 0.9,
      });
      if (xb - xa > 58) {
        const t = text(k.label, { x: xa + 6, y: y0Strip + 12.5, fill: '#fff', 'font-weight': 600, 'stroke-width': 0 });
        t.setAttribute('pointer-events', 'none');
      }
    }
    // --- AC running strip
    text('AC', { x: L - 6, y: y0Ac + 7, 'text-anchor': 'end' });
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
          rx: 2,
          fill: r.v === 'fan_only' ? 'var(--disabled-text-color, #9e9e9e)' : 'var(--primary-text-color)',
          opacity: 0.7,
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
    text('°C', { x: L - 6, y: y0Temp - 2, 'text-anchor': 'end' });
    const tStep = tMax - tMin > 16 ? 5 : 2;
    for (let v = Math.ceil(tMin / tStep) * tStep; v <= tMax; v += tStep) {
      add('line', { x1: L, x2: L + plotW, y1: yT(v), y2: yT(v), stroke: 'var(--divider-color)', 'stroke-width': 1 });
      text(String(v), { x: L - 6, y: yT(v) + 3, 'text-anchor': 'end' });
    }
    // comfort range band and target
    const range = d.range || [s.day_min_c, s.day_max_c];
    if (range[0] != null) {
      add('rect', {
        x: L,
        y: yT(range[1]),
        width: plotW,
        height: Math.max(0, yT(range[0]) - yT(range[1])),
        fill: 'var(--primary-text-color)',
        opacity: 0.06,
      });
      text(`range ${range[0]}–${range[1]}°`, { x: L + 4, y: yT(range[1]) + 11 });
    }
    const target = d.target ?? s.day_target_c;
    if (target != null) {
      add('line', { x1: L, x2: L + plotW, y1: yT(target), y2: yT(target), stroke: 'var(--secondary-text-color)', 'stroke-dasharray': '2 3', 'stroke-width': 1 });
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
      if (dStr) add('path', { d: dStr, fill: 'none', 'stroke-width': 2, 'stroke-linejoin': 'round', ...attrs });
    };
    const extendToNow = (pts) => (pts.length ? [...pts, { t: now, v: pts[pts.length - 1].v }] : pts);
    const stepPts = (rows, key) => rows.flatMap((sl) => [{ t: sl.startD, v: sl[key] }, { t: sl.endD, v: sl[key] }]);
    path(extendToNow(h.setpoint || []), yT, { stroke: 'var(--secondary-text-color)' }, true);
    path(stepPts(slots, 'setpoint'), yT, { stroke: 'var(--secondary-text-color)', 'stroke-dasharray': '4 3', opacity: 0.8 });
    path(extendToNow(h.outside || []), yT, { stroke: this._color(SERIES.outside) });
    path(stepPts(slots, 'outdoor'), yT, { stroke: this._color(SERIES.outside), 'stroke-dasharray': '4 3', opacity: 0.8 });
    path(extendToNow(h.inside || []), yT, { stroke: this._color(SERIES.inside) });
    const predicted = [{ t: now, v: snap.inputs?.indoor_c }, ...slots.filter((sl) => sl.predicted != null).map((sl) => ({ t: sl.endD, v: sl.predicted }))];
    if (predicted.length > 1) path(predicted, yT, { stroke: this._color(SERIES.inside), 'stroke-dasharray': '4 3', opacity: 0.9 });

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
    text('c/kWh', { x: L - 6, y: y0Price - 4, 'text-anchor': 'end' });
    const span = pTop - pBot;
    const pStep = span > 1.2 ? 0.25 : span > 0.6 ? 0.2 : 0.1;
    for (let v = Math.ceil(pBot / pStep) * pStep; v <= pTop + 1e-9; v += pStep) {
      const vv = Math.round(v * 100) / 100;
      add('line', { x1: L, x2: L + plotW, y1: yP(vv), y2: yP(vv), stroke: 'var(--divider-color)', 'stroke-width': vv === 0 ? 1.5 : 1 });
      text(String(Math.round(vv * 100)), { x: L - 6, y: yP(vv) + 3, 'text-anchor': 'end' });
    }
    if (pBot < 0) {
      add('line', { x1: L, x2: L + plotW, y1: yP(0), y2: yP(0), stroke: 'var(--secondary-text-color)', 'stroke-width': 1 });
    }
    for (const [label, v] of [
      ['cheap', s.cheap_price],
      ['peak', s.peak_price],
      ['spike', s.spike_price],
    ]) {
      if (v == null || v < pBot || v > pTop) continue;
      add('line', { x1: L, x2: L + plotW, y1: yP(v), y2: yP(v), stroke: 'var(--secondary-text-color)', 'stroke-dasharray': '2 3', 'stroke-width': 1 });
      text(`${label} ${cents(v, 0)}`, { x: L + 4, y: yP(v) - 3 });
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
        const label = `↑ ${cents(peak.v)}/kWh`;
        text(label, { x: Math.min(x(peak.t) + 4, L + plotW - 70), y: y0Price + 10, fill: 'var(--primary-text-color)', 'font-weight': 600 });
      }
    }
    path(extendToNow(h.exp || []), yP, { stroke: this._color(SERIES.export) }, true);
    path(stepPts(slots, 'export'), yP, { stroke: this._color(SERIES.export), 'stroke-dasharray': '4 3', opacity: 0.85 });
    path(extendToNow(h.imp || []), yP, { stroke: this._color(SERIES.import) }, true);
    path(stepPts(slots, 'import'), yP, { stroke: this._color(SERIES.import), 'stroke-dasharray': '4 3', opacity: 0.85 });

    // --- time axis and now line
    const axisY = y0Price + H.price;
    // Hour labels at least ~48 px apart.
    const hoursSpan = (t1 - t0) / 3600000;
    const stepH = [1, 2, 3, 6, 12].find((n) => (plotW / hoursSpan) * n >= 48) || 24;
    const first = new Date(t0);
    first.setMinutes(0, 0, 0);
    for (let t = new Date(first); t <= t1; t = new Date(+t + 3600000)) {
      const hour = Number(new Intl.DateTimeFormat('en-AU', { hour: 'numeric', hour12: false, timeZone: this._hass.config.time_zone }).format(t));
      if (t < t0 || hour % stepH !== 0) continue;
      add('line', { x1: x(t), x2: x(t), y1: y0Temp, y2: axisY, stroke: 'var(--divider-color)', 'stroke-width': 1, opacity: 0.5 });
      text(this._fmtTime(t), { x: x(t), y: axisY + 14, 'text-anchor': 'middle' });
    }
    add('line', { x1: x(now), x2: x(now), y1: y0Strip, y2: axisY, stroke: 'var(--primary-text-color)', 'stroke-width': 1.5 });
    text('now', { x: x(now) + 3, y: y0Temp - 2, fill: 'var(--primary-text-color)' });

    // --- hover: one crosshair, one readout for every series
    const hair = add('line', { y1: y0Strip, y2: axisY, stroke: 'var(--primary-text-color)', 'stroke-width': 1, opacity: 0, 'pointer-events': 'none' });
    const hit = add('rect', { x: L, y: 0, width: plotW, height: axisY, fill: 'transparent' });
    host.innerHTML = '';
    host.appendChild(svg);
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
    const show = (evt) => {
      const rect = svg.getBoundingClientRect();
      const px = Math.min(Math.max(evt.clientX - rect.left, L), L + plotW);
      const t = new Date(+t0 + ((px - L) / plotW) * (t1 - t0));
      const future = t > now;
      const sl = future ? slotAt(t) : null;
      const kind = kindAt(t);
      const rows = [
        ['Plan', kind ? KINDS[kind]?.label : '–', kind ? this._color(KINDS[kind]) : null],
        [future ? 'Inside (predicted)' : 'Inside', fmtT(future ? sl?.predicted : at(h.inside, t)), this._color(SERIES.inside)],
        ['Outside', fmtT(future ? sl?.outdoor : at(h.outside, t)), this._color(SERIES.outside)],
        [future ? 'Planned setpoint' : 'AC setpoint', fmtT(future ? sl?.setpoint : at(h.setpoint, t)), 'var(--secondary-text-color)'],
        ['Import', cents(future ? sl?.import : at(h.imp, t)), this._color(SERIES.import)],
        ['Feed-in', cents(future ? sl?.export : at(h.exp, t)), this._color(SERIES.export)],
      ];
      tip.replaceChildren();
      const head = document.createElement('div');
      head.className = 'tip-head';
      head.textContent = `${this._fmtTime(t, true)}${future ? ' (plan)' : ''}`;
      tip.appendChild(head);
      for (const [label, value, color] of rows) {
        const row = document.createElement('div');
        row.className = 'tip-row';
        const key = document.createElement('span');
        key.className = 'tip-key';
        if (color) key.style.background = color;
        const val = document.createElement('b');
        val.textContent = value;
        const lab = document.createElement('span');
        lab.className = 'muted';
        lab.textContent = label;
        row.append(key, val, lab);
        tip.appendChild(row);
      }
      hair.setAttribute('x1', px);
      hair.setAttribute('x2', px);
      hair.setAttribute('opacity', 0.5);
      tip.style.display = 'block';
      const tw = tip.offsetWidth;
      tip.style.left = `${Math.min(Math.max(px + 12, 4), width - tw - 4)}px`;
      if (px + 12 + tw > width) tip.style.left = `${Math.max(4, px - tw - 12)}px`;
      tip.style.top = `${y0Temp}px`;
    };
    const fmtT = (v) => (v == null ? '–' : `${Math.round(v * 10) / 10} °C`);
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
      ha-card { padding: 16px; overflow: hidden; container-type: inline-size; }
      .head { display: flex; justify-content: space-between; align-items: flex-start; }
      .title { font-size: 20px; font-weight: 600; color: var(--primary-text-color); }
      .sub, .muted, .foot { color: var(--secondary-text-color); }
      .sub { font-size: 12px; margin-top: 2px; }
      .small, .foot { font-size: 12px; }
      .foot { margin-top: 12px; }
      .chips { display: flex; flex-wrap: wrap; gap: 6px; margin: 12px 0; }
      .chip { font-size: 12px; padding: 4px 10px; border-radius: 14px; border: 1px solid var(--divider-color);
        background: var(--secondary-background-color); color: var(--primary-text-color); }
      .why { border: 1px solid var(--divider-color); border-radius: 10px; padding: 12px; }
      .why-reason { font-size: 16px; font-weight: 600; color: var(--primary-text-color); margin-bottom: 8px; }
      .fan { margin: -4px 0 8px; }
      .factors { display: flex; flex-wrap: wrap; gap: 6px; }
      .factor { font-size: 12px; padding: 3px 8px; border-radius: 6px; color: var(--secondary-text-color);
        border: 1px dashed var(--divider-color); cursor: help; }
      .factor.on { color: var(--primary-text-color); border-style: solid; border-color: var(--primary-text-color); font-weight: 600; }
      .tick { margin-right: 4px; }
      .readings { display: flex; flex-wrap: wrap; gap: 14px; font-size: 13px; margin-top: 10px; color: var(--primary-text-color); }
      .section { font-size: 12px; font-weight: 600; letter-spacing: .04em; text-transform: uppercase;
        color: var(--secondary-text-color); margin: 18px 0 8px; }
      .legend { display: flex; flex-wrap: wrap; gap: 4px 12px; font-size: 12px; color: var(--primary-text-color); margin-bottom: 6px; }
      .key { display: inline-flex; align-items: center; gap: 5px; }
      .box { width: 10px; height: 10px; border-radius: 2px; display: inline-block; }
      .line { width: 14px; height: 2px; display: inline-block; }
      .gap { width: 8px; }
      .line.dash { background: repeating-linear-gradient(90deg, currentColor 0 4px, transparent 4px 7px); }
      .house { font-size: 13px; color: var(--primary-text-color); line-height: 1.5; }
      .chart { position: relative; }
      .chart svg { display: block; touch-action: pan-y; }
      .tip { position: absolute; display: none; pointer-events: none; background: var(--card-background-color);
        border: 1px solid var(--divider-color); border-radius: 8px; padding: 8px 10px; font-size: 12px;
        box-shadow: 0 2px 8px rgba(0,0,0,.15); color: var(--primary-text-color); min-width: 150px; z-index: 2; }
      .tip-head { font-weight: 600; margin-bottom: 4px; }
      .tip-row { display: flex; align-items: center; gap: 6px; line-height: 18px; }
      .tip-key { width: 12px; height: 2px; display: inline-block; }
      .windows { display: flex; flex-direction: column; gap: 8px; max-height: 520px; overflow-y: auto; }
      .window { display: flex; gap: 12px; align-items: center; border: 1px solid var(--divider-color);
        border-left: 4px solid var(--k); border-radius: 8px; padding: 10px 12px; }
      .tag { font-size: 11px; font-weight: 700; padding: 4px 8px; border-radius: 6px; white-space: nowrap;
        color: var(--primary-text-color); background: color-mix(in srgb, var(--k) 22%, transparent); }
      .wmain { flex: 1; min-width: 0; }
      .wtime { font-weight: 600; color: var(--primary-text-color); }
      .wreason { font-size: 13px; color: var(--primary-text-color); margin: 2px 0; }
      .wprices { display: flex; flex-direction: column; gap: 4px; text-align: right; font-size: 12px; color: var(--primary-text-color); }
      .price b { font-size: 14px; }
      .range { font-size: 11px; color: var(--secondary-text-color); }
      .empty { padding: 16px; color: var(--secondary-text-color); }
      @container (max-width: 520px) {
        .window { flex-wrap: wrap; align-items: flex-start; }
        .wmain { flex: 1 1 calc(100% - 96px); }
        .wprices { flex: 1 1 100%; flex-direction: row; gap: 18px; text-align: left; padding-left: 2px; }
        .readings { gap: 10px; }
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
