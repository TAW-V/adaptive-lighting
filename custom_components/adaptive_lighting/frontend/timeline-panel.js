/**
 * Timeline editor for Adaptive Lighting.
 *
 * A plain web component without dependencies or a build step: this file is what
 * the browser loads. All calculations are done by the integration
 * (`timeline.py`) through websocket commands, so the chart always shows what
 * the lights will do. While something is dragged, it follows the pointer by
 * itself and the calculated chart catches up.
 */

const API = "adaptive_lighting/timeline/";
const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const AUTOMATIC = "Automatic";
const SUN_CURVE = "Sun curve";
const EVENTS = {
  sunrise: "Sunrise",
  sunset: "Sunset",
  noon: "Middle of the day (sun at its highest)",
  midnight: "Middle of the night",
  dawn: "First light (dawn)",
  dusk: "Last light (dusk)",
  rising: "Sun rises past a height",
  setting: "Sun drops below a height",
};
const SHAPES = {
  adaptive: "Like Adaptive Lighting",
  linear: "Straight",
  smooth: "Smooth",
  ease_in: "Starts slowly",
  ease_out: "Ends slowly",
  ease_in_out: "Starts and ends slowly",
  fast_start: "Starts fast, ends smoothly",
};
const LISTS = { brightness: "Brightness", color: "Temperature", scenes: "Scene" };
const TRACKS = {
  brightness: { unit: "%", low: 1, high: 100, step: 1, key: 5 },
  color: { unit: "K", low: 1000, high: 10000, step: 50, key: 100 },
};
// While dragging, the chart is calculated at most once in this time.
const CALCULATE_MS = 150;
// A point that goes on from the previous one gets a value when it differs this much.
const DIFFERENT = { brightness: 3, color: 75 };
const LAST = 1439;
const PLAY_SECONDS = 60;

// Unsaved changes survive leaving the panel (not reloading the page).
const kept = { drafts: null, undo: [] };

const clone = (value) => JSON.parse(JSON.stringify(value));
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const clamp = (value, low, high) => Math.max(low, Math.min(high, value));
const round1 = (value) => Math.round(value * 10) / 10;
const esc = (text) =>
  String(text ?? "").replace(
    /[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c],
  );
const newId = () => Math.random().toString(36).slice(2, 10);
const clock = (minute) => {
  const m = ((Math.round(minute) % 1440) + 1440) % 1440;
  return `${String(Math.floor(m / 60)).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`;
};
const parseClock = (text) => {
  const match = /^(\d{1,2}):(\d{2})/.exec(text || "");
  return match ? clamp(match[1] * 60 + +match[2], 0, LAST) : null;
};
const css = (rgb) => (rgb ? `rgb(${rgb.join(",")})` : "var(--secondary-text-color)");
const toHex = (rgb) => `#${rgb.map((v) => v.toString(16).padStart(2, "0")).join("")}`;
const fromHex = (hex) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));
const signed = (minutes) => `${minutes < 0 ? "−" : "+"}${Math.abs(Math.round(minutes))} min`;
const options = (names, chosen) =>
  Object.entries(names)
    .map(([value, name]) => `<option value="${esc(value)}" ${value === chosen ? "selected" : ""}>${esc(name)}</option>`)
    .join("");

const STYLE = `
:host { display:block; min-height:100vh; background:var(--primary-background-color);
  color:var(--primary-text-color); font-family:var(--paper-font-body1_-_font-family, Roboto, sans-serif);
  font-size:14px; -webkit-tap-highlight-color:transparent; }
* { box-sizing:border-box; }
header { position:sticky; top:0; z-index:5; display:flex; align-items:center; gap:8px; min-height:56px;
  padding:0 12px; background:var(--app-header-background-color, var(--primary-color));
  color:var(--app-header-text-color, #fff); }
header h1 { flex:1; font-size:18px; font-weight:500; margin:0; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
header button { background:none; color:inherit; border-color:transparent; }
header button.save:not(:disabled) { background:var(--card-background-color); color:var(--primary-color); }
main { max-width:1100px; margin:0 auto; padding:12px; display:grid; gap:12px; grid-template-columns:minmax(0,1fr); }
.card { background:var(--card-background-color); border-radius:12px; padding:14px;
  border:1px solid var(--divider-color); }
h2 { font-size:15px; font-weight:500; margin:0 0 10px; }
button, select, input { font:inherit; color:inherit; }
button { border:1px solid var(--divider-color); background:var(--card-background-color); border-radius:18px;
  padding:7px 14px; min-height:36px; cursor:pointer; }
button:disabled { opacity:.4; cursor:default; }
button.on { background:var(--primary-color); border-color:var(--primary-color); color:var(--text-primary-color, #fff); }
button.icon { padding:0; width:36px; border-radius:50%; font-size:18px; line-height:1; flex:none; }
button.danger { color:var(--error-color); }
button:focus-visible, select:focus-visible, input:focus-visible, [tabindex]:focus-visible {
  outline:2px solid var(--primary-color); outline-offset:2px; }
select, input[type=text], input[type=time], input[type=number], input[type=date] {
  background:var(--secondary-background-color); border:1px solid var(--divider-color); border-radius:8px;
  padding:6px 8px; min-height:36px; max-width:100%; }
input[type=number] { width:84px; }
input[type=range] { flex:1; min-width:80px; accent-color:var(--primary-color); height:28px; }
input[type=range].temp { appearance:none; height:14px; border-radius:7px;
  background:linear-gradient(90deg,#ff8b14,#ffb46b,#ffe4ce,#fff,#d6e1ff); }
input[type=color] { width:44px; height:36px; padding:2px; border:1px solid var(--divider-color); border-radius:8px; background:none; }
.row { display:flex; flex-wrap:wrap; align-items:center; gap:8px; }
.row + .row { margin-top:10px; }
.row > .row { margin-top:0; }
.grow { flex:1; }
.muted { color:var(--secondary-text-color); }
.label { width:104px; flex:none; color:var(--secondary-text-color); }
.warn { color:var(--warning-color); }
.seg { display:inline-flex; border:1px solid var(--divider-color); border-radius:18px; overflow:hidden; }
.seg button { border:0; border-radius:0; }
.day { width:46px; padding:7px 0; }
.chart { position:relative; touch-action:pan-y; user-select:none; -webkit-user-select:none; }
svg { display:block; width:100%; overflow:visible; }
svg text { fill:var(--secondary-text-color); font-size:11px; }
.grid { stroke:var(--divider-color); stroke-width:1; }
.handle { cursor:pointer; }
.handle.h { cursor:ew-resize; }
.handle.v { cursor:ns-resize; }
.handle.h.v { cursor:move; }
.handle.selected, .handle.selected * { touch-action:none; }
.handle:focus:not(:focus-visible), .handle.selected:focus, .handle.selected[tabindex]:focus-visible { outline:none; }
svg ~ svg.pressed { position:absolute; inset:0; opacity:0; pointer-events:none; }
.handle .arrow { fill:var(--primary-color); stroke:none; pointer-events:none; }
.bubble { pointer-events:none; }
.bubble rect { fill:var(--primary-text-color); }
.bubble text { fill:var(--primary-background-color); font-size:13px; font-weight:500; }
.title { font-size:13px; font-weight:500; fill:var(--primary-text-color); }
h2 .muted { font-weight:400; }
.handle circle, .handle rect.knob { stroke:var(--card-background-color); stroke-width:2; }
.handle .ring { fill:none; stroke:var(--primary-color); stroke-width:3; }
.now { stroke:var(--error-color); stroke-width:2; }
.play { stroke:var(--primary-color); stroke-width:2; }
.room { display:grid; grid-template-columns:150px 1fr; gap:4px 12px; align-items:center; padding:8px 0;
  border-top:1px solid var(--divider-color); }
.room:first-of-type { border-top:0; }
.room > a { color:inherit; font-weight:500; cursor:pointer; overflow-wrap:anywhere; }
.room .state { grid-column:2; }
.setting { display:flex; flex-wrap:wrap; align-items:center; gap:6px 8px; padding:8px 0; border-top:1px solid var(--divider-color); }
.setting > .label { width:120px; }
.setting label { display:inline-flex; align-items:center; gap:6px; }
.setting select { min-width:0; }
.fields { display:flex; flex-wrap:wrap; align-items:center; gap:6px 12px; flex:1; min-width:210px; }
.keep { display:inline-flex; flex-wrap:wrap; align-items:center; gap:6px; }
details { margin-top:8px; }
details summary { cursor:pointer; padding:12px 0 8px; color:var(--primary-color); border-top:1px solid var(--divider-color); }
line.tick { stroke:var(--secondary-text-color); stroke-dasharray:2 3; stroke-opacity:.6; }
.chip { display:inline-flex; align-items:center; gap:6px; border-radius:14px; padding:3px 4px 3px 12px;
  background:var(--secondary-background-color); }
.chip button { min-height:28px; padding:2px 10px; }
.name { font-weight:500; }
.handle.out { opacity:.4; }
svg text.out { opacity:.55; }
svg text.name { fill:var(--primary-text-color); paint-order:stroke; stroke:var(--card-background-color); stroke-width:3px; }
.form { border-top:3px solid var(--primary-color); }
.form input.name { font-size:16px; min-width:0; width:100px; }
.dot { width:14px; height:14px; border-radius:50%; flex:none; background:#ffd27a; border:1px solid #555; }
.dot.color { background:linear-gradient(90deg,#ff8b14,#fff,#d6e1ff); }
.dot.scenes { border-radius:3px; background:var(--primary-color); }
.time { padding:0 0 8px 128px; }
.time:empty { display:none; }
.time b { color:var(--primary-text-color); }
button.small { width:26px; min-height:26px; font-size:14px; }
details.plain { margin:0; }
details.plain summary { border:0; padding:0; }
details.plain[open] summary { padding-bottom:12px; }
.toast { position:fixed; left:50%; bottom:24px; transform:translateX(-50%); max-width:90vw; z-index:9;
  background:var(--primary-text-color); color:var(--primary-background-color); padding:12px 18px; border-radius:8px; }
dialog { border:0; border-radius:12px; padding:20px; max-width:420px; background:var(--card-background-color); color:inherit; }
dialog::backdrop { background:rgba(0,0,0,.5); }
dialog .row { justify-content:flex-end; margin-top:16px; }
@media (max-width:760px) {
  main { padding:8px; }
  .setting > .label { width:100%; }
  .time { padding-left:0; }
  .room { grid-template-columns:1fr; }
  .room .state { grid-column:1; }
  .label { width:86px; }
  .day { width:40px; }
  header { padding:0 4px; gap:2px; }
  header button { padding:7px 10px; }
}`;

class LightTimelines extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._evaluated = {}; // By entry id: the last calculated day.
    this._busy = {};
    this._entry = null; // null: the whole house.
    this._timeline = null;
    this._active = null; // { list, id }: the selected point or scene.
    this._drag = null; // What is dragged, and where it is.
    this._group = null; // The point selected in the whole house view.
    this._together = new Set();
    this._light = null; // The light in the chart; null: all lights.
    this._opened = {}; // The parts that are folded out.
    this._sides = {}; // Before or after, chosen while it is 0 minutes.
  }

  // --- Home Assistant sets these properties

  set hass(hass) {
    const old = this._hass;
    this._hass = hass;
    if (!old) {
      this._load();
      return;
    }
    if (!this._profiles) return;
    // Lights change often while the panel is open: only show the status again
    // when something in it changed.
    const watched = this._profiles.flatMap((p) => [p.switch, p.sleep_switch, p.select]);
    if (watched.some((id) => id && old.states[id] !== hass.states[id])) this._renderStatus();
  }

  set narrow(narrow) {
    this._narrow = narrow;
  }

  connectedCallback() {
    this._clockTimer = setInterval(() => this._drawCharts(), 60000);
    this._resize = new ResizeObserver(() => {
      if (this._width !== this.clientWidth) {
        this._width = this.clientWidth;
        this._drawCharts();
      }
    });
    this._resize.observe(this);
  }

  disconnectedCallback() {
    clearInterval(this._clockTimer);
    this._resize.disconnect();
    this._stopPreview();
  }

  // --- Data

  async _load() {
    try {
      const result = await this._hass.callWS({ type: `${API}list` });
      this._profiles = result.profiles;
      this._today = result.today;
      this._timeZone = result.time_zone;
      this._date ??= result.today;
      const drafts = {};
      for (const p of this._profiles) {
        const keep = kept.drafts && p.entry_id in kept.drafts;
        drafts[p.entry_id] = keep ? kept.drafts[p.entry_id] : clone(p.profile);
      }
      this._drafts = kept.drafts = drafts;
    } catch (err) {
      this._error = err.message || String(err);
    }
    this._listen();
    this._render();
  }

  get _profile() {
    return this._profiles.find((p) => p.entry_id === this._entry);
  }

  get _draft() {
    return this._drafts[this._entry];
  }

  _changed(entryId) {
    const stored = this._profiles.find((p) => p.entry_id === entryId).profile;
    return !same(stored, this._drafts[entryId]);
  }

  get _dirty() {
    return this._profiles?.some((p) => this._changed(p.entry_id)) ?? false;
  }

  /** The timeline a profile follows on the shown date. */
  _activeTimeline(entryId) {
    const draft = this._drafts[entryId];
    if (!draft?.timelines.length) return null;
    const weekday = (new Date(`${this._date}T12:00:00Z`).getUTCDay() + 6) % 7;
    return (
      draft.timelines.find((t) => t.name === draft.selection) ||
      draft.timelines.find((t) => t.days.includes(weekday))
    );
  }

  get _currentTimeline() {
    return this._draft?.timelines.find((t) => t.id === this._timeline);
  }

  get _currentItem() {
    return this._active && this._currentTimeline?.[this._active.list].find((k) => k.id === this._active.id);
  }

  _select(list, id) {
    if (this._active?.id !== id || this._active.list !== list) this._sides = {};
    this._active = { list, id };
  }

  /** Remember the drafts before a change; moves of one control are one step. */
  _remember(key = null) {
    const now = Date.now();
    if (key && this._lastKey === key && now - this._lastTime < 1500) {
      this._lastTime = now;
      return;
    }
    this._lastKey = key;
    this._lastTime = now;
    kept.undo.push(JSON.stringify(this._drafts));
    if (kept.undo.length > 100) kept.undo.shift();
  }

  _restore(drafts) {
    this._drafts = kept.drafts = drafts;
    this._lastKey = this._drag = null;
    if (this._entry && !this._draft) this._entry = null;
    if (this._entry && !this._currentTimeline) this._timeline = this._draft.timelines[0].id;
    if (this._group && !this._find(this._group)) this._group = null;
    this._render();
  }

  _undo() {
    if (kept.undo.length) this._restore(JSON.parse(kept.undo.pop()));
  }

  async _discard() {
    if (!(await this._confirm("Discard all changes since the last save?", "Discard"))) return;
    kept.undo = [];
    this._restore(Object.fromEntries(this._profiles.map((p) => [p.entry_id, clone(p.profile)])));
  }

  async _save() {
    await this._stopPreview();
    for (const p of this._profiles) {
      if (!this._changed(p.entry_id)) continue;
      try {
        p.profile = await this._hass.callWS({
          type: `${API}save`,
          entry_id: p.entry_id,
          profile: this._drafts[p.entry_id],
        });
        this._drafts[p.entry_id] = clone(p.profile);
      } catch (err) {
        this._toast(`${p.name} was not saved: ${err.message}`);
        this._render();
        return;
      }
    }
    kept.undo = [];
    this._toast("Saved");
    this._load(); // The select entity may be new.
  }

  /** Calculate a profile's day. Every result is shown; changes in between are
   * calculated after it. */
  async _evaluate(entryId) {
    if (this._busy[entryId]) {
      this._busy[entryId] = "again";
      return;
    }
    const timeline = entryId === this._entry ? this._currentTimeline : this._activeTimeline(entryId);
    if (!timeline) return;
    this._busy[entryId] = "busy";
    const started = performance.now();
    const dropped = this._drag?.dropped ? this._drag : null;
    try {
      const result = await this._hass.callWS({
        type: `${API}evaluate`,
        entry_id: entryId,
        profile: this._drafts[entryId],
        timeline_id: timeline.id,
        date: this._date,
        light: entryId === this._entry ? this._light || null : null,
      });
      this._evaluated[entryId] = { ...result, timeline: timeline.id };
      if (this._sorting && entryId === this._entry && this._busy[entryId] !== "again" && this._sort(result)) {
        this._busy[entryId] = null;
        this._render();
        return;
      }
      if (entryId === this._entry) this._problem = null;
    } catch (err) {
      if (entryId === this._entry) this._problem = err.message;
    }
    // Now the calculated chart has what was dropped.
    if (dropped && this._drag === dropped) this._drag = null;
    this._drawChart(entryId);
    if (entryId === this._entry) this._drawTimes();
    if (this._busy[entryId] === "again" && this._drag && !this._drag.dropped) {
      const wait = CALCULATE_MS - (performance.now() - started);
      if (wait > 0) await new Promise((resolve) => setTimeout(resolve, wait));
    }
    const again = this._busy[entryId] === "again";
    this._busy[entryId] = null;
    if (again) this._evaluate(entryId);
    else if (entryId === this._entry && this._preview && !this._playing) this._showOnLights();
  }


  // --- Rendering

  _render() {
    const root = this.shadowRoot;
    const focused = root.activeElement?.dataset.f;
    const handle = root.activeElement?.dataset.h;
    root.innerHTML = `<style>${STYLE}</style>${this._header()}<main>${this._body()}</main><dialog></dialog>`;
    if (focused) root.querySelector(`[data-f="${CSS.escape(focused)}"]`)?.focus();
    if (!this._profiles) return;
    this._renderStatus();
    this._drawCharts();
    if (handle) root.querySelector(`[data-h="${CSS.escape(handle)}"]`)?.focus({ preventScroll: true });
    for (const id of this._entry ? [this._entry] : this._profiles.map((p) => p.entry_id)) {
      this._evaluate(id);
    }
  }

  _header() {
    const title = this._entry ? this._profile.name : "Light timelines";
    return `<header>
      ${
        this._entry
          ? '<button class="icon" data-act="house" aria-label="Back to all lights" title="Back">←</button>'
          : '<button class="icon" data-act="menu" aria-label="Open the sidebar" title="Menu">☰</button>'
      }
      <h1>${esc(title)}</h1>
      <button data-act="undo" ${kept.undo.length ? "" : "disabled"}>Undo</button>
      <button data-act="discard" ${this._dirty ? "" : "disabled"}>Discard</button>
      <button class="save" data-act="save" ${this._dirty ? "" : "disabled"}>Save</button>
    </header>`;
  }

  _updateHeader() {
    const header = this.shadowRoot.querySelector("header");
    if (header) header.outerHTML = this._header();
  }

  _body() {
    if (this._error) return `<div class="card">Could not load the timelines: ${esc(this._error)}</div>`;
    if (!this._profiles) return '<div class="card">Loading…</div>';
    if (!this._profiles.length) {
      return '<div class="card">There are no Adaptive Lighting profiles yet. Add one under Settings → Devices &amp; services.</div>';
    }
    return this._entry ? this._profileView() : this._houseView();
  }

  _dateRow() {
    const date = new Date(`${this._date}T12:00:00Z`);
    return `<div class="row">
      <button data-act="today" class="${this._date === this._today ? "on" : ""}">Today</button>
      <button class="icon" data-act="date" data-days="-1" aria-label="Previous day">‹</button>
      <input type="date" data-f="date" aria-label="Date" value="${this._date}">
      <button class="icon" data-act="date" data-days="1" aria-label="Next day">›</button>
      <span class="muted">${DAYS[(date.getUTCDay() + 6) % 7]}</span>
    </div>`;
  }

  _houseView() {
    const rooms = this._profiles
      .map((p) => {
        const timeline = this._activeTimeline(p.entry_id);
        return `<div class="room">
          <a tabindex="0" role="button" data-act="open" data-entry="${esc(p.entry_id)}">${esc(p.name)}</a>
          ${
            timeline
              ? `<div class="chart" data-chart="${esc(p.entry_id)}"></div>`
              : `<div class="row"><span class="muted grow">Uses the Adaptive Lighting settings</span>
                 <button data-act="import" data-entry="${esc(p.entry_id)}">Create timeline</button></div>`
          }
          <div class="state" data-status="${esc(p.entry_id)}"></div>
        </div>`;
      })
      .join("");
    return `<div class="card">${this._dateRow()}</div><div class="card">${rooms}</div>${this._togetherCard()}`;
  }

  _find({ entry, timeline, list, id }) {
    return this._drafts[entry]?.timelines.find((t) => t.id === timeline)?.[list]?.find((k) => k.id === id);
  }

  /** Points of the same kind in other rooms that are based on the same thing. */
  _matches() {
    const { anchor } = this._find(this._group);
    const { list } = this._group;
    const matches = [];
    for (const p of this._profiles) {
      const timeline = this._activeTimeline(p.entry_id);
      if (!timeline || p.entry_id === this._group.entry) continue;
      for (const k of timeline[list]) {
        const a = k.anchor;
        const equal =
          a.type === anchor.type &&
          (a.type === "clock"
            ? Math.abs(a.minute - anchor.minute) < 1
            : a.type === "sun"
              ? a.event === anchor.event && a.elevation === anchor.elevation && a.offset === anchor.offset
              : same(a, anchor));
        if (equal) matches.push({ entry: p.entry_id, timeline: timeline.id, list, id: k.id, name: p.name });
      }
    }
    return matches;
  }

  _togetherCard() {
    if (!this._group || !this._find(this._group)) {
      return '<div class="card muted">Click a room to edit it, or a point to change it in several rooms at once.</div>';
    }
    const { list } = this._group;
    const matches = this._matches();
    const name = this._profiles.find((p) => p.entry_id === this._group.entry).name;
    const k = this._find(this._group);
    return `<div class="card">
      <h2>${esc(name)}: ${esc(this._nameOf(k, list))} <span class="muted">${LISTS[list]}</span></h2>
      ${
        matches.length
          ? `<div class="row"><span class="label">Also change</span>${matches
              .map((m) => {
                const id = `${m.entry}/${m.id}`;
                return `<label class="row"><input type="checkbox" data-together="${esc(id)}" ${this._together.has(id) ? "checked" : ""}>${esc(m.name)}</label>`;
              })
              .join("")}</div>`
          : ""
      }
      <div class="row">
        <button data-act="shift" data-by="-15">15 min earlier</button>
        <button data-act="shift" data-by="15">15 min later</button>
        ${list === "brightness" ? '<button data-act="dim" data-by="-5">Dimmer</button><button data-act="dim" data-by="5">Brighter</button>' : ""}
        ${list === "color" ? '<button data-act="warm" data-by="-200">Warmer</button><button data-act="warm" data-by="200">Cooler</button>' : ""}
        <span class="grow"></span>
        <button data-act="edit-group">Edit in the room</button>
      </div>
    </div>`;
  }

  _changeTogether(change) {
    this._remember();
    const all = [this._group, ...this._matches().filter((m) => this._together.has(`${m.entry}/${m.id}`))];
    for (const item of all) {
      const day = this._evaluated[item.entry]?.points[item.list].find((p) => p.id === item.id);
      change(this._find(item), day, item);
    }
    this._render();
  }

  /** What a point or scene is called. */
  _nameOf(k, list) {
    if (k.name) return k.name;
    return list === "scenes" ? this._sceneName(k.entity_id) : this._timeText(k.anchor);
  }

  /** The number of a value; null for a color. */
  _number(value) {
    return typeof value === "object" ? (value?.kelvin ?? null) : value;
  }

  /** The time of a point in words. */
  _timeText(a) {
    if (a.type === "clock") return clock(a.minute);
    const offset = Math.round(a.offset) ? ` ${signed(a.offset)}` : "";
    if (a.type === "sun") return `${EVENTS[a.event]}${offset}`;
    return a.type === "between" ? "Between two points" : `After another point${offset}`;
  }

  _profileView() {
    const draft = this._draft;
    if (!draft) {
      return `<div class="card">
        <p>These lights use their Adaptive Lighting settings. A new timeline does the same, as points that you can move.</p>
        <button class="on" data-act="import" data-entry="${esc(this._entry)}">Create timeline</button>
        <div class="row" data-status="${esc(this._entry)}"></div></div>`;
    }
    const timeline = this._currentTimeline;
    const many = draft.timelines.length > 1;
    return `
      <div class="card">
        ${
          many
            ? `<div class="row">${draft.timelines
                .map(
                  (t) =>
                    `<button data-act="timeline" data-id="${esc(t.id)}" class="${t === timeline ? "on" : ""}">${esc(t.name)}</button>`,
                )
                .join("")}</div>`
            : ""
        }
        <div class="row">${this._dateRow()}${
          this._profile.lights.length > 1
            ? `<select data-f="light" aria-label="Lights in the chart"><option value="">All lights</option>${this._profile.lights
                .map((id) => `<option value="${esc(id)}" ${id === this._light ? "selected" : ""}>${esc(this._lightName(id))}</option>`)
                .join("")}</select>`
            : ""
        }<span class="grow"></span>
          <button data-act="show" class="${this._preview && !this._playing ? "on" : ""}">${this._preview && !this._playing ? "Stop showing" : "Show on lights"}</button>
          <button data-act="play" class="${this._playing ? "on" : ""}">${this._playing ? "Stop" : "Play day on lights"}</button>
        </div>
        <div class="chart" data-chart="${esc(this._entry)}"></div>
        <div class="row"><span class="muted">Add</span>
          <button data-act="add" data-list="brightness">Brightness point</button>
          <button data-act="add" data-list="color">Temperature point</button>
          <button data-act="add" data-list="scenes">Scene</button></div>
        <div class="row" data-left-out></div>
        <div data-problem></div>
        <div class="row" data-status="${esc(this._entry)}"></div>
      </div>
      <div data-form>${this._form()}</div>
      <div class="card"><details class="plain" data-open="days" ${this._opened.days ? "open" : ""}><summary>Days and timelines</summary>
        <div class="row">
          <input type="text" data-f="timeline-name" aria-label="Name of the timeline" maxlength="64" value="${esc(timeline.name)}">
          ${DAYS.map(
            (day, i) =>
              `<button class="day ${timeline.days.includes(i) ? "on" : ""}" data-act="day" data-day="${i}" aria-pressed="${timeline.days.includes(i)}">${day}</button>`,
          ).join("")}
        </div>
        <div class="row">
          <label>In use <select data-f="selection">${[AUTOMATIC, ...draft.timelines.map((t) => t.name), SUN_CURVE]
            .map(
              (name) =>
                `<option value="${esc(name)}" ${name === draft.selection ? "selected" : ""}>${esc(
                  name === AUTOMATIC ? "By day of the week" : name === SUN_CURVE ? "None: the Adaptive Lighting settings" : `Always ${name}`,
                )}</option>`,
            )
            .join("")}</select></label>
          <button data-act="add-timeline">Other days, other timeline</button>
          <span class="grow"></span>
          <button data-act="start-over">Start over</button>
          <button class="danger" data-act="delete-timeline">Delete timeline</button>
        </div></details>
      </div>`;
  }

  // --- The form of a point or scene

  _form() {
    const { list, id } = this._active || {};
    const k = list && this._currentTimeline[list].find((item) => item.id === id);
    if (!k) return '<div class="card muted">Click a point to change it. Double-click in a chart to add one.</div>';
    const day = this._dayOf(list, id);
    const scene = list === "scenes";
    const more = scene ? this._limits("anchor", k.anchor) + (k.end ? this._limits("end", k.end) : "") : `
      ${this._limits("anchor", k.anchor)}`;
    return `<div class="card form" data-list="${list}">
      <div class="row"><span class="dot ${list}"></span>
        <input type="text" class="grow name" data-f="name" aria-label="Name" maxlength="64" placeholder="${esc(this._nameOf({ ...k, name: "" }, list))}" value="${esc(k.name)}">
        <button data-act="copy">Copy</button>
        <button class="danger" data-act="delete">Delete</button></div>
      <div class="setting"><span class="label">${scene ? "Starts, based on" : "Based on"}</span><div class="fields">${this._based("anchor", k.anchor, list)}</div></div>
      <div data-time class="muted time">${this._timeInfo(k, list, day)}</div>
      ${
        scene
          ? `<div class="setting"><span class="label">Scene</span><select class="grow" data-f="scene" aria-label="Scene or script">${this._sceneOptions(k.entity_id)}</select></div>
             <div class="setting"><span class="label">Fades in during</span><div class="fields"><span class="keep"><input type="number" min="0" max="100" step="1" data-f="transition" aria-label="Transition in minutes" value="${round1(k.transition)}"> min</span></div></div>
             <div class="setting"><span class="label">Ends, based on</span><div class="fields">${this._based("end", k.end, list)}</div></div>`
          : `<div class="setting"><span class="label">${list === "color" ? "Color" : "Brightness"}</span><div class="fields">${this._valueRow(list, k, day)}</div></div>
             ${this._ownValues(list, k)}
             <div class="setting"><span class="label">Line to this point</span><div class="fields">
               <select data-f="shape" aria-label="Shape of the line">${options(SHAPES, k.line.shape)}</select>
             </div></div>`
      }
      <details data-open="more" ${this._opened.more ? "open" : ""}><summary>More</summary>${more}
        <div class="setting"><label><input type="checkbox" data-f="auto_on" ${k.auto_on ? "checked" : ""}>Turn on lights that are off</label></div>
      </details></div>`;
  }

  /** The one question about time: what is it based on? */
  _based(field, a, list) {
    const kind = !a ? "next" : a.type === "sun" ? a.event : a.type;
    const entry = ([value, name]) => `<option value="${value}" ${value === kind ? "selected" : ""}>${name}</option>`;
    const select = `<select data-f="${field}:kind" aria-label="Based on">
      ${field === "end" ? entry(["next", "The next point"]) : ""}
      ${[["clock", "Clock time"], ["sunrise", "Sunrise"], ["sunset", "Sunset"], ["point", "Another point"]].map(entry).join("")}
      <optgroup label="Other">${[
        ...(list === "scenes" ? [] : [["between", !a || a.type !== "between" || a.percent === 50 ? "Halfway between two points" : "Between two points"]]),
        ...["noon", "midnight", "dawn", "dusk", "rising", "setting"].map((e) => [e, EVENTS[e]]),
      ].map(entry).join("")}</optgroup></select>`;
    if (!a) return select;
    if (a.type === "clock") {
      return `${select}<input type="time" data-f="${field}:minute" aria-label="Time" value="${clock(a.minute)}">`;
    }
    const offset = Math.round(a.offset);
    const side = this._sides[field] ?? (offset < 0 ? -1 : 1);
    const when = `<span class="keep"><input type="number" min="0" max="1080" step="1" data-f="${field}:offset" aria-label="Minutes before or after" value="${Math.abs(offset)}"> min
      <select data-f="${field}:side" aria-label="Before or after">${options({ "-1": "before", 1: "after" }, String(offset ? Math.sign(offset) : side))}</select></span>`;
    let extra = "";
    if (a.type === "point") {
      extra = `<select data-f="${field}:target" aria-label="Which point">${this._targets(list)
        .map((t) => `<option value="${esc(`${t.list}/${t.id}`)}" ${t.list === a.track && t.id === a.id ? "selected" : ""}>${esc(t.label)}</option>`)
        .join("")}</select>`;
    } else if (a.type === "between") {
      const choice = (index) =>
        `<select data-f="${field}:half${index}" aria-label="Point ${index + 1}">${this._currentTimeline[list]
          .filter((k) => k.id !== this._active.id && !this._dependsOn(k.anchor, list, this._active.id, list))
          .map((k) => `<option value="${esc(k.id)}" ${k.id === a.points[index] ? "selected" : ""}>${esc(this._nameOf(k, list))}</option>`)
          .join("")}</select>`;
      extra = `<span class="keep"><input type="number" min="0" max="100" step="1" data-f="${field}:percent" aria-label="Percentage of the way" value="${round1(a.percent)}"> % of the way</span>
        <span class="keep">from ${choice(0)} to ${choice(1)}</span>`;
      if (!offset) return `${select}${extra}`;
    } else if (a.event === "rising" || a.event === "setting") {
      extra = `<span class="keep"><input type="number" min="-18" max="60" step="1" data-f="${field}:elevation" aria-label="Height of the sun" value="${a.elevation}">°</span>`;
    }
    return `${select}${extra}${when}`;
  }

  /** The time today, and what keeps it there. */
  _timeInfo(k, list, day) {
    if (!day) return "";
    const today = `<b>${clock(day.minute)}</b> ${this._date === this._today ? "today" : "on this day"}`;
    if (day.left_out) {
      const next = this._currentTimeline[list].find((item) => item.id === day.left_out);
      return `Left out ${this._date === this._today ? "today" : "on this day"}: it would be at <b>${clock(day.minute)}</b>, and “${esc(next ? this._nameOf(next, list) : "")}” comes first`;
    }
    if (day.held) {
      const limit = day.held === "earliest" ? "not earlier than" : "not later than";
      return `${today}, because of “${limit} ${clock(k.anchor[day.held])}”. Without it: ${clock(day.natural)}`;
    }
    return k.anchor.type === "clock" ? "" : today;
  }

  _limits(field, a) {
    if (a.type === "clock") return "";
    const time = (key, label) =>
      `<span class="keep">${label} <input type="time" data-f="${field}:${key}" aria-label="${label}" value="${a[key] === null ? "" : clock(a[key])}">${
        a[key] === null ? "" : `<button class="icon small" data-act="no-limit" data-field="${field}" data-key="${key}" aria-label="Remove this limit">×</button>`
      }</span>`;
    return `<div class="setting"><span class="label">${field === "end" ? "Limits of the end" : "Limits"}</span><div class="fields">${time("earliest", "Not earlier than")}${time("latest", "Not later than")}</div></div>
      ${
        a.type === "sun"
          ? `<div class="setting"><span class="label">Moves with the seasons</span><div class="fields"><span class="keep"><input type="number" min="0" max="100" step="5" data-f="${field}:follow" aria-label="Percentage" value="${a.follow}"> % <span class="muted">0 is the same time all year</span></span></div></div>`
          : ""
      }`;
  }

  /** The point before one, which can be the last one of the day before. */
  _previous(list, k) {
    const items = this._currentTimeline[list];
    return items.length > 1 ? items.at(items.indexOf(k) - 1) : null;
  }

  /** The value of a point: its own, or going on from the point before it. */
  _valueRow(list, k, day) {
    const previous = this._previous(list, k);
    const own = k.value !== null;
    const shown = day && this._number(day.value);
    const choice = previous
      ? `<select data-f="own" aria-label="Which value">${options({ own: "Own value", same: `Goes on from “${this._nameOf(previous, list)}”` }, own ? "own" : "same")}</select>`
      : "";
    if (own) return choice + this._control("all", LISTS[list], k.value, list);
    return `${choice}<span class="muted" data-shown>${shown === null || shown === undefined ? "" : `${Math.round(shown)} ${TRACKS[list].unit}`}</span>`;
  }

  _control(key, name, value, list) {
    const id = esc(key);
    if (list === "brightness") {
      return `<input type="range" min="1" max="100" data-f="slide:${id}" aria-label="${esc(name)}" value="${value}">
        <span class="keep"><input type="number" min="1" max="100" step="1" data-f="value:${id}" aria-label="${esc(name)}" value="${round1(value)}"> %</span>`;
    }
    const { kelvin } = value;
    return `<span class="seg">
        <button data-act="color" data-light="${id}" data-kind="kelvin" class="${kelvin ? "on" : ""}">White</button>
        <button data-act="color" data-light="${id}" data-kind="rgb" class="${kelvin ? "" : "on"}">Color</button></span>
      ${
        kelvin
          ? `<input class="temp" type="range" min="1000" max="6500" step="50" data-f="slide:${id}" aria-label="${esc(name)}" value="${kelvin}">
             <span class="keep"><input type="number" min="1000" max="10000" step="50" data-f="value:${id}" aria-label="${esc(name)}" value="${kelvin}"> K</span>`
          : `<input type="color" data-f="rgb:${id}" aria-label="${esc(name)}" value="${toHex(value.rgb)}">`
      }`;
  }

  _ownValues(list, k) {
    const { lights } = this._profile;
    if (lights.length < 2) return "";
    const own = Object.keys(k.lights).length;
    return `<details data-open="lights" ${this._opened.lights ? "open" : ""}><summary>Different per light${own ? ` (${own})` : ""}</summary>${lights
      .map(
        (id) => `<div class="setting"><label class="label"><input type="checkbox" data-own="${esc(id)}" ${id in k.lights ? "checked" : ""}>${esc(this._lightName(id))}</label>
          ${id in k.lights ? `<div class="fields">${this._control(id, this._lightName(id), k.lights[id], list)}</div>` : ""}</div>`,
      )
      .join("")}</details>`;
  }

  /** The name of a scene in Home Assistant. */
  _sceneName(id) {
    return this._hass.states[id]?.attributes.friendly_name || id;
  }

  _sceneOptions(current) {
    const ids = Object.keys(this._hass.states).filter((id) => /^(scene|script)\./.test(id));
    if (!ids.includes(current)) ids.push(current);
    const group = (domain, label) => {
      const items = ids
        .filter((id) => id.startsWith(`${domain}.`))
        .map((id) => [this._sceneName(id), id])
        .sort((a, b) => a[0].localeCompare(b[0]));
      if (!items.length) return "";
      return `<optgroup label="${label}">${items
        .map(([name, id]) => `<option value="${esc(id)}" ${id === current ? "selected" : ""}>${esc(name)}</option>`)
        .join("")}</optgroup>`;
    };
    return group("scene", "Scenes") + group("script", "Scripts");
  }

  // --- Times of points

  /** Where a point is on the shown day. */
  _dayOf(list, id) {
    return this._evaluated[this._entry]?.points[list].find((p) => p.id === id);
  }

  /** Whether a time is in the end based on a point. */
  _dependsOn(anchor, list, id, idList) {
    if (!anchor || anchor.type === "clock" || anchor.type === "sun") return false;
    const others = anchor.type === "point" ? [[anchor.track, anchor.id]] : anchor.points.map((p) => [list, p]);
    return others.some(([l, i]) => {
      if (l === idList && i === id) return true;
      const other = this._currentTimeline[l].find((k) => k.id === i);
      return other ? this._dependsOn(other.anchor, l, id, idList) : false;
    });
  }

  /** The points that the selected one can be based on. */
  _targets() {
    const { list: ownList, id } = this._active;
    return Object.keys(LISTS).flatMap((list) =>
      this._currentTimeline[list]
        .filter((k) => !(list === ownList && k.id === id) && !this._dependsOn(k.anchor, list, id, ownList))
        .map((k) => ({
          list,
          id: k.id,
          minute: this._dayOf(list, k.id)?.minute ?? 720,
          label: `${list === ownList ? "" : `${LISTS[list]}: `}${this._nameOf(k, list)}`,
        })),
    );
  }

  /** Base a time on something else; it stays where it is today. */
  _setBase(field, kind) {
    const { list, id } = this._active;
    const k = this._currentItem;
    const day = this._evaluated[this._entry];
    const at = this._dayOf(list, id);
    const minute = (field === "end" ? (at?.end ?? 480) : (at?.minute ?? 720)) % 1440;
    const limits = { earliest: null, latest: null };
    let anchor;
    if (kind === "next") {
      anchor = null;
    } else if (kind === "clock") {
      anchor = { type: "clock", minute: Math.round(minute) % 1440 };
    } else if (kind === "point") {
      const targets = this._targets();
      if (!targets.length) return this._toast("There is no other point yet.");
      const near = targets.reduce((a, b) => (Math.abs(b.minute - minute) < Math.abs(a.minute - minute) ? b : a));
      anchor = { type: "point", track: near.list, id: near.id, offset: Math.round(minute - near.minute), ...limits };
    } else if (kind === "between") {
      const items = this._currentTimeline[list].filter((o) => o.id !== id && !this._dependsOn(o.anchor, list, id, list));
      if (items.length < 2) return this._toast("This needs two other points.");
      const next = items.findIndex((o) => (this._dayOf(list, o.id)?.minute ?? 0) > minute);
      const second = Math.max(1, next < 0 ? items.length - 1 : next);
      const points = [items[second - 1].id, items[second].id];
      anchor = { type: "between", points, percent: 50, offset: 0, ...limits };
    } else {
      const event = day?.sun[kind];
      const offset = event === undefined ? 0 : clamp(Math.round(minute - event), -1080, 1080);
      anchor = { type: "sun", event: kind, elevation: kind === "rising" || kind === "setting" ? 5 : 0, follow: 100, offset, ...limits };
    }
    this._remember();
    if (field === "anchor" && list !== "scenes") this._plain(list, id);
    k[field] = anchor;
    this._sides = {};
    if (field === "anchor" && kind === "between") this._sorting = this._active;
    this._render();
    return undefined;
  }

  /** Move a point to a minute of the shown day, whatever it is based on. */
  _moveTo(a, day, target) {
    const minute = Math.round(target);
    if (a.type === "clock") {
      a.minute = ((minute % 1440) + 1440) % 1440;
      return;
    }
    if (a.type === "between" && !day.held && day.between) {
      const [from, to] = day.between;
      const percent = Math.round(((minute - a.offset - from) / (to - from)) * 1000) / 10;
      if (to > from && percent >= 0 && percent <= 100) {
        a.percent = percent;
        return;
      }
    }
    // A limit that holds the point moves along, so that a point always moves.
    if (day.held === "earliest") {
      if (minute < day.natural) a.offset = clamp(Math.round(a.offset + minute - day.natural), -1080, 1080);
      a.earliest = Math.max(0, minute);
    } else if (day.held === "latest") {
      if (minute > day.natural) a.offset = clamp(Math.round(a.offset + minute - day.natural), -1080, 1080);
      a.latest = Math.max(0, minute);
    } else {
      a.offset = clamp(Math.round(a.offset + minute - day.natural), -1080, 1080);
    }
    if (a.earliest !== null && day.held !== "earliest" && minute < a.earliest) a.earliest = Math.max(0, minute);
    if (a.latest !== null && day.held !== "latest" && minute > a.latest) a.latest = minute;
    if (a.earliest !== null && a.latest !== null && a.earliest > a.latest) {
      if (day.held === "earliest") a.latest = a.earliest;
      else a.earliest = a.latest;
    }
  }

  /** Move a point, or one of the moments of a scene. */
  _movePoint(k, { list, field, start, day }, minute) {
    if (field === "full") {
      k.transition = clamp(Math.round(minute - start), 0, 100);
      return;
    }
    if (list !== "scenes") this._plain(list, k.id);
    this._moveTo(k[field], day, minute);
  }

  /** How far a point can go on the shown day, and what is there. */
  _room(list, id, point) {
    const now = point.minute;
    if (point.field === "full") return { low: point.start, high: point.start + 100 };
    const room = { low: Math.min(0, now), high: Math.max(LAST, now) };
    if (list === "scenes") return room;
    const timeline = this._currentTimeline[list];
    // What is based on this point moves along.
    const items = this._evaluated[this._entry].points[list]
      .map((p) => ({ ...p, k: timeline.find((k) => k.id === p.id) }))
      .filter((p) => p.id === id || (p.k && !p.left_out && !this._dependsOn(p.k.anchor, list, id, list)));
    const index = items.findIndex((p) => p.id === id);
    const before = items[index - 1];
    const after = items[index + 1];
    if (before) Object.assign(room, { low: Math.min(now, Math.ceil(before.minute) + 1), before: this._nameOf(before.k, list) });
    if (after) Object.assign(room, { high: Math.max(now, Math.floor(after.minute) - 1), after: this._nameOf(after.k, list) });
    return room;
  }

  /** Adaptive Lighting's own line only fits between its own moments. When the time of
   * a point changes, the lines next to it, and next to what is based on it, get the
   * plain shape that looks most like it. */
  _plain(list, id) {
    const day = this._evaluated[this._entry];
    for (const track of Object.keys(TRACKS)) {
      const items = this._currentTimeline[track];
      const shown = (k) => day?.points[track].find((p) => p.id === k.id)?.value;
      const moved = (k) => (track === list && k.id === id) || this._dependsOn(k.anchor, track, id, list);
      items.forEach((k, i) => {
        const previous = items.at(i - 1);
        if (k.line.shape !== "adaptive" || !(moved(k) || moved(previous))) return;
        k.line.shape = k.line.plain;
        // Where that line was not level, its start needs a value of its own.
        const [value, before] = [shown(k), previous.value ?? shown(previous)];
        if (k.value !== null || value === undefined || before === undefined) return;
        const [a, b] = [this._number(value), this._number(before)];
        if (a === null || b === null ? !same(value, before) : Math.abs(a - b) > DIFFERENT[track]) k.value = clone(value);
      });
    }
  }

  /** The same for a point of another room. */
  _plainIn({ entry, timeline, list, id }) {
    const shown = [this._entry, this._timeline];
    [this._entry, this._timeline] = [entry, timeline];
    this._plain(list, id);
    [this._entry, this._timeline] = shown;
  }

  /** Points based on a point that goes away keep their time of today. */
  _release(list, id) {
    const timeline = this._currentTimeline;
    for (const [l, items] of Object.entries({ brightness: timeline.brightness, color: timeline.color, scenes: timeline.scenes })) {
      for (const k of items) {
        for (const field of ["anchor", "end"]) {
          const a = k[field];
          if (!a || !this._dependsOn({ ...a }, l, id, list)) continue;
          const direct = a.type === "point" ? a.track === list && a.id === id : l === list && a.points?.includes(id);
          if (!direct) continue;
          const day = this._dayOf(l, k.id);
          k[field] = { type: "clock", minute: Math.round((field === "end" ? day?.end : day?.minute) ?? 720) % 1440 };
        }
      }
    }
  }

  _lightName(id) {
    return this._hass.states[id]?.attributes.friendly_name || id;
  }

  /** What the lights do now: paused, sleep mode or manual control. */
  _renderStatus() {
    for (const element of this.shadowRoot.querySelectorAll("[data-status]")) {
      const p = this._profiles.find((item) => item.entry_id === element.dataset.status);
      const state = this._hass.states[p.switch];
      const parts = [];
      if (state?.state === "off") parts.push('<span class="muted">Adaptive Lighting is off for these lights.</span>');
      if (this._hass.states[p.sleep_switch]?.state === "on") {
        parts.push('<span class="muted">Sleep mode is on; it goes before the timeline.</span>');
      }
      for (const light of state?.attributes.manual_control || []) {
        const left = state.attributes.autoreset_time_remaining?.[light];
        const until = left ? `, back in ${left > 5400 ? `${Math.round(left / 3600)} h` : `${Math.ceil(left / 60)} min`}` : "";
        parts.push(
          `<span class="chip">${esc(this._lightName(light))}: set by hand${until}
           <button data-act="release" data-entry="${esc(p.entry_id)}" data-light="${esc(light)}">Release</button></span>`,
        );
      }
      element.innerHTML = parts.join(" ");
      element.style.display = parts.length ? "" : "none";
    }
  }

  // --- Charts

  _nowMinute() {
    if (this._date !== this._today) return null;
    const parts = new Intl.DateTimeFormat("en-GB", {
      timeZone: this._timeZone,
      hour: "2-digit",
      minute: "2-digit",
      hourCycle: "h23",
    }).format(new Date());
    return parseClock(parts);
  }

  _drawCharts() {
    for (const element of this.shadowRoot.querySelectorAll("[data-chart]")) this._drawChart(element.dataset.chart);
  }

  _drawChart(entryId) {
    const element = this.shadowRoot.querySelector(`[data-chart="${CSS.escape(entryId)}"]`);
    const day = this._evaluated[entryId];
    const timeline = day && this._drafts[entryId]?.timelines.find((t) => t.id === day.timeline);
    if (!element || !timeline) return;
    const focused = this.shadowRoot.activeElement?.dataset.h;
    const width = element.clientWidth || 600;
    const big = entryId === this._entry;
    const chart = big ? this._bigChart(day, timeline, width) : this._strip(entryId, day, timeline, width);
    // The browser ends a touch when the pressed element goes, so that one stays, unseen.
    const pressed = element.querySelector("svg.pressed");
    if (pressed) {
      for (const child of [...element.children]) if (child !== pressed) child.remove();
      element.insertAdjacentHTML("afterbegin", chart);
    } else {
      element.innerHTML = chart;
    }
    if (big && this._drag) this._placeDrag();
    if (focused) element.querySelector(`[data-h="${CSS.escape(focused)}"]`)?.focus({ preventScroll: true });
  }

  /** The day of a room in one bar, for the whole house. */
  _strip(entryId, day, timeline, width) {
    const height = 40;
    const x = (minute) => 8 + (clamp(minute, 0, 1440) / 1440) * (width - 16);
    const { samples } = day;
    const clip = esc(`clip-${entryId}`);
    const out = [
      `<clipPath id="${clip}"><rect x="8" y="2" width="${width - 16}" height="36" rx="8"/></clipPath>
       <rect x="8" y="2" width="${width - 16}" height="36" rx="8" fill="#26221d"/><g shape-rendering="crispEdges" clip-path="url(#${clip})">`,
    ];
    samples.forEach((a, i) => {
      const end = samples[i + 1]?.minute ?? 1440;
      const opacity = a.scene ? 0.55 : 0.15 + (0.85 * a.brightness) / 100;
      out.push(
        `<rect x="${x(a.minute)}" y="2" width="${x(end) - x(a.minute)}" height="36" fill="${css(a.scene ? a.scene_rgb : a.rgb)}" fill-opacity="${opacity}"/>`,
      );
    });
    out.push("</g>");
    const now = this._nowMinute();
    if (now !== null) out.push(`<line class="now" x1="${x(now)}" x2="${x(now)}" y1="2" y2="38"/>`);
    for (const list of Object.keys(LISTS)) {
      for (const { id, minute, left_out: leftOut } of day.points[list]) {
        const k = timeline[list].find((item) => item.id === id);
        if (!k || leftOut) continue;
        const cy = { brightness: 11, color: 29, scenes: 20 }[list];
        const at = this._sampleAt(samples, minute + 1);
        const fill = css(at.scene && list === "scenes" ? at.scene_rgb : at.rgb);
        const label = `${LISTS[list]}: ${this._nameOf(k, list)}, ${clock(minute)}`;
        out.push(`<g class="handle" tabindex="0" role="button" aria-label="${esc(label)}" data-h="${esc(`${entryId}/${list}/${id}`)}" data-entry="${esc(entryId)}" data-list="${list}" data-id="${esc(id)}" transform="translate(${x(minute)},${cy})"><title>${esc(label)}</title>
          <circle r="10" fill="transparent" style="stroke:none"/>
          ${same(this._group, { entry: entryId, timeline: timeline.id, list, id }) ? '<circle class="ring" r="9"/>' : ""}
          ${list === "scenes" ? `<rect x="-6" y="-6" width="12" height="12" rx="3" fill="${fill}" style="stroke:#555"/>` : `<circle r="5.5" fill="${fill}" style="stroke:#555"/>`}</g>`);
      }
    }
    return `<svg viewBox="0 0 ${width} ${height}" height="${height}">${out.join("")}</svg>`;
  }

  _sampleAt(samples, minute) {
    return samples.findLast((s) => s.minute <= minute) || samples[0];
  }

  /** The brightness, the temperature and the scenes, with one time axis. */
  _bigChart(day, timeline, width) {
    const wide = width >= 700;
    const left = 46;
    const right = 14;
    const tall = wide ? 190 : 160;
    const top = 44;
    const second = top + tall + 40;
    const lane = second + tall + 34;
    const laneHeight = 44;
    const height = lane + laneHeight + 26;
    const { samples } = day;
    const highest = Math.max(
      6500,
      ...samples.map((s) => s.kelvin ?? 0),
      ...timeline.color.map((k) => k.value?.kelvin ?? 0),
    );
    const scale = (this._scale = {
      left,
      right,
      width,
      middle: top + tall + 16,
      end: lane - 20,
      brightness: { top, bottom: top + tall, low: 0, high: 100 },
      color: { top: second, bottom: second + tall, low: 1000, high: highest },
      scenes: { top: lane, bottom: lane + laneHeight },
    });
    const x = (minute) => left + (clamp(minute, 0, 1440) / 1440) * (width - left - right);
    const out = [];
    for (const [event, symbol] of [["sunrise", "☀↑"], ["sunset", "☀↓"]]) {
      const at = x(day.sun[event]);
      out.push(`<text x="${at}" y="12" text-anchor="middle">${symbol} ${clock(day.sun[event])}</text>
        <line class="tick" x1="${at}" x2="${at}" y1="18" y2="${lane + laneHeight}"/>`);
    }
    // The parts of the day in which a scene has the lights.
    const areas = [];
    for (let i = 0; i < samples.length; i += 1) {
      const { scene, minute, scene_rgb: rgb } = samples[i];
      if (!scene) continue;
      while (samples[i + 1]?.scene === scene) i += 1;
      areas.push({ scene, rgb, x1: x(minute), x2: x(samples[i + 1]?.minute ?? 1440) });
    }
    const step = width < 600 ? 6 : 3;
    for (const track of Object.keys(TRACKS)) {
      const pane = scale[track];
      out.push(`<text class="title" x="${left}" y="${pane.top - 14}">${LISTS[track]}</text>`);
      const lines = track === "brightness" ? [0, 25, 50, 75, 100] : [2000, 3000, 4000, 5000, 6000].concat(highest > 7000 ? [8000] : []);
      for (const value of lines) {
        const at = this._y(track, value);
        out.push(`<line class="grid" x1="${left}" x2="${width - right}" y1="${at}" y2="${at}"/>
          <text x="${left - 6}" y="${at + 4}" text-anchor="end">${value}${TRACKS[track].unit}</text>`);
      }
      for (let hour = 0; hour <= 24; hour += step) {
        out.push(`<line class="grid" x1="${x(hour * 60)}" x2="${x(hour * 60)}" y1="${pane.top}" y2="${pane.bottom}"/>`);
      }
      // The light itself: one strip per sample in the color it has.
      const strips = [];
      const line = [];
      samples.forEach((a, i) => {
        const b = samples[i + 1] || { ...a, minute: 1440 };
        const [x1, x2] = [x(a.minute), x(b.minute)];
        const shown = (s) => (track === "brightness" ? s.brightness : s.kelvin);
        const from = shown(a);
        if (from === null) {
          // A color has no temperature: it fills the chart.
          strips.push(`<rect x="${x1}" y="${pane.top}" width="${x2 - x1}" height="${tall}" fill="${css(a.rgb)}" fill-opacity=".85"/>`);
          return;
        }
        const [y1, y2] = [this._y(track, from), this._y(track, shown(b) ?? from)];
        strips.push(`<polygon points="${x1},${pane.bottom} ${x1},${y1} ${x2},${y2} ${x2},${pane.bottom}" fill="${css(a.rgb)}" fill-opacity=".85"/>`);
        line.push(`<line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" stroke="var(--primary-text-color)" stroke-opacity=".55" stroke-width="1.5"/>`);
      });
      out.push(`<g shape-rendering="crispEdges">${strips.join("")}</g>`);
      for (const { x1, x2 } of areas) {
        out.push(`<rect x="${x1}" y="${pane.top}" width="${x2 - x1}" height="${tall}" fill="var(--card-background-color)" fill-opacity=".72"/>`);
      }
      out.push(line.join(""));
    }
    out.push(`<text class="title" x="${left}" y="${lane - 8}">Scenes</text>
      <rect x="${left}" y="${lane}" width="${width - left - right}" height="${laneHeight}" rx="6" fill="var(--secondary-background-color)"/>`);
    // How long each scene fades in, from its start or from the evening before.
    const fades = day.points.scenes.flatMap(({ id, minute }) => {
      const k = timeline.scenes.find((item) => item.id === id);
      return k ? [{ x1: x(minute), x2: x(minute + k.transition) }] : [];
    });
    for (const { scene, rgb, x1, x2 } of areas) {
      const name = this._sceneName(scene);
      const full = Math.min(x2, Math.max(x1, ...fades.filter((f) => Math.abs(f.x1 - x1) < 2).map((f) => f.x2)));
      const bottom = lane + laneHeight;
      out.push(`<polygon data-wedge points="${x1},${bottom} ${full},${lane} ${x2},${lane} ${x2},${bottom}" fill="${css(rgb)}" fill-opacity=".55"/>`);
      if (x2 - x1 > name.length * 6.5 + 50) {
        out.push(`<text x="${(x1 + x2) / 2}" y="${lane + 27}" text-anchor="middle" style="fill:var(--primary-text-color)">${esc(name)}</text>`);
      }
    }
    for (let hour = 0; hour <= 24; hour += step) {
      out.push(`<text x="${x(hour * 60)}" y="${height - 8}" text-anchor="middle">${hour}:00</text>`);
    }
    const line = (cls, minute) => `<line class="${cls}" x1="${x(minute)}" x2="${x(minute)}" y1="${top}" y2="${lane + laneHeight}"/>`;
    const now = this._nowMinute();
    if (now !== null) out.push(line("now", now));
    if (this._playing) out.push(line("play", this._playing.minute));
    const points = this._points(day, timeline);
    out.push(this._pointTexts(points, width));
    const front = (p) => (this._isActive(p) ? 1 : 0);
    out.push(points.sort((a, b) => front(a) - front(b)).map((p) => this._handle(p)).join(""));
    return `<svg viewBox="0 0 ${width} ${height}" height="${height}">${out.join("")}</svg>`;
  }

  _y(track, value) {
    const { top, bottom, low, high } = this._scale[track];
    return bottom - (clamp((value - low) / (high - low), 0, 1) * (bottom - top));
  }

  /** Everything in the big chart that can be selected and dragged. */
  _points(day, timeline) {
    const points = [];
    for (const list of Object.keys(LISTS)) {
      for (const at of day.points[list]) {
        const k = timeline[list].find((item) => item.id === at.id);
        if (!k) continue;
        const { minute } = at;
        const base = { list, id: k.id, field: "anchor", minute, start: minute, value: null, name: this._nameOf(k, list) };
        if (list === "scenes") {
          const { scene_rgb: rgb } = this._sampleAt(day.samples, minute + 1);
          points.push({ ...base, day: at, rgb });
          if (minute + k.transition <= 1440) {
            points.push({ ...base, day: at, rgb, field: "full", minute: minute + k.transition, name: `${base.name} fully on` });
          }
          // The end that belongs to the next day is shown at its time of the day.
          if (k.end && at.end_on) points.push({ ...base, day: at.end_on, field: "end", minute: at.end_on.minute, name: `End of ${base.name}` });
          continue;
        }
        if (at.left_out && !this._isActive({ list, id: k.id })) continue;
        const value = k.lights[this._light] ?? k.value ?? at.value;
        points.push({
          ...base,
          day: at,
          out: Boolean(at.left_out),
          value: list === "brightness" ? value : (value.kelvin ?? null),
          rgb: value.rgb ?? (list === "color" ? this._white(day, value.kelvin) : null),
        });
      }
    }
    return points;
  }

  /** What a temperature looks like: the color of the nearest one in the chart. */
  _white({ samples }, kelvin) {
    let best = null;
    for (const s of samples) {
      if (s.kelvin && (!best || Math.abs(s.kelvin - kelvin) < Math.abs(best.kelvin - kelvin))) best = s;
    }
    return best?.rgb;
  }

  _key({ list, id, field = "anchor" }) {
    return `${list}/${id}/${field === "anchor" ? "" : field}`;
  }

  _isActive({ list, id }) {
    return this._active?.id === id && this._active.list === list;
  }

  _pointOf(key) {
    const day = this._evaluated[this._entry];
    if (!day || !this._currentTimeline || day.timeline !== this._timeline) return undefined;
    return this._points(day, this._currentTimeline).find((p) => this._key(p) === key);
  }

  /** Where a point is in the chart. */
  _place({ list, minute, value, field }) {
    const { left, right, width } = this._scale;
    const pane = this._scale[list];
    const x = left + (clamp(minute, 0, 1440) / 1440) * (width - left - right);
    // The end of the fade is at the top of its slope, apart from the start.
    if (list === "scenes") return [x, field === "full" ? pane.top : pane.bottom - 14];
    return [x, value === null ? pane.top + 14 : this._y(list, value)];
  }

  _valueText({ list, value }) {
    return value === null || list === "scenes" ? "" : `${Math.round(value)} ${TRACKS[list].unit}`;
  }

  _handle(p) {
    const [cx, cy] = this._place(p);
    const key = esc(this._key(p));
    const selected = this._isActive(p);
    const scene = p.list === "scenes";
    const full = p.field === "full";
    const text = [p.name, clock(p.minute), this._valueText(p), p.out && "left out on this day"].filter(Boolean).join(", ");
    const arrow = (turn) => `<path class="arrow" transform="rotate(${turn})" d="M15,-5l7,5l-7,5z"/>`;
    let shape = `<circle r="9" fill="${p.rgb ? css(p.rgb) : "#ffd27a"}" style="stroke:#555"/>`;
    if (full) shape = `<circle r="6" fill="${css(p.rgb)}" style="stroke:#555"/>`;
    else if (scene) {
      const half = p.field === "end" ? 4 : 9;
      shape = `<rect class="knob" x="${-half}" y="-11" width="${2 * half}" height="22" rx="3" fill="${css(p.rgb)}" style="stroke:#555"/>`;
    }
    return `
      <g class="handle h ${scene ? "" : "v"} ${selected ? "selected" : ""} ${p.out ? "out" : ""}" tabindex="0" role="button" aria-label="${esc(text)}" aria-pressed="${selected}"
        data-h="${key}" data-list="${p.list}" data-id="${esc(p.id)}" transform="translate(${cx},${cy})">
        <title>${esc(text)}</title><circle r="${full ? 11 : 20}" fill="transparent" style="stroke:none"/>
        ${selected && !full ? `<circle class="ring" r="13"/>${arrow(0)}${arrow(180)}${scene || p.value === null ? "" : arrow(90) + arrow(270)}` : ""}
        ${shape}</g>`;
  }

  /** The names of the points next to them, as far as there is room. */
  _pointTexts(points, width) {
    const taken = [];
    const free = (box) => taken.every((t) => box[2] < t[0] || box[0] > t[2] || box[3] < t[1] || box[1] > t[3]);
    const spots = points
      .filter((p) => p.list !== "scenes")
      .map((p) => ({ p, at: this._place(p) }));
    for (const { at: [x, y] } of spots) taken.push([x - 9, y - 9, x + 9, y + 9]);
    return spots
      .sort((a, b) => (this._isActive(b.p) ? 1 : 0) - (this._isActive(a.p) ? 1 : 0) || a.at[0] - b.at[0])
      .map(({ p, at: [cx, cy] }) => {
        const text = width >= 700 && !p.name.includes(":") ? `${p.name} ${clock(p.minute)}` : p.name;
        const half = text.length * 3 + 4;
        const x = clamp(cx, half, width - half);
        const away = this._isActive(p) ? 27 : 15;
        for (const y of [cy - away, cy + away + 8]) {
          const box = [x - half, y - 10, x + half, y + 3];
          if (y > this._scale[p.list].bottom - 2 || !free(box)) continue;
          taken.push(box);
          return `<text class="name ${p.out ? "out" : ""}" data-n="${esc(this._key(p))}" x="${x}" y="${y}" text-anchor="middle">${esc(text)}</text>`;
        }
        return "";
      })
      .join("");
  }

  /** Put what is dragged where the pointer has it. */
  _placeDrag() {
    const drag = this._drag;
    const svg = this.shadowRoot.querySelector(`[data-chart="${CSS.escape(this._entry)}"] svg`);
    if (!drag || !svg) return;
    const key = CSS.escape(drag.key);
    const [cx, cy] = this._place(drag);
    svg.querySelector(`[data-h="${key}"]`)?.setAttribute("transform", `translate(${cx},${cy})`);
    svg.querySelector(`[data-n="${key}"]`)?.remove();
    let bubble = svg.querySelector(".bubble");
    if (drag.dropped) {
      bubble?.remove();
      return;
    }
    if (!bubble) {
      bubble = document.createElementNS(svg.namespaceURI, "g");
      bubble.setAttribute("class", "bubble");
      bubble.innerHTML = '<rect y="-19" height="26" rx="6"/><text text-anchor="middle"></text>';
      svg.append(bubble);
    }
    const text = [clock(drag.minute), this._valueText(drag), drag.hint].filter(Boolean).join("  ·  ");
    const half = text.length * 3.7 + 10;
    bubble.lastChild.textContent = text;
    bubble.firstChild.setAttribute("x", -half);
    bubble.firstChild.setAttribute("width", 2 * half);
    const above = cy > 60 ? cy - 34 : cy + 46;
    bubble.setAttribute("transform", `translate(${clamp(cx, half, this._scale.width - half)},${above})`);
  }

  _setShownValue(k, list, value) {
    const stored = list === "brightness" ? value : { kelvin: value };
    if (this._light in k.lights) k.lights[this._light] = stored;
    else k.value = stored;
  }

  /** The points that another one comes before on this day. */
  _leftOut() {
    const day = this._evaluated[this._entry];
    const items = Object.keys(TRACKS).flatMap((list) =>
      (day?.points[list] || [])
        .filter((p) => p.left_out)
        .map((p) => ({ list, k: this._currentTimeline[list].find((k) => k.id === p.id) }))
        .filter(({ k }) => k),
    );
    if (!items.length) return "";
    const buttons = items.map(
      ({ list, k }) => `<button class="${this._isActive({ list, id: k.id }) ? "on" : ""}" data-act="select" data-list="${list}" data-id="${esc(k.id)}">${LISTS[list]}: ${esc(this._nameOf(k, list))}</button>`,
    );
    return `<span class="muted">Not used ${this._date === this._today ? "today" : "on this day"}</span>${buttons.join("")}`;
  }

  /** The texts that depend on the calculation. */
  _drawTimes() {
    const root = this.shadowRoot;
    const k = this._currentItem;
    const time = root.querySelector("[data-time]");
    if (time && k) time.innerHTML = this._timeInfo(k, this._active.list, this._dayOf(this._active.list, k.id));
    const unused = root.querySelector("[data-left-out]");
    if (unused) unused.innerHTML = this._leftOut();
    const problem = root.querySelector("[data-problem]");
    if (problem) problem.innerHTML = this._problem ? `<p class="warn">${esc(this._problem)}</p>` : "";
  }

  // --- Changes

  /** Apply a change to the selected point without rebuilding the controls. */
  _edit(change, key) {
    this._remember(key);
    change(this._currentItem);
    this._updateHeader();
    this._evaluate(this._entry);
  }

  /** Put a point where its time says, after that was chosen in the form. */
  _sort(day) {
    const { list, id } = this._sorting;
    this._sorting = null;
    const items = this._currentTimeline?.[list];
    const own = day.points[list].find((p) => p.id === id);
    if (list === "scenes" || !own || !items) return false;
    const others = day.points[list].filter((p) => p.id !== id);
    const before = others.filter((p) => p.minute <= own.minute).map((p) => p.id);
    const sorted = [
      ...before.map((i) => items.find((k) => k.id === i)),
      items.find((k) => k.id === id),
      ...others.filter((p) => !before.includes(p.id)).map((p) => items.find((k) => k.id === p.id)),
    ].filter(Boolean);
    if (sorted.length !== items.length || same(sorted, items)) return false;
    this._currentTimeline[list] = sorted;
    this._plain(list, id);
    return true;
  }

  /** Without this point, another one still needs a value of its own. */
  _ownValue(list, id) {
    const others = this._currentTimeline[list].filter((k) => k.id !== id);
    if (others.some((k) => k.value !== null)) return;
    const k = this._currentTimeline[list].find((item) => item.id === id);
    others[0].value = clone(k.value ?? this._dayOf(list, id).value);
  }

  _firstScene() {
    const scenes = Object.keys(this._hass.states).filter((id) => id.startsWith("scene.")).sort();
    // Preferably one with these lights, or the members of a light group.
    const lights = this._profile.lights.flatMap((id) => {
      const { entity_id: members, group_entities: device } = this._hass.states[id]?.attributes || {};
      return [id, ...(members || []), ...(device || [])];
    });
    return scenes.find((id) => this._hass.states[id].attributes.entity_id?.some((e) => lights.includes(e))) || scenes[0];
  }

  _add(list, minute) {
    const day = this._evaluated[this._entry];
    if (!day) return;
    const at = clamp(Math.round(minute / 5) * 5, 0, LAST);
    const k = { id: newId(), name: "", anchor: { type: "clock", minute: at }, auto_on: false };
    const items = this._currentTimeline[list];
    if (list === "scenes") {
      const scene = this._firstScene();
      if (!scene) {
        this._toast("There are no scenes in Home Assistant yet.");
        return;
      }
      this._remember();
      items.push({ ...k, end: null, entity_id: scene, transition: 5 });
    } else {
      this._remember();
      const now = this._sampleAt(day.samples, at);
      const value = list === "brightness" ? Math.round(now.brightness) : now.kelvin ? { kelvin: now.kelvin } : { rgb: now.rgb };
      const next = day.points[list].findIndex((p) => p.minute > at && !p.left_out);
      const index = next < 0 ? items.length : next;
      // The line stays what it was, until the point is moved.
      const line = clone(items[index % items.length].line);
      if (line.shape !== "adaptive") line.shape = "linear";
      items.splice(index, 0, { ...k, value, lights: {}, line });
    }
    this._select(list, k.id);
    this._render();
  }

  _addTimeline() {
    const draft = this._draft;
    const names = draft.timelines.map((t) => t.name);
    let name = names.includes("Weekend") ? "Timeline" : "Weekend";
    for (let i = 2; names.includes(name); i += 1) name = `Timeline ${i}`;
    this._remember();
    const timeline = { ...clone(this._currentTimeline), id: newId(), name, days: [] };
    // The weekend is what people usually want to be different.
    for (const day of [5, 6]) {
      if (name !== "Weekend") break;
      const owner = draft.timelines.find((t) => t.days.includes(day));
      if (owner.days.length > 1) {
        owner.days = owner.days.filter((d) => d !== day);
        timeline.days.push(day);
      }
    }
    draft.timelines.push(timeline);
    this._timeline = timeline.id;
    this._render();
  }

  async _deleteTimeline() {
    const timeline = this._currentTimeline;
    const last = this._draft.timelines.length === 1;
    const question = last
      ? "Delete this timeline? The lights then use their Adaptive Lighting settings again."
      : `Delete “${timeline.name}”? Its days go to “${this._draft.timelines.find((t) => t !== timeline).name}”.`;
    if (!(await this._confirm(question, "Delete"))) return;
    this._remember();
    if (last) {
      this._drafts[this._entry] = null;
    } else {
      const draft = this._draft;
      draft.timelines = draft.timelines.filter((t) => t !== timeline);
      draft.timelines[0].days = [...draft.timelines[0].days, ...timeline.days].sort();
      if (draft.selection === timeline.name) draft.selection = AUTOMATIC;
      this._timeline = draft.timelines[0].id;
    }
    this._active = null;
    this._render();
  }

  _toggleDay(day) {
    const timeline = this._currentTimeline;
    if (timeline.days.includes(day)) {
      this._toast("Choose this day in another timeline; every day needs one.");
      return;
    }
    this._remember();
    for (const t of this._draft.timelines) t.days = t.days.filter((d) => d !== day);
    timeline.days = [...timeline.days, day].sort();
    this._render();
  }

  async _import(entryId) {
    try {
      const { profile } = await this._hass.callWS({ type: `${API}import`, entry_id: entryId });
      this._remember();
      this._drafts[entryId] = profile;
      this._open(entryId);
    } catch (err) {
      this._toast(err.message);
    }
  }

  _open(entryId, group = null) {
    this._stopPreview();
    this._entry = entryId;
    this._timeline = this._activeTimeline(entryId)?.id ?? null;
    this._active = this._drag = null;
    if (group) this._select(group.list, group.id);
    this._light = null;
    this._render();
    this.scrollIntoView?.();
  }

  // --- The real lights

  async _startPreview() {
    if (this._preview) return true;
    try {
      const entry = this._entry;
      this._preview = await this._hass.connection.subscribeMessage(
        () => {
          this._preview = null;
          this._stopPreview();
          this._toast("The lights are back to normal: showing stops after 15 minutes.");
        },
        { type: `${API}preview`, entry_id: entry },
      );
      return true;
    } catch (err) {
      this._toast(err.message);
      return false;
    }
  }

  async _stopPreview() {
    const stop = this._preview;
    clearInterval(this._playing?.timer);
    this._preview = this._playing = null;
    if (stop) {
      try {
        await stop();
      } catch {
        // The connection is gone, which also ends it.
      }
      if (this.isConnected && this._profiles) this._render();
    }
  }

  async _showOnLights(minute) {
    if (this._showing) {
      this._showAgain = true;
      return;
    }
    const selected = this._active && this._pointOf(this._key(this._active));
    const at = minute ?? this._playing?.minute ?? selected?.minute ?? this._nowMinute() ?? 720;
    this._showing = true;
    try {
      const { shown } = await this._hass.callWS({
        type: `${API}preview_show`,
        entry_id: this._entry,
        profile: this._draft,
        timeline_id: this._timeline,
        date: this._date,
        minute: clamp(at + 0.2, 0, LAST),
      });
      if (shown === "script" && !this._playing) this._toast("Scripts are not run while showing.");
    } catch (err) {
      this._toast(err.message);
    }
    this._showing = false;
    if (this._showAgain) {
      this._showAgain = false;
      if (this._preview) this._showOnLights();
    }
  }

  async _toggleShow() {
    const wasShowing = this._preview && !this._playing;
    await this._stopPreview();
    if (!wasShowing && (await this._startPreview())) this._render();
  }

  async _togglePlay() {
    const wasPlaying = this._playing;
    await this._stopPreview();
    if (wasPlaying || !(await this._startPreview())) return;
    const playing = { minute: 0 };
    this._playing = playing;
    this._render();
    this._showOnLights();
    playing.timer = setInterval(() => {
      playing.minute += 1440 / PLAY_SECONDS;
      if (playing.minute > LAST) {
        this._stopPreview();
        return;
      }
      this._drawChart(this._entry);
      this._showOnLights();
    }, 1000);
  }

  // --- Events

  _listen() {
    if (this._listening) return;
    this._listening = true;
    const root = this.shadowRoot;
    root.addEventListener("click", (event) => {
      const button = event.target.closest("[data-act]");
      if (button && !button.disabled) this._act(button.dataset.act, button.dataset);
    });
    root.addEventListener("input", (event) => this._input(event.target, false));
    root.addEventListener("change", (event) => this._input(event.target, true));
    root.addEventListener("pointerdown", (event) => this._pointerDown(event));
    root.addEventListener("dblclick", (event) => {
      const chart = event.target.closest(`[data-chart="${CSS.escape(this._entry || "")}"]`);
      if (chart && !event.target.closest(".handle")) {
        const y = event.clientY - chart.getBoundingClientRect().top;
        this._add(y < this._scale.middle ? "brightness" : y < this._scale.end ? "color" : "scenes", this._minuteAt(chart, event));
      }
    });
    root.addEventListener("toggle", (event) => {
      const { open: part } = event.target.dataset;
      if (part && event.target.isConnected) this._opened[part] = event.target.open;
    }, true);
    root.addEventListener("keydown", (event) => this._keyDown(event));
  }

  _minuteAt(chart, event) {
    const { left, right, width } = this._scale;
    const x = event.clientX - chart.getBoundingClientRect().left;
    return clamp(((x - left) / (width - left - right)) * 1440, 0, LAST);
  }

  _act(act, data) {
    const by = Number(data.by);
    const actions = {
      menu: () =>
        this.dispatchEvent(new CustomEvent("hass-toggle-menu", { bubbles: true, composed: true })),
      house: () => {
        this._stopPreview();
        this._entry = this._active = this._drag = null;
        this._render();
      },
      undo: () => this._undo(),
      discard: () => this._discard(),
      save: () => this._save(),
      open: () => this._open(data.entry),
      import: () => this._import(data.entry),
      today: () => this._setDate(this._today),
      date: () => {
        const date = new Date(`${this._date}T12:00:00Z`);
        date.setUTCDate(date.getUTCDate() + Number(data.days));
        this._setDate(date.toISOString().slice(0, 10));
      },
      "start-over": async () => {
        if (!(await this._confirm("Replace all points of this timeline by the Adaptive Lighting settings?", "Replace"))) return;
        const { profile } = await this._hass.callWS({ type: `${API}import`, entry_id: this._entry });
        this._remember();
        const { brightness, color, scenes } = profile.timelines[0];
        Object.assign(this._currentTimeline, { brightness, color, scenes });
        this._active = null;
        this._render();
      },
      timeline: () => {
        this._timeline = data.id;
        this._active = this._drag = null;
        this._render();
      },
      "add-timeline": () => this._addTimeline(),
      "delete-timeline": () => this._deleteTimeline(),
      day: () => this._toggleDay(Number(data.day)),
      select: () => {
        this._select(data.list, data.id);
        this._render();
      },
      show: () => this._toggleShow(),
      play: () => this._togglePlay(),
      add: () => {
        const { list } = data;
        if (list === "scenes") return this._add(list, 1260);
        // Halfway the longest gap, preferably where no scene has the lights.
        const day = this._evaluated[this._entry];
        if (!day) return undefined;
        const minutes = [0, ...day.points[list].map((k) => clamp(k.minute, 0, 1440)), 1440];
        const gaps = minutes.slice(1).map((m, i) => ({
          middle: (m + minutes[i]) / 2,
          size: (m - minutes[i]) / (this._sampleAt(day.samples, (m + minutes[i]) / 2).scene ? 10 : 1),
        }));
        return this._add(list, gaps.reduce((x, y) => (y.size > x.size ? y : x)).middle);
      },
      copy: () => {
        this._remember();
        const { list, id } = this._active;
        const k = this._currentItem;
        const items = this._currentTimeline[list];
        if (list !== "scenes") this._plain(list, id);
        const copy = { ...clone(k), id: newId() };
        if (copy.line) copy.line = { shape: "linear", plain: "linear" };
        const { anchor } = copy;
        if (anchor.type === "clock") anchor.minute = clamp(anchor.minute + 30, 0, LAST);
        else {
          Object.assign(anchor, { earliest: null, latest: null });
          const day = this._dayOf(list, id);
          anchor.offset = clamp(Math.round(anchor.offset + (day ? day.minute - day.natural : 0) + 30), -1080, 1080);
        }
        items.splice(items.indexOf(k) + 1, 0, copy);
        this._select(list, copy.id);
        this._sorting = this._active;
        this._render();
      },
      delete: () => {
        const { list, id } = this._active;
        const timeline = this._currentTimeline;
        if (list !== "scenes" && timeline[list].length === 1) {
          this._toast(`The ${LISTS[list].toLowerCase()} needs at least one point.`);
          return;
        }
        this._remember();
        if (list !== "scenes") {
          this._plain(list, id);
          this._ownValue(list, id);
        }
        this._release(list, id);
        timeline[list] = timeline[list].filter((item) => item.id !== id);
        this._active = null;
        this._render();
      },
      "no-limit": () => {
        this._remember();
        if (data.field === "anchor" && this._active.list !== "scenes") this._plain(this._active.list, this._active.id);
        this._currentItem[data.field][data.key] = null;
        this._sorting = this._active;
        this._render();
      },
      color: () => {
        this._remember();
        const k = this._currentItem;
        const old = data.light === "all" ? k.value : k.lights[data.light];
        const value = data.kind === "kelvin" ? { kelvin: old.kelvin || 2700 } : { rgb: old.rgb || [255, 140, 60] };
        if (data.light === "all") k.value = value;
        else k.lights[data.light] = value;
        this._render();
      },
      release: () => {
        const p = this._profiles.find((item) => item.entry_id === data.entry);
        this._hass
          .callService("adaptive_lighting", "set_manual_control", {
            entity_id: p.switch,
            lights: [data.light],
            manual_control: false,
          })
          .catch((err) => this._toast(err.message));
      },
      shift: () =>
        this._changeTogether((k, day, item) => {
          if (!day) return;
          if (k.line) this._plainIn(item);
          this._moveTo(k.anchor, day, day.minute + by);
        }),
      dim: () =>
        this._changeTogether((k, day) => {
          k.value = clamp((k.value ?? day.value) + by, 1, 100);
          for (const id of Object.keys(k.lights)) k.lights[id] = clamp(k.lights[id] + by, 1, 100);
        }),
      warm: () =>
        this._changeTogether((k, day) => {
          k.value ??= clone(day.value);
          for (const color of [k.value, ...Object.values(k.lights)]) {
            if (color.kelvin) color.kelvin = clamp(color.kelvin + by, 1000, 10000);
          }
        }),
      "edit-group": () => this._open(this._group.entry, this._group),
    };
    actions[act]?.();
  }

  _setDate(date) {
    this._date = date;
    this._render();
  }

  /** Handle a control; `done` when its value is final. */
  _input(target, done) {
    if (target.dataset.together !== undefined) {
      if (!done) return;
      if (target.checked) this._together.add(target.dataset.together);
      else this._together.delete(target.dataset.together);
      return;
    }
    if (target.dataset.own !== undefined) {
      if (!done) return;
      this._remember();
      const k = this._currentItem;
      if (target.checked) k.lights[target.dataset.own] = clone(k.value ?? this._dayOf(this._active.list, k.id).value);
      else delete k.lights[target.dataset.own];
      this._render();
      return;
    }
    const field = target.dataset.f;
    if (!field) return;
    const slider = target.type === "range" || target.type === "color";
    // Other controls wait until typing is finished.
    if (!slider && !done) return;
    if (field === "date") {
      if (target.value) this._setDate(target.value);
    } else if (field === "light") {
      this._light = target.value || null;
      this._render();
    } else if (field === "selection") {
      this._remember();
      this._draft.selection = target.value;
      this._render();
    } else if (field === "timeline-name") {
      this._renameTimeline(target.value.trim());
    } else {
      this._inputItem(target, field, slider);
    }
  }

  _renameTimeline(name) {
    const taken = [AUTOMATIC, SUN_CURVE, ...this._draft.timelines.filter((t) => t !== this._currentTimeline).map((t) => t.name)];
    if (!name || taken.includes(name)) {
      this._toast("Choose another name.");
    } else {
      this._remember();
      if (this._draft.selection === this._currentTimeline.name) this._draft.selection = name;
      this._currentTimeline.name = name;
    }
    this._render();
  }

  /** Handle a control in the form of a point or scene. */
  _inputItem(target, field, slider) {
    const k = this._currentItem;
    const { list } = this._active;
    const [name, key] = [field.slice(0, field.indexOf(":")), field.slice(field.indexOf(":") + 1)];
    if (name === "slide" || name === "value" || name === "rgb") {
      const { low, high } = TRACKS[list];
      const number = Number(target.value);
      if (name !== "rgb" && !number) {
        this._render();
        return;
      }
      const value =
        name === "rgb"
          ? { rgb: fromHex(target.value) }
          : list === "brightness"
            ? clamp(number, low, high)
            : { kelvin: clamp(Math.round(number), low, high) };
      this._edit((item) => {
        if (key === "all") item.value = value;
        else item.lights[key] = value;
      }, field.replace("slide", "value"));
      const shown = value.kelvin ?? value;
      for (const other of ["slide", "value"]) {
        const element = this.shadowRoot.querySelector(`[data-f="${CSS.escape(`${other}:${key}`)}"]`);
        if (element && (element !== target || !slider)) element.value = shown;
      }
      return;
    }
    if (name === "anchor" || name === "end") {
      if (key === "kind") {
        this._setBase(name, target.value);
        return;
      }
      if (key === "side" && !Math.round(k[name].offset)) {
        this._sides[name] = Number(target.value);
        return;
      }
      this._remember();
      if (name === "anchor" && list !== "scenes") this._plain(list, k.id);
      this._setTime(name, k[name], key, target.value);
      if (name === "anchor") this._sorting = this._active;
      this._render();
      return;
    }
    this._remember();
    const number = Number(target.value);
    const fields = {
      name: () => (k.name = target.value.trim()),
      scene: () => (k.entity_id = target.value),
      transition: () => (k.transition = clamp(number || 0, 0, 100)),
      auto_on: () => (k.auto_on = target.checked),
      shape: () => (k.line.shape = target.value),
      own: () => {
        if (target.value === "own") {
          k.value = clone(this._dayOf(list, k.id)?.value ?? this._previous(list, k).value);
        } else if (this._currentTimeline[list].some((o) => o !== k && o.value !== null)) {
          k.value = null;
        } else {
          this._toast("At least one point needs its own value.");
        }
      },
    };
    fields[field]?.();
    this._render();
  }

  /** Handle one of the controls of a time. */
  _setTime(field, a, key, text) {
    const number = Number(text);
    if (key === "minute") {
      a.minute = parseClock(text) ?? a.minute;
    } else if (key === "offset") {
      const side = a.offset ? Math.sign(a.offset) : (this._sides[field] ?? 1);
      a.offset = side * clamp(Math.abs(number) || 0, 0, 1080);
    } else if (key === "side") {
      a.offset = Math.abs(a.offset) * number;
    } else if (key === "target") {
      const [track, ...id] = text.split("/");
      Object.assign(a, { track, id: id.join("/") });
    } else if (key === "percent") {
      a.percent = clamp(number || 0, 0, 100);
    } else if (key === "half0" || key === "half1") {
      const index = Number(key.slice(-1));
      if (a.points[1 - index] === text) a.points.reverse();
      else a.points[index] = text;
    } else if (key === "elevation") {
      a.elevation = clamp(number || 0, -18, 60);
    } else if (key === "follow") {
      a.follow = clamp(number || 0, 0, 100);
    } else {
      let limit = parseClock(text);
      const day = this._dayOf(this._active.list, this._active.id);
      const natural = (field === "end" ? day?.end_on : day)?.natural ?? 720;
      // Shortly after midnight belongs to the evening before.
      if (limit !== null && natural - limit > 720) limit += 1440;
      a[key] = limit;
      if (limit === null || a.earliest === null || a.latest === null) return;
      if (a.earliest > a.latest) a[key === "earliest" ? "latest" : "earliest"] = limit;
    }
  }

  _pointerDown(event) {
    let handle = event.target.closest?.(".handle");
    if (!handle || event.button) return;
    // Points can be close together: take the one that is nearest to the pointer.
    const distance = (h) => {
      const box = h.lastElementChild.getBoundingClientRect();
      return Math.hypot(box.x + box.width / 2 - event.clientX, box.y + box.height / 2 - event.clientY);
    };
    for (const other of handle.parentElement.querySelectorAll(".handle")) {
      if (distance(other) < distance(handle)) handle = other;
    }
    const { list, id } = handle.dataset;
    if (!this._entry) {
      const { entry } = handle.dataset;
      this._group = { entry, timeline: this._activeTimeline(entry).id, list, id };
      this._together.clear();
      this._render();
      return;
    }
    const key = handle.dataset.h;
    const point = this._pointOf(key);
    if (!point) return;
    const wasSelected = this._isActive(point);
    const chart = handle.closest("[data-chart]");
    // On a touch screen a swipe scrolls, unless it starts on the selected point
    // or after holding a point for a moment.
    const touch = event.pointerType === "touch";
    const begin = { x: event.clientX, y: event.clientY, active: !touch || wasSelected };
    const pane = this._scale[list];
    const perMinute = (this._scale.width - this._scale.left - this._scale.right) / 1440;
    const vertical = point.value !== null && list !== "scenes";
    const perUnit = vertical && (pane.bottom - pane.top) / (pane.high - pane.low);
    const track = TRACKS[list];
    const before = clone(this._currentTimeline[list].find((item) => item.id === id));
    const room = this._room(list, id, point);
    let axes = null; // In which directions it moves, once that is clear.
    let frame = 0;
    let last = null;
    const hold = begin.active
      ? null
      : setTimeout(() => {
          begin.active = true;
          navigator.vibrate?.(20);
        }, 250);
    const svg = handle.closest("svg");
    svg.classList.add("pressed");
    // The chart is redrawn while dragging, but the element around it stays.
    try {
      chart.setPointerCapture(event.pointerId);
    } catch {
      // The pointer is already gone.
    }
    const block = (e) => begin.active && e.cancelable && e.preventDefault();

    const update = () => {
      frame = 0;
      const drag = this._drag;
      if (!drag || drag.dropped || !last) return;
      const dx = last.x - begin.x;
      const dy = last.y - begin.y;
      // A drag goes one way, until it clearly goes the other way too.
      const far = 28;
      if (vertical && !(axes.x && axes.y)) {
        if (!axes.x && Math.abs(dx) > far) axes = { ...axes, x: true, fromX: Math.sign(dx) * far };
        if (!axes.y && Math.abs(dy) > far) axes = { ...axes, y: true, fromY: Math.sign(dy) * far };
      }
      const fine = last.shift || point.field === "full" ? 1 : 5;
      let { minute, value } = point;
      let hint = "";
      if (axes.x) {
        const target = Math.round((point.minute + (dx - axes.fromX) / perMinute) / fine) * fine;
        minute = clamp(target, room.low, room.high);
        const stop = target < minute ? room.before : target > minute ? room.after : null;
        if (stop) hint = `Can’t pass “${stop}”`;
      }
      if (axes.y) {
        const step = last.shift && list === "color" ? 10 : track.step;
        value = clamp(Math.round((point.value - (dy - axes.fromY) / perUnit) / step) * step, track.low, Math.min(track.high, pane.high));
      }
      // Start again from how it was, so that nothing adds up.
      const current = this._currentTimeline[list].find((item) => item.id === id);
      Object.assign(current, clone(before));
      if (axes.x) this._movePoint(current, point, minute);
      if (axes.y) this._setShownValue(current, list, value);
      Object.assign(drag, { minute, value, hint });
      this._placeDrag();
      this._evaluate(this._entry);
    };
    const move = (e) => {
      if (e.pointerId !== event.pointerId) return;
      const dx = e.clientX - begin.x;
      const dy = e.clientY - begin.y;
      if (!begin.active) {
        if (Math.hypot(dx, dy) > 10) end();
        return;
      }
      if (!axes) {
        if (Math.hypot(dx, dy) < 5) return;
        const sideways = !vertical || Math.abs(dx) >= Math.abs(dy);
        axes = { x: sideways, y: !sideways, fromX: 0, fromY: 0 };
        this._remember();
        this._select(list, id);
        this._drag = { key, list, field: point.field, minute: point.minute, value: point.value };
        this._drawChart(this._entry);
      }
      last = { x: e.clientX, y: e.clientY, shift: e.shiftKey };
      frame ||= requestAnimationFrame(update);
    };
    const end = (e) => {
      if (e && e.pointerId !== event.pointerId) return;
      clearTimeout(hold);
      if (frame) {
        cancelAnimationFrame(frame);
        update();
      }
      chart.removeEventListener("pointermove", move);
      chart.removeEventListener("pointerup", end);
      chart.removeEventListener("pointercancel", end);
      chart.removeEventListener("touchmove", block);
      event.target.removeEventListener("touchmove", block);
      svg.classList.remove("pressed");
      if (svg.previousElementSibling) svg.remove();
      if (this._drag && axes) {
        const moved = !same(before, this._currentTimeline[list].find((item) => item.id === id));
        if (!moved) this._drafts = kept.drafts = JSON.parse(kept.undo.pop());
        // It stays where it was dropped until the chart is calculated.
        this._drag = moved ? { ...this._drag, dropped: true } : null;
        this._render();
      } else if (e?.type === "pointerup" && !wasSelected) {
        this._select(list, id);
        this._render();
      }
    };
    chart.addEventListener("pointermove", move);
    chart.addEventListener("pointerup", end);
    chart.addEventListener("pointercancel", end);
    chart.addEventListener("touchmove", block, { passive: false });
    // Touch events keep going to the pressed element, also when it is redrawn.
    event.target.addEventListener("touchmove", block, { passive: false });
  }

  _keyDown(event) {
    const target = event.target;
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "z" && !target.matches("input")) {
      event.preventDefault();
      this._undo();
      return;
    }
    const button = target.closest?.("a[data-act]");
    if (button && (event.key === "Enter" || event.key === " ")) {
      event.preventDefault();
      button.click();
      return;
    }
    const handle = target.closest?.(".handle");
    if (!handle) return;
    const { list, id, entry, h: key } = handle.dataset;
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      if (this._entry) this._select(list, id);
      else this._group = { entry, timeline: this._activeTimeline(entry).id, list, id };
      this._render();
      return;
    }
    const [x, y] = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, 1], ArrowDown: [0, -1] }[event.key] || [];
    if (x === undefined || !this._entry) return;
    event.preventDefault();
    const point = this._pointOf(key);
    if (!point || (y && point.value === null) || this._busy[this._entry]) return;
    const room = this._room(list, id, point);
    const minute = clamp(Math.round(point.minute) + x * (event.shiftKey || point.field === "full" ? 1 : 5), room.low, room.high);
    if (x && minute === Math.round(point.minute)) {
      const stop = x < 0 ? room.before : room.after;
      if (stop) this._toast(`Can’t pass “${stop}”.`);
      return;
    }
    this._select(list, id);
    this._remember(`keys:${key}`);
    const k = this._currentItem;
    if (x) {
      this._movePoint(k, point, minute);
    } else {
      const track = TRACKS[list];
      this._setShownValue(k, list, clamp(Math.round(point.value + y * (event.shiftKey ? track.step : track.key)), track.low, track.high));
    }
    this._render();
  }

  _toast(text) {
    this.shadowRoot.querySelector(".toast")?.remove();
    const toast = document.createElement("div");
    toast.className = "toast";
    toast.setAttribute("role", "status");
    toast.textContent = text;
    this.shadowRoot.append(toast);
    setTimeout(() => toast.remove(), 5000);
  }

  _confirm(question, action) {
    const dialog = this.shadowRoot.querySelector("dialog");
    dialog.innerHTML = `<div>${esc(question)}</div><form method="dialog" class="row">
      <button value="">Cancel</button><button class="danger" value="yes">${esc(action)}</button></form>`;
    dialog.returnValue = "";
    dialog.showModal();
    return new Promise((resolve) => {
      dialog.addEventListener("close", () => resolve(dialog.returnValue === "yes"), { once: true });
    });
  }
}

if (!customElements.get("adaptive-lighting-timelines")) {
  customElements.define("adaptive-lighting-timelines", LightTimelines);
}
