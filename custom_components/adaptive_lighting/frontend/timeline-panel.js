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
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const AUTOMATIC = "Automatic";
const SUN_CURVE = "Sun curve";
const EVENTS = {
  dawn: "Dawn",
  sunrise: "Sunrise",
  noon: "Solar noon",
  sunset: "Sunset",
  dusk: "Dusk",
  rising: "Sun rising past a height",
  setting: "Sun setting past a height",
};
const EASINGS = {
  linear: "Even",
  ease_in: "Slow start",
  ease_out: "Slow end",
  ease_in_out: "Slow start and end",
  tanh: "Smooth, like Adaptive Lighting (tanh)",
};
const MODES = {
  default: "Default: full by day, dims after sunset",
  linear: "Linear: dims evenly around sunset",
  tanh: "Smooth (tanh): dims around sunset, slow start and end",
};
const COLOR_MODES = {
  default: "Default: follows the height of the sun",
  linear: "Linear: changes evenly around sunrise and sunset",
  tanh: "Smooth (tanh): around sunrise and sunset, slow start and end",
};
// The moments of a sun curve, in the words of its settings.
const MOMENTS = {
  sunrise: "Sunrise",
  bright: "Full brightness",
  evening: "Evening starts",
  evening_full: "Evening",
  dimming: "Dimming starts",
  sunset: "Sunset of the curve",
  dimmed: "Dimmed",
  scene: "Scene starts",
  noon: "Coolest",
};
// What the times of the moments are relative to; `option` has the minutes.
const MOMENT_TIMES = {
  bright: "after sunrise of the curve",
  dimming: "before sunset of the curve",
  dimmed: "after sunset of the curve",
  scene: "after sunset of the curve",
  evening_full: "after the evening starts",
};
const TRACKS = {
  brightness: { name: "Brightness", unit: "%", low: 1, high: 100, step: 1, key: 5 },
  color: { name: "Temperature", unit: "K", low: 1000, high: 10000, step: 50, key: 100 },
};
const LISTS = ["brightness", "color", "scenes"];
// Settings that a timeline has once, for the sun curves of both tracks.
const SHARED = [
  "sunrise_time", "min_sunrise_time", "max_sunrise_time", "sunrise_offset",
  "sunset_time", "min_sunset_time", "max_sunset_time", "sunset_offset",
  "transition_until_sleep", "transition_until_sleep_after_ramp",
  "sleep_mode_scene", "sleep_mode_scene_transition",
];
// While dragging, the chart is calculated at most once in this time.
const CALCULATE_MS = 150;
const LAST = 1439;
const PLAY_SECONDS = 60;

// Unsaved changes survive leaving the panel (not reloading the page).
const kept = { drafts: null, undo: [] };

const clone = (value) => JSON.parse(JSON.stringify(value));
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const clamp = (value, low, high) => Math.max(low, Math.min(high, value));
const esc = (text) =>
  String(text ?? "").replace(
    /[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c],
  );
const newId = () => Math.random().toString(36).slice(2, 10);
const clock = (minute) => {
  const m = clamp(Math.round(minute), 0, LAST);
  return `${String(Math.floor(m / 60)).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`;
};
const parseClock = (text) => {
  const match = /^(\d{1,2}):(\d{2})/.exec(text || "");
  return match ? clamp(match[1] * 60 + +match[2], 0, LAST) : null;
};
const css = (rgb) => (rgb ? `rgb(${rgb.join(",")})` : "var(--secondary-text-color)");
const toHex = (rgb) => `#${rgb.map((v) => v.toString(16).padStart(2, "0")).join("")}`;
const fromHex = (hex) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));
const isScene = (keyframe) => keyframe.look.type === "scene";
const isCurve = (keyframe) => keyframe.look.type === "sun";
const isValue = (keyframe) => keyframe.look.type === "value";
const signed = (minutes) => `${minutes < 0 ? "−" : "+"}${Math.abs(Math.round(minutes))} min`;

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
.value { width:62px; text-align:right; font-variant-numeric:tabular-nums; }
.warn { color:var(--warning-color); }
.seg { display:inline-flex; border:1px solid var(--divider-color); border-radius:18px; overflow:hidden; }
.seg button { border:0; border-radius:0; }
.day { width:46px; padding:7px 0; }
.columns { display:grid; grid-template-columns:minmax(0,1fr) minmax(0,1fr); gap:12px; align-items:start; }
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
.track { border-top:3px solid var(--primary-color); }
h2 .muted { font-weight:400; }
.point { background:var(--secondary-background-color); border-radius:10px; padding:10px 12px; margin-bottom:10px; }
.handle circle, .handle rect.knob { stroke:var(--card-background-color); stroke-width:2; }
.handle .ring { fill:none; stroke:var(--primary-color); stroke-width:3; }
.now { stroke:var(--error-color); stroke-width:2; }
.play { stroke:var(--primary-color); stroke-width:2; }
.room { display:grid; grid-template-columns:150px 1fr; gap:4px 12px; align-items:center; padding:8px 0;
  border-top:1px solid var(--divider-color); }
.room:first-of-type { border-top:0; }
.room > a { color:inherit; font-weight:500; cursor:pointer; overflow-wrap:anywhere; }
.room .state { grid-column:2; }
.light { border-top:1px solid var(--divider-color); padding:10px 0; }
.lights .light:first-child { border-top:0; }
.setting { display:flex; flex-wrap:wrap; align-items:center; gap:6px 8px; padding:8px 0; border-top:1px solid var(--divider-color); }
.setting > .label { width:120px; }
.setting.changed > .label { color:var(--primary-color); font-weight:500; }
.setting.changed > .label::after { content:" •"; }
.setting label { display:inline-flex; align-items:center; gap:6px; }
.setting select { min-width:0; }
.fields { display:flex; flex-wrap:wrap; align-items:center; gap:6px 12px; flex:1; min-width:210px; }
.keep { display:inline-flex; flex-wrap:wrap; align-items:center; gap:6px; }
.moments { display:flex; flex-wrap:wrap; gap:4px 14px; margin-top:8px; }
.moments b { font-weight:500; color:var(--primary-text-color); font-variant-numeric:tabular-nums; }
details { margin-top:8px; }
details summary { cursor:pointer; padding:12px 0 8px; color:var(--primary-color); border-top:1px solid var(--divider-color); }
.handle path { stroke:var(--card-background-color); stroke-width:1.5; fill:var(--primary-text-color); }
line.tick { stroke:var(--secondary-text-color); stroke-dasharray:2 3; stroke-opacity:.6; }
line.tick.selected { stroke:var(--primary-color); stroke-opacity:1; }
.chip { display:inline-flex; align-items:center; gap:6px; border-radius:14px; padding:3px 4px 3px 12px;
  background:var(--secondary-background-color); }
.chip button { min-height:28px; padding:2px 10px; }
.toast { position:fixed; left:50%; bottom:24px; transform:translateX(-50%); max-width:90vw; z-index:9;
  background:var(--primary-text-color); color:var(--primary-background-color); padding:12px 18px; border-radius:8px; }
dialog { border:0; border-radius:12px; padding:20px; max-width:420px; background:var(--card-background-color); color:inherit; }
dialog::backdrop { background:rgba(0,0,0,.5); }
dialog .row { justify-content:flex-end; margin-top:16px; }
@media (max-width:760px) {
  main { padding:8px; }
  .columns { grid-template-columns:minmax(0,1fr); }
  .setting > .label { width:100%; }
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
    this._selected = {}; // By list (track or scenes): the id of a keyframe.
    this._active = null; // { track, id, moment }: what was selected last.
    this._drag = null; // What is dragged, and where it is.
    this._group = null; // The keyframe selected in the whole house view.
    this._together = new Set();
    this._light = null; // The light in the chart; null: all lights.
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

  /** The selected keyframe of a track, or a selected scene. */
  _current(track) {
    return this._currentTimeline?.[track]?.find((k) => k.id === this._selected[track]);
  }

  /** The curve of a track to show the settings of. */
  _curveOf(track) {
    const current = this._current(track);
    if (current) return isCurve(current) ? current : null;
    return this._currentTimeline[track].find(isCurve) ?? null;
  }

  _select(track, id, moment = null) {
    if (track === "scenes") this._selected = { scenes: id };
    else this._selected = { ...this._selected, [track]: id, scenes: null };
    this._active = { track, id, moment };
  }

  _unselect(track) {
    this._selected[track] = null;
    if (this._active?.track === track) this._active = null;
  }

  /** Whether a track is nothing but the sun curve, all day. */
  _onlyCurve(timeline, track) {
    return timeline[track].length === 1 && isCurve(timeline[track][0]);
  }

  /** Whether a timeline does exactly what the profile says. */
  _pristine(timeline) {
    return (
      !timeline.scenes.length &&
      !Object.keys(timeline.sun).length &&
      Object.keys(TRACKS).every(
        (track) => this._onlyCurve(timeline, track) && !Object.keys(timeline[track][0].look.settings).length,
      )
    );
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
    this._drawYear();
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
              : `<div class="row"><span class="muted grow">Follows the sun curve of its settings</span>
                 <button data-act="import" data-entry="${esc(p.entry_id)}">Create timeline</button></div>`
          }
          <div class="state" data-status="${esc(p.entry_id)}"></div>
        </div>`;
      })
      .join("");
    return `<div class="card">${this._dateRow()}</div><div class="card">${rooms}</div>${this._togetherCard()}`;
  }

  _find({ entry, timeline, track, keyframe }) {
    return this._drafts[entry]?.timelines
      .find((t) => t.id === timeline)
      ?.[track]?.find((k) => k.id === keyframe);
  }

  /** Keyframes of the same track of other profiles at the same moment. */
  _matches() {
    const { anchor } = this._find(this._group);
    const { track } = this._group;
    const matches = [];
    for (const p of this._profiles) {
      const timeline = this._activeTimeline(p.entry_id);
      if (!timeline || p.entry_id === this._group.entry) continue;
      for (const k of timeline[track]) {
        if (isCurve(k) || k.anchor.type !== anchor.type) continue;
        const equal =
          anchor.type === "clock"
            ? Math.abs(k.anchor.minute - anchor.minute) < 1
            : anchor.type === "sun"
              ? k.anchor.event === anchor.event && k.anchor.elevation === anchor.elevation
              : k.anchor.track === anchor.track && k.anchor.id === anchor.id && k.anchor.moment === anchor.moment;
        if (equal) matches.push({ entry: p.entry_id, timeline: timeline.id, track, keyframe: k.id, name: p.name });
      }
    }
    return matches;
  }

  _togetherCard() {
    if (!this._group || !this._find(this._group)) {
      return '<div class="card muted">Select a keyframe to change it here, together with the same moment in other rooms.</div>';
    }
    const { track } = this._group;
    const matches = this._matches();
    const name = this._profiles.find((p) => p.entry_id === this._group.entry).name;
    const k = this._find(this._group);
    if (isCurve(k)) {
      return `<div class="card"><h2>${esc(name)}: ${esc(this._describe(k, track))} <span class="muted">${track === "scenes" ? "Scene" : TRACKS[track].name}</span></h2>
        <button data-act="edit-group">Edit in the room</button></div>`;
    }
    return `<div class="card">
      <h2>${esc(name)}: ${esc(this._describe(k, track))} <span class="muted">${track === "scenes" ? "Scene" : TRACKS[track].name}</span></h2>
      ${
        matches.length
          ? `<div class="row"><span class="label">Together with</span>${matches
              .map((m) => {
                const id = `${m.entry}/${m.keyframe}`;
                return `<label class="row"><input type="checkbox" data-together="${esc(id)}" ${this._together.has(id) ? "checked" : ""}>${esc(m.name)}</label>`;
              })
              .join("")}</div>`
          : '<div class="muted row">No other room has a keyframe at this moment.</div>'
      }
      <div class="row">
        <button data-act="shift" data-by="-15">15 min earlier</button>
        <button data-act="shift" data-by="15">15 min later</button>
        ${track === "brightness" ? '<button data-act="dim" data-by="-5">Dimmer</button><button data-act="dim" data-by="5">Brighter</button>' : ""}
        ${track === "color" ? '<button data-act="warm" data-by="15">Warmer</button><button data-act="warm" data-by="-15">Cooler</button>' : ""}
      </div>
      <div class="row">
        ${track === "scenes" ? "" : '<button data-act="group-transition" data-kind="blend">Blend from the previous</button>'}
        <button data-act="group-transition" data-kind="fade">Fade in the last 30 min</button>
        <span class="grow"></span>
        <button data-act="edit-group">Edit in the room</button>
      </div>
    </div>`;
  }

  _changeTogether(change) {
    this._remember();
    const all = [
      this._group,
      ...this._matches().filter((m) => this._together.has(`${m.entry}/${m.keyframe}`)),
    ];
    for (const item of all) change(this._find(item));
    this._render();
  }

  _describe(k, track) {
    if (k.name) return k.name;
    if (isCurve(k)) return "Sun curve";
    if (track === "scenes" && isScene(k)) return this._sceneName(k.look.entity_id);
    return this._timeText(k.anchor);
  }

  /** The time of a point in words. */
  _timeText(a) {
    if (a.type === "clock") return clock(a.minute);
    const offset = Math.round(a.offset) ? ` ${signed(a.offset)}` : "";
    if (a.type === "sun") return `${EVENTS[a.event]}${offset}`;
    if (a.moment) return `${MOMENTS[a.moment]}${offset}`;
    const other = this._currentTimeline?.[a.track].find((k) => k.id === a.id);
    // Not the whole chain of points.
    const name = other && (other.name || (other.anchor.type === "point" ? "Another point" : this._describe(other, a.track)));
    return `${name || "Another point"}${offset}`;
  }

  _profileView() {
    this._yearTrack = null; // Of the point that shows its time through the year.
    const draft = this._draft;
    if (!draft) {
      return `<div class="card">
        <p>These lights follow the sun curve of their Adaptive Lighting settings. A new timeline
        does exactly the same. You can then change the curves here, or add your own points.</p>
        <button class="on" data-act="import" data-entry="${esc(this._entry)}">Create timeline</button>
        <div class="row" data-status="${esc(this._entry)}"></div></div>`;
    }
    const timeline = this._currentTimeline;
    const curves = Object.keys(TRACKS).some((track) => timeline[track].some(isCurve));
    const scene = this._current("scenes");
    return `
      <div class="card">
        <div class="row">
          ${draft.timelines
            .map(
              (t) =>
                `<button data-act="timeline" data-id="${esc(t.id)}" class="${t === timeline ? "on" : ""}">${esc(t.name)}</button>`,
            )
            .join("")}
          <button data-act="add-timeline">Add timeline</button>
          <span class="grow"></span>
          <label>Follow
            <select data-f="selection">${[AUTOMATIC, ...draft.timelines.map((t) => t.name), SUN_CURVE]
              .map(
                (name) =>
                  `<option value="${esc(name)}" ${name === draft.selection ? "selected" : ""}>${esc(
                    name === AUTOMATIC ? "The day of the week" : name === SUN_CURVE ? "The sun curve (off)" : `Always ${name}`,
                  )}</option>`,
              )
              .join("")}</select></label>
        </div>
        <div class="row">
          <input type="text" data-f="timeline-name" aria-label="Name of the timeline" maxlength="64" value="${esc(timeline.name)}">
          ${DAYS.map(
            (day, i) =>
              `<button class="day ${timeline.days.includes(i) ? "on" : ""}" data-act="day" data-day="${i}" aria-pressed="${timeline.days.includes(i)}">${day}</button>`,
          ).join("")}
          <span class="grow"></span>
          ${this._pristine(timeline) ? "" : '<button data-act="start-over" title="Two sun curves with the settings of the profile">Start over like the profile</button>'}
          <button class="danger" data-act="delete-timeline">${draft.timelines.length > 1 ? "Delete" : "Delete timeline"}</button>
        </div>
        <div class="row" data-status="${esc(this._entry)}"></div>
      </div>
      <div class="card">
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
        <div class="row"><span class="muted">Add</span>
          <button data-act="add" data-list="brightness">Brightness</button>
          <button data-act="add" data-list="color">Temperature</button>
          <button data-act="add" data-list="scenes">Scene</button></div>
        <div class="chart row" data-chart="${esc(this._entry)}"></div>
        <div data-moments></div>
        <div class="muted" data-notes></div>
      </div>
      ${scene ? `<div class="card" data-track="scenes">${this._keyframeView("scenes", scene)}</div>` : ""}
      <div class="columns">${Object.keys(TRACKS)
        .map((track) => this._trackView(track))
        .join("")}</div>
      ${curves ? `<div class="card">${this._sharedView()}</div>` : ""}`;
  }

  /** The panel of a track: its selected point, or its sun curve. */
  _trackView(track) {
    const timeline = this._currentTimeline;
    const current = this._current(track);
    const curve = this._curveOf(track);
    const only = this._onlyCurve(timeline, track);
    const moment = this._active?.track === track ? this._active.moment : null;
    const { name } = TRACKS[track];
    return `<div class="card track" data-track="${track}">
      <div class="row"><h2 class="grow" style="margin:0">${name}</h2>
        ${only ? "" : `<button data-act="track-curve" title="Replaces the points of this track">Sun curve all day</button>`}</div>
      ${moment && curve ? this._momentView(track, curve, moment) : ""}
      ${
        current && !only
          ? this._keyframeView(track, current)
          : curve
            ? this._curveView(track, curve)
            : `<p class="muted">Select a point of the ${name.toLowerCase()} in the chart, or double-click an empty spot to add one.</p>`
      }</div>`;
  }

  _momentOf(track, id, kind) {
    return this._evaluated[this._entry]?.tracks[track].moments.find((m) => m.keyframe === id && m.kind === kind);
  }

  /** A selected moment of the sun curve: what decides about its time and level. */
  _momentView(track, k, kind) {
    const moment = this._momentOf(track, k.id, kind);
    if (!moment) return "";
    const { option, level } = moment;
    const get = (key) => this._curveValue(k, key);
    const unit = TRACKS[track];
    const event = /^(min_|max_)?(sunrise|sunset)_/.exec(option || "")?.[2];
    let time;
    if (event) {
      const fixed = get(`${event}_time`) !== null;
      time = `<span class="seg">
          <button data-act="curve-time" data-event="${event}" data-kind="clock" class="${fixed ? "on" : ""}">Clock</button>
          <button data-act="curve-time" data-event="${event}" data-kind="sun" class="${fixed ? "" : "on"}">Real ${event}</button></span>
        ${fixed ? `<input type="time" data-f="curve:${event}_time:time" aria-label="Time" value="${get(`${event}_time`).slice(0, 5)}">` : this._offsetFields(k, `${event}_offset`, `the real ${event}`)}
        ${/^m/.test(option) ? `<span class="muted">now held at ${clock(moment.minute)} by “${option.startsWith("min") ? "not before" : "not after"}”</span>` : ""}`;
    } else if (option === "evening_offset") {
      time = this._offsetFields(k, option, "the real sunset");
    } else if (option) {
      time = `<label><input type="number" data-f="curve:${option}:minutes" aria-label="Minutes" min="0" max="720" step="5" value="${Math.round(get(option) / 6) / 10}"> min ${MOMENT_TIMES[kind]}</label>`;
    } else {
      time = `<span class="muted">${kind === "noon" ? "Halfway sunrise and sunset" : "When the brightness has finished dimming"}</span>`;
    }
    const value = level
      ? `<div class="row"><span class="label">Level</span><div class="fields"><label><input type="number" data-f="curve:${level}:number" aria-label="Level" min="${unit.low}" max="${unit.high}" step="${unit.step}" value="${get(level)}"> ${unit.unit}</label></div></div>`
      : "";
    return `<div class="point"><div class="row"><strong class="grow">${esc(MOMENTS[kind])}</strong><span class="muted">${clock(moment.minute)} on this day</span></div>
      <div class="row"><span class="label">Time</span><div class="fields">${time}</div></div>${value}
      ${
        this._onlyCurve(this._currentTimeline, track)
          ? `<div class="row"><span class="muted grow">This is a point of the sun curve. With own points, each can depend on the clock, the sun or another point.</span>
             <button data-act="own-points">Turn into own points…</button></div>`
          : ""
      }</div>`;
  }

  /** What the time of a point depends on. */
  _timeView(list, k) {
    const a = k.anchor;
    const main = ["sunrise", "sunset"];
    const kind = a.type === "sun" ? a.event : a.type;
    const more = Object.keys(EVENTS).filter((event) => !main.includes(event));
    const button = (id, label) => `<button data-act="anchor" data-kind="${id}" class="${kind === id ? "on" : ""}" aria-pressed="${kind === id}">${label}</button>`;
    const height = kind === "rising" || kind === "setting";
    const limit = (key, label) =>
      `<label>${label} <input type="time" data-f="${key}" value="${a[key] === null ? "" : clock(a[key])}"></label>`;
    const offset = `<input type="number" data-f="offset" aria-label="Minutes" min="0" max="720" step="5" value="${Math.abs(Math.round(a.offset))}"> min
      <select data-f="side" aria-label="Before or after"><option value="-1">before</option><option value="1" ${a.offset >= 0 ? "selected" : ""}>after</option></select>`;
    const year = a.type === "sun" && this._active?.track === list;
    if (year) this._yearTrack = list;
    const waiting = this._dependents(list, k.id).length;
    return `<div class="row"><span class="label">Depends on</span>
        <span class="seg">${button("clock", "Clock")}${button("sunrise", "Sunrise")}${button("sunset", "Sunset")}${button("point", "Point")}</span>
        <select data-f="event" aria-label="Other sun events"><option value="">More…</option>${more
          .map((id) => `<option value="${id}" ${id === kind ? "selected" : ""}>${EVENTS[id]}</option>`)
          .join("")}</select></div>
      <div class="row"><span class="label">Time</span><div class="fields">${
        a.type === "clock"
          ? `<input type="time" data-f="minute" aria-label="Time" value="${clock(a.minute)}">`
          : a.type === "sun"
            ? `<span>${offset} ${EVENTS[a.event].toLowerCase()}</span>${height ? `<label>at <input type="number" data-f="elevation" aria-label="Height in degrees" min="-18" max="60" step="0.5" value="${a.elevation}">°</label>` : ""}`
            : `<span>${offset}</span><select data-f="target" aria-label="The point it depends on">${this._targetOptions(list, k)}</select>`
      }<span class="muted" data-time="${list}"></span></div></div>
      ${waiting ? `<div class="row muted">${waiting === 1 ? "1 point depends" : `${waiting} points depend`} on this one and will move along.</div>` : ""}
      ${
        a.type === "sun"
          ? `<details ${this._moreTime ? "open" : ""}><summary data-act="more-time">Seasons and limits</summary>
              <div class="row"><span class="label">Seasons</span>
                <input type="range" data-f="follow" aria-label="How much the time changes with the seasons" min="0" max="100" step="5" value="${a.follow}">
                <span class="value" data-out="follow">${a.follow}%</span></div>
              <div class="row"><span class="label">Limits</span>
                ${limit("earliest", "Not before")} ${limit("latest", "Not after")}</div>
              ${year ? '<div class="row"><div class="grow" data-year></div></div>' : ""}</details>`
          : ""
      }`;
  }

  /** The points that a point can depend on: not those that depend on it. */
  _targets(list, k) {
    const day = this._evaluated[this._entry];
    const timeline = this._currentTimeline;
    if (!day) return [];
    const refused = new Set([`${list}/${k.id}`]);
    for (let size = 0; size !== refused.size; ) {
      size = refused.size;
      for (const track of LISTS) {
        for (const other of timeline[track]) {
          const a = other.anchor;
          if (a.type === "point" && !a.moment && refused.has(`${a.track}/${a.id}`)) refused.add(`${track}/${other.id}`);
        }
      }
    }
    return LISTS.flatMap((track) => {
      const { keyframes, moments } = day.tracks[track === "scenes" ? "brightness" : track];
      const own = timeline[track]
        .filter((other) => !refused.has(`${track}/${other.id}`) && !(isCurve(other) && this._onlyCurve(timeline, track)))
        .map((other) => ({
          track,
          id: other.id,
          moment: null,
          name: this._describe(other, track),
          minute: keyframes.find((item) => item.id === other.id && item.scene === isScene(other))?.minute,
        }));
      const curve = track === "scenes" ? [] : moments.map((m) => ({ track, id: m.keyframe, moment: m.kind, name: MOMENTS[m.kind], minute: m.minute }));
      return [...own, ...curve].filter((item) => item.minute !== undefined).sort((x, y) => x.minute - y.minute);
    });
  }

  _targetOptions(list, k) {
    const a = k.anchor;
    const targets = this._targets(list, k);
    return LISTS.map((track) => {
      const options = targets
        .filter((t) => t.track === track)
        .map((t) => {
          const chosen = a.type === "point" && a.track === track && a.id === t.id && a.moment === t.moment;
          return `<option value="${esc(JSON.stringify([track, t.id, t.moment]))}" ${chosen ? "selected" : ""}>${clock(t.minute)} ${esc(t.name)}</option>`;
        })
        .join("");
      return options && `<optgroup label="${track === "scenes" ? "Scenes" : TRACKS[track].name}">${options}</optgroup>`;
    }).join("");
  }

  _keyframeView(list, k) {
    const t = k.transition;
    const fade = t.type === "fade";
    const scene = isScene(k);
    const last = !scene && this._currentTimeline[list].length === 1;
    return `<div class="row">
        <input type="text" class="grow" data-f="name" aria-label="Name of the point" maxlength="64" placeholder="${esc(this._describe({ ...k, name: "" }, list))}" value="${esc(k.name)}">
        <button data-act="copy-keyframe">Copy</button>
        <button class="danger" data-act="delete-keyframe" ${last ? "disabled" : ""}>Delete</button>
      </div>
      ${this._timeView(list, k)}
      ${
        scene
          ? this._sceneView(k)
          : `<div class="row"><span class="label">Shows</span><span class="seg">
              <button data-act="look" data-kind="value" class="${isValue(k) ? "on" : ""}">Own value</button>
              <button data-act="look" data-kind="sun" class="${isCurve(k) ? "on" : ""}">Sun curve</button></span></div>
            ${isValue(k) ? this._valueView(list, k) : ""}`
      }
      <div class="row"><span class="label">Transition</span>
        ${
          scene
            ? ""
            : `<span class="seg">
                <button data-act="transition" data-kind="blend" class="${fade ? "" : "on"}">Blend</button>
                <button data-act="transition" data-kind="fade" class="${fade ? "on" : ""}">Fade</button></span>`
        }
        ${
          fade
            ? `<label>in the last <input type="number" data-f="minutes" min="0" max="100" step="1" value="${t.minutes}"> min</label>`
            : '<span class="muted">gradually from the previous point (at most 30 min after a scene or the sun curve)</span>'
        }
      </div>
      ${
        scene
          ? ""
          : `<div class="row"><span class="label">Pace</span><select data-f="easing" aria-label="Pace of the transition">${Object.entries(
              EASINGS,
            )
              .map(([id, name]) => `<option value="${id}" ${id === t.easing ? "selected" : ""}>${name}</option>`)
              .join("")}</select></div>`
      }
      <label class="row"><input type="checkbox" data-f="auto_on" ${k.auto_on ? "checked" : ""}>
        Turn on the lights when this starts</label>
      ${isCurve(k) ? this._curveView(list, k) : ""}`;
  }

  /** A setting of a sun curve: its own value, that of the timeline or of the profile. */
  _curveValue(k, key) {
    if (k && key in k.look.settings) return k.look.settings[key];
    const { sun } = this._currentTimeline;
    return key in sun ? sun[key] : this._profile.curve[key];
  }

  /** Change a setting of a sun curve; the value of the profile isn't kept. */
  _setCurve(k, key, value) {
    const shared = SHARED.includes(key) && !(k && key in k.look.settings);
    const settings = shared ? this._currentTimeline.sun : k.look.settings;
    if (same(value, this._profile.curve[key])) delete settings[key];
    else settings[key] = value;
  }

  _offsetFields(k, key, event) {
    const value = this._curveValue(k, key);
    return `<label><input type="number" data-f="curve:${key}:offset" aria-label="Minutes" min="0" max="720" step="5" value="${Math.abs(Math.round(value / 6) / 10)}"> min</label>
       <select data-f="curve:${key}:side" aria-label="Before or after ${event}">
         <option value="-1">before ${event}</option><option value="1" ${value > 0 ? "selected" : ""}>after ${event}</option></select>`;
  }

  /** The controls for the settings of a sun curve. */
  _settingFields(k) {
    const get = (key) => this._curveValue(k, key);
    const settings = k ? k.look.settings : this._currentTimeline.sun;
    return {
      get,
      number: (key, label, unit, { min = 0, max = 100, step = 1 } = {}) =>
        `<label>${label} <input type="number" data-f="curve:${key}:number" min="${min}" max="${max}" step="${step}" value="${get(key)}"> ${unit}</label>`,
      minutes: (key, label, after = "min") =>
        `<label>${label} <input type="number" data-f="curve:${key}:minutes" min="0" max="720" step="5" value="${Math.round(get(key) / 6) / 10}"> ${after}</label>`,
      time: (key, label) =>
        `<label>${label} <input type="time" data-f="curve:${key}:time" value="${(get(key) || "").slice(0, 5)}"></label>`,
      choice: (key, options, label) =>
        `<select data-f="curve:${key}:choice" aria-label="${label}">${options
          .map(([value, name]) => `<option value="${esc(value)}" ${String(get(key) ?? "") === value ? "selected" : ""}>${esc(name)}</option>`)
          .join("")}</select>`,
      row: (label, keys, content) =>
        `<div class="setting ${keys.some((key) => key in settings) ? "changed" : ""}"><span class="label">${label}</span><div class="fields">${content}</div></div>`,
    };
  }

  _curveHead(title, scope, changed) {
    return `<div class="row"><strong class="grow">${title}</strong>
        <button data-act="curve-reset" data-scope="${scope}" ${changed ? "" : "disabled"}>Use the profile’s settings</button></div>
      <p class="muted">${changed ? "Differs from the settings of the profile at the marked places." : "Does exactly what the settings of the profile say."}</p>`;
  }

  /** The settings of the sun curve that only matter for one track. */
  _curveView(track, k) {
    const { get, number, minutes, choice, row } = this._settingFields(k);
    const bright = track === "brightness";
    const mode = bright ? "brightness_mode" : "color_temp_mode";
    const [low, high, evening] = bright
      ? ["min_brightness", "max_brightness", "evening_brightness"]
      : ["min_color_temp", "max_color_temp", "evening_color_temp"];
    const range = bright ? { min: 1 } : { min: 1000, max: 10000, step: 50 };
    const unit = bright ? "%" : "K";
    const ramp = get(mode) !== "default";
    const late = get("transition_until_sleep") && get("transition_until_sleep_after_ramp");
    const own = Object.keys(k.look.settings).filter((key) => SHARED.includes(key));
    return `${this._curveHead("Sun curve", "track", Object.keys(k.look.settings).length)}
      ${row(bright ? "Brightness" : "Color", [low, high], number(low, bright ? "Lowest" : "Warmest", unit, range) + number(high, bright ? "Highest" : "Coolest", unit, range))}
      ${row(
        "Shape",
        [mode, `${mode}_time_light`, `${mode}_time_dark`],
        choice(mode, Object.entries(bright ? MODES : COLOR_MODES), "Shape") +
          (ramp ? minutes(`${mode}_time_light`, "From", "min before sunset") : "") +
          (ramp || (bright && late)
            ? minutes(`${mode}_time_dark`, ramp ? "to" : "Dimming takes", ramp ? "min after" : "min after sunset")
            : ""),
      )}
      ${bright && late ? '<p class="muted">The night starts for both when this dimming is finished.</p>' : ""}
      ${row(
        "Evening",
        [evening, "evening_offset", "evening_duration"],
        number(evening, bright ? "Brightness" : "Color", `${unit} (0: off)`, { ...range, min: 0 }) +
          (get(evening) > 0
            ? `<span class="keep">Starts ${this._offsetFields(k, "evening_offset", "the real sunset")}</span>${minutes("evening_duration", "Takes")}`
            : ""),
      )}
      ${
        own.length
          ? `<div class="row"><span class="muted grow">This curve has its own sunrise, sunset or night, next to those of the timeline.</span>
             <button data-act="share-settings">Use those of the timeline</button></div>`
          : ""
      }`;
  }

  /** The settings that the sun curves of both tracks share. */
  _sharedView() {
    const { get, minutes, time, choice, row } = this._settingFields(null);
    const night = get("transition_until_sleep");
    const move = (event) =>
      this._offsetFields(null, `${event}_offset`, `the real ${event}`);
    return `${this._curveHead('Sunset, sunrise and night <span class="muted">for the sun curves of both</span>', "shared", Object.keys(this._currentTimeline.sun).length)}
      ${row("Sunset", ["min_sunset_time", "max_sunset_time"], time("min_sunset_time", "Not before") + time("max_sunset_time", "Not after"))}
      ${row(
        "Night",
        ["transition_until_sleep", "transition_until_sleep_after_ramp", "sleep_mode_scene", "sleep_mode_scene_transition"],
        choice("transition_until_sleep", [["false", "Stay at the lowest values"], ["true", "Start a scene, or go toward the sleep settings"]], "At night") +
          (night
            ? `<select data-f="curve:sleep_mode_scene:choice" aria-label="Scene at night">
                <option value="">No scene: the sleep settings</option>${this._sceneOptions(get("sleep_mode_scene"))}</select>` +
              choice("transition_until_sleep_after_ramp", [["false", "From sunset"], ["true", "When the brightness has finished dimming"]], "Start of the night") +
              (get("sleep_mode_scene") ? minutes("sleep_mode_scene_transition", "Fades in during") : "")
            : ""),
      )}
      <details ${this._more ? "open" : ""}><summary data-act="more">More: sunrise and fixed times</summary>
      ${row("Sunrise", ["min_sunrise_time", "max_sunrise_time"], time("min_sunrise_time", "Not before") + time("max_sunrise_time", "Not after"))}
      ${row("Fixed times", ["sunrise_time", "sunset_time"], time("sunrise_time", "Sunrise") + time("sunset_time", "Sunset"))}
      ${row("Sunrise moves", ["sunrise_offset"], move("sunrise"))}
      ${row("Sunset moves", ["sunset_offset"], move("sunset"))}
      </details>`;
  }

  _sceneOptions(chosen) {
    const options = Object.values(this._hass.states)
      .filter((s) => /^(scene|script)\./.test(s.entity_id))
      .map((s) => [s.entity_id, s.attributes.friendly_name || s.entity_id])
      .sort((a, b) => a[1].localeCompare(b[1]));
    if (chosen && !options.some(([id]) => id === chosen)) options.unshift([chosen, `${chosen} (not found)`]);
    const list = (domain) =>
      options
        .filter(([id]) => id.startsWith(`${domain}.`))
        .map(([id, name]) => `<option value="${esc(id)}" ${id === chosen ? "selected" : ""}>${esc(name)}</option>`)
        .join("");
    return `<optgroup label="Scenes">${list("scene")}</optgroup>
      <optgroup label="Scripts">${list("script")}</optgroup>`;
  }

  _sceneView(k) {
    return `<div class="row"><span class="label">Scene</span>
        <select class="grow" data-f="scene" aria-label="Scene or script">${this._sceneOptions(k.look.entity_id)}</select></div>
      <p class="muted">A scene sets the brightness and the color. It stays until the next point of one of them; the other
      then keeps what the scene showed. Lights that are off stay off and get the scene when they turn on. Manually
      controlled lights are left alone.</p>`;
  }

  /** The value of a point, for all lights and for single ones. */
  _valueView(track, k) {
    const { lights } = this._profile;
    const { name: what } = TRACKS[track];
    const control = (key, name, value) => {
      const id = esc(key);
      if (track === "brightness") {
        return `<div class="row"><input type="range" min="1" max="100" data-f="slide:${id}" aria-label="${what} of ${esc(name)}" value="${value}">
          <input type="number" min="1" max="100" step="1" data-f="value:${id}" aria-label="${what} of ${esc(name)}" value="${Math.round(value * 10) / 10}"> %</div>`;
      }
      const { kelvin } = value;
      return `<div class="row"><span class="seg">
          <button data-act="color" data-light="${id}" data-kind="kelvin" class="${kelvin ? "on" : ""}">White</button>
          <button data-act="color" data-light="${id}" data-kind="rgb" class="${kelvin ? "" : "on"}">Color</button></span>
        ${
          kelvin
            ? `<input class="temp" type="range" min="1000" max="6500" step="50" data-f="slide:${id}" aria-label="${what} of ${esc(name)}" value="${kelvin}">
               <input type="number" min="1000" max="10000" step="50" data-f="value:${id}" aria-label="${what} of ${esc(name)}" value="${kelvin}"> K`
            : `<input type="color" data-f="rgb:${id}" aria-label="Color of ${esc(name)}" value="${toHex(value.rgb)}">`
        }</div>`;
    };
    return `<div class="lights">
      <div class="light"><strong>${esc(lights.length > 1 ? "All lights" : this._lightName(lights[0]))}</strong>
        ${control("all", lights.length > 1 ? "all lights" : this._lightName(lights[0]), k.look[track])}</div>
      ${
        lights.length > 1
          ? lights
              .map(
                (id) => `<div class="light"><div class="row"><span class="grow">${esc(this._lightName(id))}</span>
                  <label class="row"><input type="checkbox" data-own="${esc(id)}" ${id in k.look.lights ? "checked" : ""}>Own value</label></div>
                  ${id in k.look.lights ? control(id, this._lightName(id), k.look.lights[id]) : ""}</div>`,
              )
              .join("")
          : ""
      }</div>`;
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
    this._drawYearResult();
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
    const x = (minute) => 8 + (minute / 1440) * (width - 16);
    const { samples } = day;
    const clip = esc(`clip-${entryId}`);
    const out = [
      `<clipPath id="${clip}"><rect x="8" y="2" width="${width - 16}" height="36" rx="8"/></clipPath>
       <rect x="8" y="2" width="${width - 16}" height="36" rx="8" fill="#26221d"/><g shape-rendering="crispEdges" clip-path="url(#${clip})">`,
    ];
    samples.forEach((a, i) => {
      const end = samples[i + 1]?.minute ?? 1440;
      const opacity = a.scene ? 0.55 : 0.15 + (0.85 * a.brightness) / 100;
      out.push(`<rect x="${x(a.minute)}" y="2" width="${x(end) - x(a.minute)}" height="36" fill="${css(a.rgb)}" fill-opacity="${opacity}"/>`);
    });
    out.push("</g>");
    const now = this._nowMinute();
    if (now !== null) out.push(`<line class="now" x1="${x(now)}" x2="${x(now)}" y1="2" y2="38"/>`);
    for (const list of LISTS) {
      // A curve that goes on all day has no moment to show.
      if (list !== "scenes" && this._onlyCurve(timeline, list)) continue;
      for (const { id, minute, scene } of day.tracks[list === "scenes" ? "brightness" : list].keyframes) {
        const k = scene === (list === "scenes") && timeline[list].find((item) => item.id === id);
        if (!k) continue;
        const cy = { brightness: 11, color: 29, scenes: 20 }[list];
        const cx = x(minute);
        const at = [...samples].reverse().find((s) => s.minute <= minute + 1) || samples[0];
        const chosen = this._group?.entry === entryId && this._group.keyframe === id && this._group.track === list;
        const label = `${list === "scenes" ? "Scene" : TRACKS[list].name}: ${this._describe(k, list)}, ${clock(minute)}`;
        out.push(`<g class="handle" tabindex="0" role="button" aria-label="${esc(label)}" data-h="${esc(`${entryId}/${list}/${id}`)}" data-entry="${esc(entryId)}" data-list="${list}" data-id="${esc(id)}"><title>${esc(label)}</title>
          <circle cx="${cx}" cy="${cy}" r="10" fill="transparent" style="stroke:none"/>
          ${chosen ? `<circle class="ring" cx="${cx}" cy="${cy}" r="9"/>` : ""}
          ${scene ? `<rect x="${cx - 6}" y="${cy - 6}" width="12" height="12" rx="3" fill="${css(at.rgb)}" stroke="#555"/>` : `<circle cx="${cx}" cy="${cy}" r="5.5" fill="${css(at.rgb)}" style="stroke:#555"/>`}</g>`);
      }
    }
    return `<svg viewBox="0 0 ${width} ${height}" height="${height}">${out.join("")}</svg>`;
  }

  /** Two charts with one time axis: the brightness, and the temperature. */
  _bigChart(day, timeline, width) {
    const wide = width >= 700;
    const texts = wide ? 32 : 6;
    const left = 46;
    const right = 14;
    const tall = wide ? 170 : 150;
    const top = 40 + texts;
    const middle = top + tall + 16;
    const second = middle + 22 + texts;
    const height = second + tall + 26;
    const { samples } = day;
    const highest = Math.max(
      6500,
      ...samples.map((s) => s.kelvin ?? 0),
      ...timeline.color.filter(isValue).map((k) => k.look.color.kelvin ?? 0),
    );
    const scale = (this._scale = {
      left,
      right,
      width,
      middle,
      brightness: { top, bottom: top + tall, low: 0, high: 100 },
      color: { top: second, bottom: second + tall, low: 1000, high: highest },
    });
    const x = (minute) => left + (minute / 1440) * (width - left - right);
    const y = (track, value) => this._y(track, value);
    const out = [];
    for (const [event, symbol] of [["sunrise", "☀↑"], ["sunset", "☀↓"]]) {
      out.push(`<text x="${x(day[event])}" y="12" text-anchor="middle">${symbol} ${clock(day[event])}</text>`);
    }
    Object.keys(TRACKS).forEach((track, index) => {
      const pane = scale[track];
      const scenes = (sample) => sample.scenes[index];
      out.push(`<text class="title" x="${left}" y="${pane.top - texts - 8}">${TRACKS[track].name}</text>`);
      const lines = track === "brightness" ? [0, 25, 50, 75, 100] : [2000, 3000, 4000, 5000, 6000].concat(highest > 7000 ? [8000] : []);
      for (const value of lines) {
        out.push(`<line class="grid" x1="${left}" x2="${width - right}" y1="${y(track, value)}" y2="${y(track, value)}"/>
          <text x="${left - 6}" y="${y(track, value) + 4}" text-anchor="end">${value}${TRACKS[track].unit}</text>`);
      }
      const step = width < 600 ? 6 : 3;
      for (let hour = 0; hour <= 24; hour += step) {
        out.push(`<line class="grid" x1="${x(hour * 60)}" x2="${x(hour * 60)}" y1="${pane.top}" y2="${pane.bottom}"/>`);
        if (index) out.push(`<text x="${x(hour * 60)}" y="${height - 8}" text-anchor="middle">${hour}:00</text>`);
      }
      // The light itself: one strip per sample in the color it has.
      const strips = [];
      const line = [];
      for (let i = 0; i < samples.length; i += 1) {
        const a = samples[i];
        if (scenes(a)) {
          // One area for the whole scene.
          let last = i;
          while (samples[last + 1] && scenes(samples[last + 1]) === scenes(a)) last += 1;
          const x1 = x(a.minute);
          const x2 = x(samples[last + 1]?.minute ?? 1440);
          strips.push(`<rect x="${x1}" y="${pane.top}" width="${x2 - x1}" height="${tall}" fill="${css(a.rgb)}" fill-opacity=".45"/>`);
          i = last;
          continue;
        }
        const b = samples[i + 1] || { ...a, minute: 1440 };
        const shown = (s) => (track === "brightness" ? s.brightness : s.kelvin);
        const from = shown(a);
        const to = scenes(b) ? from : shown(b);
        const [x1, x2] = [x(a.minute), x(b.minute)];
        if (from === null) {
          // A color has no temperature: it fills the chart.
          strips.push(`<rect x="${x1}" y="${pane.top}" width="${x2 - x1}" height="${tall}" fill="${css(a.rgb)}" fill-opacity=".85"/>`);
          continue;
        }
        const [y1, y2] = [y(track, from), y(track, to ?? from)];
        strips.push(`<polygon points="${x1},${pane.bottom} ${x1},${y1} ${x2},${y2} ${x2},${pane.bottom}" fill="${css(a.rgb)}" fill-opacity=".85"/>`);
        line.push(`<line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" stroke="var(--primary-text-color)" stroke-opacity=".55" stroke-width="1.5"/>`);
      }
      out.push(`<g shape-rendering="crispEdges">${strips.join("")}</g>${line.join("")}`);
    });
    out.push(this._sceneLabels(samples, x));
    const line = (cls, minute) =>
      Object.keys(TRACKS)
        .map((track) => `<line class="${cls}" x1="${x(minute)}" x2="${x(minute)}" y1="${scale[track].top}" y2="${scale[track].bottom}"/>`)
        .join("");
    const now = this._nowMinute();
    if (now !== null) out.push(line("now", now));
    if (this._playing) out.push(line("play", this._playing.minute));
    const points = this._points(day, timeline);
    out.push(this._pointTexts(points, x, width, wide));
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
    Object.keys(TRACKS).forEach((track, index) => {
      const { keyframes, moments } = day.tracks[track];
      const shown = (minute) => {
        const at = [...day.samples].reverse().find((s) => s.minute <= minute + 1) || day.samples[0];
        return { rgb: at.rgb, value: track === "brightness" ? at.brightness : at.kelvin, scene: at.scenes[index] };
      };
      for (const { id, minute, start, scene } of keyframes) {
        if (scene && track === "color") continue; // Shown once, over both.
        const list = scene ? "scenes" : track;
        const k = timeline[list].find((item) => item.id === id);
        // A curve that goes on all day has no moment to show.
        if (!k || (!scene && this._onlyCurve(timeline, track))) continue;
        const own = isValue(k) ? this._shownValue(track, k) : null;
        const at = shown(minute);
        points.push({
          track: list,
          id,
          moment: null,
          minute,
          start: k.transition.type === "fade" ? start : minute,
          value: isValue(k) ? (track === "brightness" ? own : (own.kelvin ?? null)) : at.value,
          rgb: own?.rgb ?? at.rgb,
          square: scene,
          sideways: true,
          vertical: isValue(k) && (track === "brightness" || Boolean(own.kelvin)),
          name: this._describe(k, list),
        });
      }
      for (const { keyframe: id, kind, minute, option, level } of moments) {
        const k = timeline[track].find((item) => item.id === id);
        if (!k) continue;
        const at = shown(minute);
        const value = level ? this._curveValue(k, level) : kind === "scene" ? null : at.value;
        points.push({ track, id, moment: kind, minute, start: minute, value, rgb: null, sideways: option !== null, vertical: level !== null, name: MOMENTS[kind] });
      }
    });
    return points;
  }

  _key({ track, id, moment }) {
    return `${track}/${id}/${moment ?? ""}`;
  }

  _isActive(point) {
    return Boolean(this._active) && this._key(this._active) === this._key(point);
  }

  _pointOf(active) {
    const day = this._evaluated[this._entry];
    if (!day || !this._currentTimeline || day.timeline !== this._timeline) return undefined;
    return this._points(day, this._currentTimeline).find((p) => this._key(p) === this._key(active));
  }

  /** Where a point is in the chart. */
  _place({ track, minute, value }) {
    const { left, right, width } = this._scale;
    const pane = track === "scenes" ? "brightness" : track;
    return [
      left + (minute / 1440) * (width - left - right),
      value === null || track === "scenes" ? this._scale[pane].top + 14 : this._y(pane, value),
    ];
  }

  _valueText({ track, value }) {
    if (value === null || value === undefined || track === "scenes") return "";
    return `${Math.round(value)}${track === "brightness" ? " %" : " K"}`;
  }

  _handle(p) {
    const [cx, cy] = this._place(p);
    const key = esc(this._key(p));
    const selected = this._isActive(p);
    const scene = p.track === "scenes";
    const pane = this._scale[scene ? "brightness" : p.track];
    const bottom = scene ? this._scale.color.bottom : pane.bottom;
    const text = [p.name, clock(p.minute), this._valueText(p)].filter(Boolean).join(", ");
    const hint = p.sideways && p.vertical ? "" : p.sideways ? " (moves in time only)" : p.vertical ? " (moves up and down only)" : " (can’t be moved)";
    const arrow = (turn) => `<path class="arrow" style="stroke:none;fill:var(--primary-color)" transform="rotate(${turn})" d="M15,-5l7,5l-7,5z"/>`;
    const shape = p.moment
      ? '<path d="M0,-7l7,7l-7,7l-7,-7z"/>'
      : p.square
        ? `<rect class="knob" x="-9" y="-9" width="18" height="18" rx="3" fill="${css(p.rgb)}" style="stroke:#555"/>`
        : `<circle r="9" fill="${css(p.rgb)}" style="stroke:#555"/>`;
    const x = (minute) => this._place({ ...p, minute })[0];
    return `<line class="tick ${selected ? "selected" : ""}" data-l="${key}" x1="${cx}" x2="${cx}" y1="${pane.top}" y2="${bottom}"/>
      ${p.minute - p.start > 1 ? `<rect data-fade="${key}" x="${x(p.start)}" y="${bottom + 2}" width="${cx - x(p.start)}" height="4" rx="2" fill="var(--primary-color)"/>` : ""}
      <g class="handle ${p.sideways ? "h" : ""} ${p.vertical ? "v" : ""} ${selected ? "selected" : ""}" tabindex="0" role="button" aria-label="${esc(text + hint)}" aria-pressed="${selected}"
        data-h="${key}" data-list="${p.track}" data-id="${esc(p.id)}" data-moment="${esc(p.moment ?? "")}" transform="translate(${cx},${cy})">
        <title>${esc(text + hint)}</title><circle r="${p.moment ? 15 : 20}" fill="transparent" style="stroke:none"/>
        ${selected ? `<circle class="ring" style="stroke:var(--primary-color);stroke-width:3" r="${p.moment ? 11 : 13}"/>${p.sideways ? arrow(0) + arrow(180) : ""}${p.vertical ? arrow(90) + arrow(270) : ""}` : ""}
        ${shape}</g>`;
  }

  /** The names of the points above their chart, as far as there is room. */
  _pointTexts(points, x, width, wide) {
    if (!wide) return "";
    return Object.keys(TRACKS)
      .map((track) => {
        const ends = [0, 0]; // Where the texts in both rows end.
        const { top } = this._scale[track];
        return points
          .filter((p) => p.track === track || (track === "brightness" && p.track === "scenes"))
          .sort((a, b) => a.minute - b.minute)
          .map((p) => {
            const text = `${clock(p.minute)} ${p.name}`;
            const half = text.length * 2.9;
            const at = clamp(x(p.minute), half, width - half);
            const row = ends.findIndex((end) => at - half > end + 6);
            if (row < 0) return "";
            ends[row] = at + half;
            return `<text x="${at}" y="${top - 20 + row * 13}" text-anchor="middle">${esc(text)}</text>`;
          })
          .join("");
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
    const line = svg.querySelector(`[data-l="${key}"]`);
    line?.setAttribute("x1", cx);
    line?.setAttribute("x2", cx);
    svg.querySelector(`[data-fade="${key}"]`)?.remove();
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
    const text = drag.hint || [clock(drag.minute), this._valueText(drag)].filter(Boolean).join("  ·  ");
    const half = text.length * 3.7 + 10;
    bubble.lastChild.textContent = text;
    bubble.firstChild.setAttribute("x", -half);
    bubble.firstChild.setAttribute("width", 2 * half);
    const above = cy > 60 ? cy - 34 : cy + 46;
    bubble.setAttribute("transform", `translate(${clamp(cx, half, this._scale.width - half)},${above})`);
  }

  /** The value of a point for what the chart shows: all lights or one. */
  _shownValue(track, k) {
    return k.look.lights[this._light] ?? k.look[track];
  }

  _setShownValue(track, k, value) {
    const stored = track === "brightness" ? value : { kelvin: value };
    if (this._light in k.look.lights) k.look.lights[this._light] = stored;
    else k.look[track] = stored;
  }

  _sceneName(id) {
    return this._hass.states[id]?.attributes.friendly_name || id;
  }

  /** The name of each scene in the middle of its area. */
  _sceneLabels(samples, x) {
    const labels = [];
    Object.keys(TRACKS).forEach((track, index) => {
      const { top, bottom } = this._scale[track];
      let begin = null;
      samples.forEach((sample, i) => {
        const scene = sample.scenes[index];
        if (scene && begin?.scene !== scene) begin = { scene, minute: sample.minute };
        const following = samples[i + 1];
        if (begin && following?.scenes[index] !== begin.scene) {
          const end = following ? following.minute : 1440;
          const name = this._sceneName(begin.scene);
          if (x(end) - x(begin.minute) > name.length * 6.5) {
            labels.push(`<text x="${(x(begin.minute) + x(end)) / 2}" y="${(top + bottom) / 2}" text-anchor="middle" style="fill:var(--primary-text-color)">${esc(name)}</text>`);
          }
          begin = null;
        }
      });
    });
    return labels.join("");
  }

  /** The texts that depend on the calculation. */
  _drawTimes() {
    const day = this._evaluated[this._entry];
    const root = this.shadowRoot;
    const notes = root.querySelector("[data-notes]");
    const timeline = this._currentTimeline;
    if (!day || !notes || !timeline) return;
    const points = this._points(day, timeline).sort((a, b) => a.minute - b.minute);
    const list = root.querySelector("[data-moments]");
    if (list) {
      list.innerHTML = Object.keys(TRACKS)
        .map((track) => {
          const items = points
            .filter((p) => p.track === track || p.track === "scenes")
            .map((p) => `<span><b>${clock(p.minute)}</b> ${esc(p.name)}</span>`);
          return `<div class="moments muted"><b>${TRACKS[track].name}</b>${items.join("")}</div>`;
        })
        .join("");
    }
    for (const element of root.querySelectorAll("[data-time]")) {
      const { time: track } = element.dataset;
      const k = this._current(track);
      const { keyframes } = day.tracks[track === "scenes" ? "brightness" : track];
      const current = k && keyframes.find((item) => item.id === k.id && item.scene === isScene(k));
      if (!current || k.anchor.type === "clock") continue;
      const [low, high] = current.span;
      element.textContent = `= ${clock(current.minute)} on this day${high - low < 1 ? "" : `, ${clock(low)}–${clock(high)} in the year`}`;
    }
    const names = LISTS.flatMap((track) => {
      const overlaps = track === "scenes" ? day.tracks.color.overlaps.concat(day.tracks.brightness.overlaps) : day.tracks[track].overlaps;
      return timeline[track].filter((k) => overlaps.includes(k.id)).map((k) => `“${this._describe(k, track)}”`);
    });
    notes.innerHTML = this._problem
      ? `<span class="warn">${esc(this._problem)}</span>`
      : names.length
        ? `<span class="warn">${esc([...new Set(names)].join(", "))} meets the next point in part of the year. It then stays just before it. Limits or less change with the seasons prevent this.</span>`
        : "";
  }

  async _drawYear() {
    const track = this._yearTrack;
    const k = track && this._current(track);
    if (!k || k.anchor.type !== "sun") {
      this._year = null;
      return;
    }
    if (this._yearBusy) {
      this._yearBusy = "again";
      return;
    }
    this._yearBusy = "busy";
    try {
      this._year = await this._hass.callWS({
        type: `${API}year`,
        entry_id: this._entry,
        profile: this._draft,
        timeline_id: this._timeline,
        track,
        keyframe_id: k.id,
        date: this._date,
      });
    } catch {
      this._year = null; // The chart shows the problem.
    }
    const again = this._yearBusy === "again";
    this._yearBusy = null;
    if (again) this._drawYear();
    else this._drawYearResult();
  }

  _drawYearResult() {
    const element = this.shadowRoot.querySelector("[data-year]");
    if (!element || !this._year) return;
    const width = element.clientWidth || 400;
    const height = 120;
    const minutes = this._year.map((point) => point[1]);
    const low = Math.floor(Math.min(...minutes) / 60) * 60;
    const high = Math.max(low + 60, Math.ceil(Math.max(...minutes) / 60) * 60);
    const x = (day) => 40 + (day / 365) * (width - 44);
    const y = (minute) => 8 + (1 - (minute - low) / (high - low)) * (height - 30);
    const step = high - low > 360 ? 120 : 60;
    const grid = [];
    for (let minute = low; minute <= high; minute += step) {
      grid.push(`<line class="grid" x1="40" x2="${width - 4}" y1="${y(minute)}" y2="${y(minute)}"/>
        <text x="34" y="${y(minute) + 4}" text-anchor="end">${clock(minute)}</text>`);
    }
    const months = MONTHS.map((name, i) =>
      i % (width < 420 ? 3 : 2) ? "" : `<text x="${x(i * 30.4 + 15)}" y="${height - 4}" text-anchor="middle">${name}</text>`,
    );
    const today = (Date.parse(`${this._date}T00:00:00Z`) - Date.parse(`${this._date.slice(0, 4)}-01-01T00:00:00Z`)) / 864e5;
    element.innerHTML = `<svg viewBox="0 0 ${width} ${height}" height="${height}" role="img" aria-label="Time of this keyframe through the year">
      ${grid.join("")}${months.join("")}
      <polyline fill="none" stroke="var(--primary-color)" stroke-width="2" points="${this._year.map(([d, m]) => `${x(d)},${y(m)}`).join(" ")}"/>
      <line class="now" x1="${x(today)}" x2="${x(today)}" y1="8" y2="${height - 22}"/></svg>`;
  }

  // --- Changes

  /** Apply a change to the draft without rebuilding the controls. */
  _edit(track, change, key) {
    this._remember(key);
    change(this._current(track));
    this._updateHeader();
    this._evaluate(this._entry);
    this._drawYear();
  }

  /** Move a point; what depends on it moves along by itself. */
  _move(k, minutes) {
    const a = k.anchor;
    if (a.type === "clock") a.minute = clamp(Math.round(a.minute + minutes), 0, LAST);
    else a.offset = clamp(Math.round(a.offset + minutes), -720, 720);
  }

  /** Change the settings behind a moment of the sun curve. */
  _moveMoment(k, moment, minutes) {
    const { option, value, step } = moment;
    if (typeof value === "string") {
      this._setCurve(k, option, `${clock(clamp(parseClock(value) + Math.round(minutes), 0, LAST))}:00`);
    } else {
      const moved = value + Math.round(minutes) * step;
      this._setCurve(k, option, option.endsWith("offset") ? clamp(moved, -43200, 43200) : clamp(moved, 0, 43200));
    }
  }

  /** The level can't cross the other end of the range of the curve. */
  _setLevel(k, option, value) {
    const other = option.startsWith("min_") ? option.replace("min_", "max_") : option.replace("max_", "min_");
    if (option.startsWith("min_")) value = Math.min(value, this._curveValue(k, other));
    if (option.startsWith("max_")) value = Math.max(value, this._curveValue(k, other));
    this._setCurve(k, option, value);
    return value;
  }

  /** The points that depend on a point, or only those on its moments. */
  _dependents(track, id, moments = false) {
    return LISTS.flatMap((list) =>
      this._currentTimeline[list].filter((k) => {
        const a = k.anchor;
        return a.type === "point" && a.track === track && a.id === id && (a.moment || !moments);
      }),
    );
  }

  /** Before a point goes away: what depends on it gets a time of its own. */
  _release(track, k, moments = false) {
    const dependents = this._dependents(track, k.id, moments);
    for (const other of dependents) {
      const { moment, offset } = other.anchor;
      if (moment) {
        other.anchor = { type: "clock", minute: Math.round(this._minuteOf(other) ?? 720) };
      } else {
        other.anchor = clone(k.anchor);
        this._move(other, offset);
      }
    }
    if (dependents.length) {
      this._toast(`${dependents.length === 1 ? "1 point" : `${dependents.length} points`} depended on it and kept the same time.`);
    }
  }

  /** When a keyframe is on the shown day. */
  _minuteOf(k) {
    const day = this._evaluated[this._entry];
    for (const track of Object.keys(TRACKS)) {
      const list = isScene(k) ? "scenes" : track;
      if (!this._currentTimeline[list].includes(k)) continue;
      return day?.tracks[track].keyframes.find((item) => item.id === k.id && item.scene === isScene(k))?.minute;
    }
    return undefined;
  }

  /** Replace all points of a track. */
  _replaceTrack(track, keyframes) {
    const timeline = this._currentTimeline;
    for (const k of timeline[track]) {
      if (!keyframes.some((item) => item.id === k.id && item.look.type === k.look.type)) this._release(track, k);
    }
    timeline[track] = keyframes;
    this._unselect(track);
  }

  _setLook(track, k, kind) {
    const old = k.look;
    if (kind === old.type) return;
    if (old.type === "sun") this._release(track, k, true);
    const id = `${track}/${k.id}`;
    this._oldLooks = { ...(this._oldLooks?.id === id ? this._oldLooks : { id }), [old.type]: old };
    if (this._oldLooks[kind]) {
      k.look = this._oldLooks[kind];
    } else if (kind === "sun") {
      // The same curve as elsewhere in this track.
      const other = this._currentTimeline[track].find((item) => item !== k && isCurve(item));
      k.look = { type: "sun", settings: clone(other?.look.settings ?? {}) };
    } else {
      k.look = this._ownValue(track, this._minuteOf(k) ?? 720);
    }
  }

  /** What a track shows at a moment, as a value to start from. */
  _ownValue(track, minute) {
    const samples = this._evaluated[this._entry]?.samples || [];
    const index = Object.keys(TRACKS).indexOf(track);
    const sample = [...samples].reverse().find((s) => s.minute <= minute && !s.scenes[index]);
    const value =
      track === "brightness"
        ? clamp(Math.round(sample?.brightness ?? 50), 1, 100)
        : sample?.rgb && !sample.kelvin
          ? { rgb: sample.rgb }
          : { kelvin: sample?.kelvin ?? 2700 };
    return { type: "value", [track]: value, lights: {} };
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

  _addKeyframe(list, minute) {
    const scene = list === "scenes" && this._firstScene();
    if (list === "scenes" && !scene) {
      this._toast("There are no scenes in Home Assistant yet.");
      return;
    }
    const at = clamp(Math.round(minute / 5) * 5, 0, LAST);
    this._remember();
    const k = {
      id: newId(),
      name: "",
      anchor: { type: "clock", minute: at },
      transition: { type: scene ? "fade" : "blend", minutes: scene ? 5 : 0, easing: "linear" },
      auto_on: false,
      look: scene ? { type: "scene", entity_id: scene } : this._ownValue(list, at),
    };
    this._currentTimeline[list].push(k);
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
      ? "Delete this timeline? The lights then follow the sun curve of their settings again."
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
    this._selected = {};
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
      const draft = await this._hass.callWS({ type: `${API}import`, entry_id: entryId });
      this._remember();
      this._drafts[entryId] = draft;
      this._open(entryId);
    } catch (err) {
      this._toast(err.message);
    }
  }

  _open(entryId, group = null) {
    this._stopPreview();
    this._entry = entryId;
    this._timeline = this._activeTimeline(entryId)?.id ?? null;
    this._selected = {};
    this._active = this._drag = null;
    if (group) this._select(group.track, group.keyframe);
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
    // The sun curve is best shown as it is now.
    const selected = this._active && this._pointOf(this._active);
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
      if (button && !button.disabled) this._act(button.dataset.act, button.dataset, button.closest("[data-track]")?.dataset.track);
    });
    root.addEventListener("input", (event) => this._input(event.target, false));
    root.addEventListener("change", (event) => this._input(event.target, true));
    root.addEventListener("pointerdown", (event) => this._pointerDown(event));
    root.addEventListener("dblclick", (event) => {
      const chart = event.target.closest(`[data-chart="${CSS.escape(this._entry || "")}"]`);
      if (chart && !event.target.closest(".handle")) {
        const track = event.clientY - chart.getBoundingClientRect().top < this._scale.middle ? "brightness" : "color";
        this._addKeyframe(track, this._minuteAt(chart, event));
      }
    });
    root.addEventListener("keydown", (event) => this._keyDown(event));
  }

  _minuteAt(chart, event) {
    const { left, right, width } = this._scale;
    const x = event.clientX - chart.getBoundingClientRect().left;
    return clamp(((x - left) / (width - left - right)) * 1440, 0, LAST);
  }

  _act(act, data, track) {
    const by = Number(data.by);
    const actions = {
      menu: () =>
        this.dispatchEvent(new CustomEvent("hass-toggle-menu", { bubbles: true, composed: true })),
      house: () => {
        this._stopPreview();
        this._entry = this._active = this._drag = null;
        this._selected = {};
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
      more: () => (this._more = !this._more),
      "more-time": () => (this._moreTime = !this._moreTime),
      "curve-reset": () => {
        this._remember();
        if (data.scope === "shared") this._currentTimeline.sun = {};
        else this._curveOf(track).look.settings = {};
        this._render();
      },
      "share-settings": () => {
        this._remember();
        const { settings } = this._curveOf(track).look;
        for (const key of SHARED) delete settings[key];
        this._render();
      },
      "curve-time": () => {
        const k = this._curveOf(track);
        const moment = this._momentOf(track, k.id, this._active.moment);
        const fixed = this._curveValue(k, `${data.event}_time`) !== null;
        if (fixed === (data.kind === "clock")) return;
        this._remember();
        if (data.kind === "clock") {
          this._setCurve(k, `${data.event}_time`, `${clock(moment.minute)}:00`);
          this._setCurve(k, `${data.event}_offset`, 0);
        } else {
          this._setCurve(k, `${data.event}_time`, null);
        }
        this._render();
      },
      "track-curve": () => {
        this._remember();
        this._replaceTrack(track, [
          {
            id: "curve",
            name: "",
            anchor: { type: "clock", minute: 0 },
            transition: { type: "fade", minutes: 0, easing: "linear" },
            auto_on: false,
            look: { type: "sun", settings: {} },
          },
        ]);
        this._render();
      },
      "own-points": () => this._ownPoints(track),
      "start-over": async () => {
        const draft = await this._hass.callWS({ type: `${API}import`, entry_id: this._entry });
        this._remember();
        const { sun, brightness, color, scenes } = draft.timelines[0];
        Object.assign(this._currentTimeline, { sun, brightness, color, scenes });
        this._selected = {};
        this._active = null;
        this._render();
      },
      timeline: () => {
        this._timeline = data.id;
        this._selected = {};
        this._active = this._drag = null;
        this._render();
      },
      "add-timeline": () => this._addTimeline(),
      "delete-timeline": () => this._deleteTimeline(),
      day: () => this._toggleDay(Number(data.day)),
      show: () => this._toggleShow(),
      play: () => this._togglePlay(),
      add: () => {
        const { list } = data;
        const track = list === "scenes" ? "brightness" : list;
        if (list === "scenes") return this._addKeyframe(list, 1260);
        // Halfway the longest gap.
        const minutes = [0, ...(this._evaluated[this._entry]?.tracks[track].keyframes.map((k) => k.minute) || []), 1440];
        let best = 0;
        minutes.forEach((m, i) => {
          if (i && m - minutes[i - 1] > minutes[best + 1] - minutes[best]) best = i - 1;
        });
        return this._addKeyframe(list, (minutes[best] + minutes[best + 1]) / 2);
      },
      "copy-keyframe": () => {
        this._remember();
        const copy = { ...clone(this._current(track)), id: newId() };
        this._move(copy, 30);
        this._currentTimeline[track].push(copy);
        this._select(track, copy.id);
        this._render();
      },
      "delete-keyframe": () => {
        this._remember();
        const timeline = this._currentTimeline;
        const k = this._current(track);
        this._release(track, k);
        timeline[track] = timeline[track].filter((item) => item !== k);
        this._unselect(track);
        this._render();
      },
      anchor: () => this._setAnchor(track, data.kind),
      transition: () => {
        const t = this._current(track).transition;
        if (t.type === data.kind) return;
        this._remember();
        t.type = data.kind;
        if (data.kind === "fade" && !t.minutes) t.minutes = 30;
        this._render();
      },
      look: () => {
        this._remember();
        this._setLook(track, this._current(track), data.kind);
        this._render();
      },
      color: () => {
        this._remember();
        const { look } = this._current(track);
        const old = data.light === "all" ? look.color : look.lights[data.light];
        const value = data.kind === "kelvin" ? { kelvin: old.kelvin || 2700 } : { rgb: old.rgb || [255, 140, 60] };
        if (data.light === "all") look.color = value;
        else look.lights[data.light] = value;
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
      shift: () => this._changeTogether((k) => this._move(k, by)),
      dim: () =>
        this._changeTogether((k) => {
          if (!isValue(k)) return;
          const { look } = k;
          look.brightness = clamp(look.brightness + by, 1, 100);
          for (const id of Object.keys(look.lights)) look.lights[id] = clamp(look.lights[id] + by, 1, 100);
        }),
      warm: () =>
        this._changeTogether((k) => {
          if (!isValue(k)) return;
          for (const color of [k.look.color, ...Object.values(k.look.lights)]) {
            if (color.kelvin) color.kelvin = clamp(Math.round(1e6 / (1e6 / color.kelvin + by)), 1000, 10000);
          }
        }),
      "group-transition": () =>
        this._changeTogether((k) => {
          k.transition.type = data.kind;
          if (data.kind === "fade") k.transition.minutes = 30;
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
    const track = target.closest("[data-track]")?.dataset.track;
    if (target.dataset.own !== undefined) {
      if (!done) return;
      this._remember();
      const { look } = this._current(track);
      if (target.checked) look.lights[target.dataset.own] = clone(look[track]);
      else delete look.lights[target.dataset.own];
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
      return;
    }
    if (field === "light") {
      this._light = target.value || null;
      this._render();
      return;
    }
    if (field === "selection") {
      this._remember();
      this._draft.selection = target.value;
      this._render();
      return;
    }
    if (field === "timeline-name") {
      const name = target.value.trim();
      const taken = [AUTOMATIC, SUN_CURVE, ...this._draft.timelines.filter((t) => t !== this._currentTimeline).map((t) => t.name)];
      if (!name || taken.includes(name)) {
        this._toast("Choose another name.");
      } else {
        this._remember();
        if (this._draft.selection === this._currentTimeline.name) this._draft.selection = name;
        this._currentTimeline.name = name;
      }
      this._render();
      return;
    }
    if (field.startsWith("curve:")) {
      const [, key, type] = field.split(":");
      const k = track && track !== "scenes" ? this._curveOf(track) : null;
      const part = (name) => target.closest(".fields").querySelector(`[data-f="curve:${key}:${name}"]`);
      const within = (el) => clamp(Number(el.value) || 0, Number(el.min), Number(el.max));
      const value = {
        number: () => Math.round(within(target)),
        minutes: () => Math.round(within(target) * 60),
        offset: () => Math.round(within(part("offset")) * 60) * Number(part("side").value) || 0,
        side: () => Math.round(within(part("offset")) * 60) * Number(part("side").value) || 0,
        time: () => (target.value ? `${target.value.slice(0, 5)}:00` : null),
        choice: () => ({ true: true, false: false, "": null })[target.value] ?? (target.value || null),
      }[type]();
      this._remember();
      this._setCurve(k, key, value);
      this._render();
      return;
    }
    const [kind, light] = field.split(/:(.*)/);
    const low = target.min === "" || target.min === undefined ? -1e9 : Number(target.min);
    const high = target.max === "" || target.max === undefined ? 1e9 : Number(target.max);
    const number = clamp(Number(target.value) || 0, low, high);
    if (kind === "event") {
      if (target.value) this._setAnchor(track, target.value);
      return;
    }
    const near = (name) => target.closest(".fields")?.querySelector(`[data-f="${name}"]`);
    const change = (k) => {
      const { anchor } = k;
      const setValue = (value) => {
        if (light === "all") k.look[track] = value;
        else k.look.lights[light] = value;
      };
      const setNumber = () => setValue(track === "brightness" ? number : { kelvin: Math.round(number) });
      const setOffset = () => (anchor.offset = clamp(Math.round(Number(near("offset").value) || 0), 0, 720) * Number(near("side").value));
      const set = {
        name: () => (k.name = target.value.trim()),
        minute: () => (anchor.minute = parseClock(target.value) ?? anchor.minute),
        elevation: () => (anchor.elevation = number),
        offset: setOffset,
        side: setOffset,
        target: () => {
          const [other, id, moment] = JSON.parse(target.value);
          k.anchor = this._pointAnchor(track, k, { track: other, id, moment });
        },
        follow: () => (anchor.follow = number),
        earliest: () => (anchor.earliest = parseClock(target.value)),
        latest: () => (anchor.latest = parseClock(target.value)),
        minutes: () => (k.transition.minutes = number),
        easing: () => (k.transition.easing = target.value),
        auto_on: () => (k.auto_on = target.checked),
        scene: () => (k.look.entity_id = target.value),
        slide: setNumber,
        value: setNumber,
        rgb: () => setValue({ rgb: fromHex(target.value) }),
      };
      set[kind]();
    };
    if (slider) {
      // Its `change` event has the value of the last `input` event.
      if (done) return;
      this._edit(track, change, `${track}:${field}`);
      const out = this.shadowRoot.querySelector(`[data-out="${CSS.escape(field)}"]`);
      if (out) out.textContent = `${number}%`;
      const exact = target.parentElement.querySelector(`[data-f="value:${CSS.escape(light || "")}"]`);
      if (exact) exact.value = number;
      return;
    }
    this._remember();
    change(this._current(track));
    this._render();
  }

  /** Let the time of a point depend on something else; it keeps its time today. */
  _setAnchor(list, kind) {
    const k = this._current(list);
    const { anchor } = k;
    if ((anchor.type === "sun" ? anchor.event : anchor.type) === kind) return;
    const day = this._evaluated[this._entry];
    const minute = this._minuteOf(k) ?? 720;
    let changed;
    if (kind === "clock") {
      changed = { type: "clock", minute: Math.round(minute) };
    } else if (kind === "point") {
      const targets = this._targets(list, k);
      if (!targets.length) {
        this._toast("There is no other point to depend on yet.");
        return;
      }
      const nearest = targets.reduce((a, b) => (Math.abs(b.minute - minute) < Math.abs(a.minute - minute) ? b : a));
      changed = this._pointAnchor(list, k, nearest);
    } else {
      // Other events than sunrise and sunset start at the event itself.
      const at = day?.[kind];
      changed = {
        type: "sun",
        event: kind,
        elevation: 0,
        offset: at === undefined ? 0 : clamp(Math.round(minute - at), -720, 720),
        follow: 100,
        earliest: null,
        latest: null,
      };
    }
    this._remember();
    k.anchor = changed;
    this._render();
  }

  _pointAnchor(list, k, { track, id, moment }) {
    const target = this._targets(list, k).find((t) => t.track === track && t.id === id && t.moment === moment);
    const minute = this._minuteOf(k);
    const offset = target && minute !== undefined ? clamp(Math.round(minute - target.minute), -720, 720) : 0;
    return { type: "point", track, id, moment, offset };
  }

  /** Turn the sun curve of a track into points that can each be changed. */
  async _ownPoints(track) {
    const draft = this._draft;
    let result;
    try {
      result = await this._hass.callWS({
        type: `${API}points`,
        entry_id: this._entry,
        profile: draft,
        timeline_id: this._timeline,
        date: this._date,
        track,
      });
    } catch (err) {
      this._toast(err.message);
      return;
    }
    const { name, unit } = TRACKS[track];
    const question = `Turn the sun curve of the ${name.toLowerCase()} into ${result.keyframes.length} own points? This is an approximation: at most ${Math.round(result.difference)} ${unit} off on this day, and up to ${Math.round(result.difference_year)} ${unit} at some moments in other seasons. “Sun curve all day” goes back.`;
    if (!(await this._confirm(question, "Turn into points")) || this._draft !== draft) return;
    this._remember();
    this._replaceTrack(track, result.keyframes);
    this._currentTimeline.scenes = result.scenes;
    this._render();
  }

  // --- Dragging

  _pointerDown(event) {
    const handle = event.target.closest?.(".handle");
    if (!handle || event.button) return;
    const { list, id } = handle.dataset;
    if (!this._entry) {
      const { entry } = handle.dataset;
      this._group = { entry, timeline: this._activeTimeline(entry).id, track: list, keyframe: id };
      this._together.clear();
      this._render();
      return;
    }
    const active = { track: list, id, moment: handle.dataset.moment || null };
    const point = this._pointOf(active);
    if (!point) return;
    const wasSelected = this._isActive(active);
    const chart = handle.closest("[data-chart]");
    // On a touch screen a swipe scrolls, unless it starts on the selected point
    // or after holding a point for a moment.
    const touch = event.pointerType === "touch";
    const begin = { x: event.clientX, y: event.clientY, active: !touch || wasSelected };
    const pane = this._scale[list === "scenes" ? "brightness" : list];
    const perMinute = (this._scale.width - this._scale.left - this._scale.right) / 1440;
    const perUnit = (pane.bottom - pane.top) / (pane.high - pane.low);
    const track = TRACKS[list];
    const k = this._currentTimeline[list].find((item) => item.id === id);
    const before = clone({ k, sun: this._currentTimeline.sun });
    const moment = active.moment && this._momentOf(list, id, active.moment);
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
      if (point.sideways && point.vertical && !(axes.x && axes.y)) {
        if (!axes.x && Math.abs(dx) > far) axes = { ...axes, x: true, fromX: Math.sign(dx) * far };
        if (!axes.y && Math.abs(dy) > far) axes = { ...axes, y: true, fromY: Math.sign(dy) * far };
      }
      const fine = last.shift ? 1 : 5;
      let { minute, value } = point;
      if (axes.x) minute = clamp(Math.round((point.minute + (dx - axes.fromX) / perMinute) / fine) * fine, 0, LAST);
      if (axes.y) {
        const step = last.shift && list === "color" ? 10 : track.step;
        value = clamp(Math.round((point.value - (dy - axes.fromY) / perUnit) / step) * step, track.low, Math.min(track.high, pane.high));
      }
      // Start again from how it was, so that nothing adds up.
      const timeline = this._currentTimeline;
      const current = timeline[list].find((item) => item.id === id);
      Object.assign(current, clone(before.k));
      timeline.sun = clone(before.sun);
      if (moment) {
        if (axes.x) this._moveMoment(current, moment, minute - point.minute);
        if (axes.y) value = this._setLevel(current, moment.level, value);
      } else {
        if (axes.x) this._move(current, minute - point.minute);
        if (axes.y) this._setShownValue(list, current, value);
      }
      Object.assign(drag, { minute, value });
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
        const sideways = Math.abs(dx) >= Math.abs(dy);
        const possible = (point.sideways && point.vertical) || (sideways ? point.sideways : point.vertical);
        const hint = possible ? null : sideways ? "Moves up and down only" : "Moves in time only";
        axes = { x: point.sideways && (sideways || !point.vertical), y: point.vertical && (!sideways || !point.sideways), fromX: 0, fromY: 0 };
        this._remember();
        this._select(active.track, active.id, active.moment);
        this._drag = { key: this._key(active), track: list, minute: point.minute, value: point.value, hint };
        if (hint) setTimeout(() => this._drag && (this._drag.hint = null), 900);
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
        const timeline = this._currentTimeline;
        const moved = !same(before, { k: timeline[list].find((item) => item.id === id), sun: timeline.sun });
        if (!moved) kept.undo.pop();
        // It stays where it was dropped until the chart is calculated.
        this._drag = moved ? { ...this._drag, dropped: true } : null;
        this._render();
      } else if (e?.type === "pointerup" && !wasSelected) {
        this._select(active.track, active.id, active.moment);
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
    const { list, id, entry } = handle.dataset;
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      if (this._entry) this._select(list, id, handle.dataset.moment || null);
      else this._group = { entry, timeline: this._activeTimeline(entry).id, track: list, keyframe: id };
      this._render();
      return;
    }
    const [x, y] = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, 1], ArrowDown: [0, -1] }[event.key] || [];
    if (x === undefined || !this._entry) return;
    event.preventDefault();
    const active = { track: list, id, moment: handle.dataset.moment || null };
    const point = this._pointOf(active);
    if (!point) return;
    if ((x && !point.sideways) || (y && !point.vertical)) {
      this._toast(point.sideways ? "This point moves in time only." : point.vertical ? "This point moves up and down only." : "This point can’t be moved.");
      return;
    }
    this._select(list, id, active.moment);
    this._remember(`keys:${this._key(active)}`);
    const k = this._current(list);
    const minutes = x * (event.shiftKey ? 1 : 5);
    const track = TRACKS[list];
    const level = y && clamp(Math.round(point.value + y * (event.shiftKey ? track.step : track.key)), track.low, track.high);
    if (active.moment) {
      const moment = this._momentOf(list, id, active.moment);
      if (x) this._moveMoment(k, moment, minutes);
      else this._setLevel(k, moment.level, level);
    } else if (x) {
      this._move(k, minutes);
    } else {
      this._setShownValue(list, k, level);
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
