/**
 * Timeline editor for Adaptive Lighting.
 *
 * A plain web component without dependencies or a build step: this file is what
 * the browser loads. All calculations are done by the integration
 * (`timeline.py`) through websocket commands, so the chart always shows what
 * the lights will do.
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
};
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
const isLight = (keyframe) => keyframe.look.type === "light";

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
.handle { cursor:grab; }
.handle.dragging { cursor:grabbing; }
.handle circle, .handle rect.knob { stroke:var(--card-background-color); stroke-width:2; }
.handle .ring { fill:none; stroke:var(--primary-color); stroke-width:3; }
.handle line { stroke:var(--secondary-text-color); stroke-dasharray:3 3; }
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
.moments { display:flex; flex-wrap:wrap; gap:4px 14px; margin-top:8px; }
.moments b { font-weight:500; color:var(--primary-text-color); font-variant-numeric:tabular-nums; }
details summary { cursor:pointer; padding:12px 0 8px; color:var(--primary-color); border-top:1px solid var(--divider-color); }
.handle path { stroke:var(--card-background-color); stroke-width:1.5; fill:var(--primary-text-color); }
.handle line.tick { stroke-dasharray:2 3; stroke-opacity:.6; }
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
    this._keyframe = null;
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

  get _currentKeyframe() {
    return this._currentTimeline?.keyframes.find((k) => k.id === this._keyframe);
  }

  /** Without a choice, show the settings of the sun curve, if there is one. */
  _selectCurve() {
    if (!this._currentKeyframe) this._keyframe = this._currentTimeline?.keyframes.find(isCurve)?.id ?? null;
  }

  /** Whether the timeline is nothing but the sun curve, all day. */
  _onlyCurve(timeline) {
    return timeline.keyframes.length === 1 && isCurve(timeline.keyframes[0]);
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
    this._lastKey = null;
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

  /** Calculate a profile's day; the newest request wins. */
  async _evaluate(entryId) {
    if (this._busy[entryId]) {
      this._busy[entryId] = "again";
      return;
    }
    const timeline = entryId === this._entry ? this._currentTimeline : this._activeTimeline(entryId);
    if (!timeline) return;
    this._busy[entryId] = "busy";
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
      this._problem = null;
    } catch (err) {
      this._problem = err.message;
    }
    const again = this._busy[entryId] === "again";
    this._busy[entryId] = null;
    if (again) {
      this._evaluate(entryId);
      return;
    }
    this._drawChart(entryId);
    if (entryId === this._entry) {
      this._drawTimes();
      if (this._preview && !this._playing) this._showOnLights();
    }
  }

  // --- Rendering

  _render() {
    const root = this.shadowRoot;
    const focused = root.activeElement?.dataset.f;
    root.innerHTML = `<style>${STYLE}</style>${this._header()}<main>${this._body()}</main><dialog></dialog>`;
    if (focused) root.querySelector(`[data-f="${CSS.escape(focused)}"]`)?.focus();
    if (!this._profiles) return;
    this._renderStatus();
    this._drawCharts();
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

  _find({ entry, timeline, keyframe }) {
    return this._drafts[entry]?.timelines
      .find((t) => t.id === timeline)
      ?.keyframes.find((k) => k.id === keyframe);
  }

  /** Keyframes of other profiles at the same moment. */
  _matches() {
    const { anchor } = this._find(this._group);
    const matches = [];
    for (const p of this._profiles) {
      const timeline = this._activeTimeline(p.entry_id);
      if (!timeline || p.entry_id === this._group.entry) continue;
      for (const k of timeline.keyframes) {
        if (isCurve(k)) continue;
        const equal =
          anchor.type === "clock"
            ? k.anchor.type === "clock" && Math.abs(k.anchor.minute - anchor.minute) < 1
            : k.anchor.event === anchor.event && k.anchor.elevation === anchor.elevation;
        if (equal) {
          matches.push({ entry: p.entry_id, timeline: timeline.id, keyframe: k.id, name: p.name });
        }
      }
    }
    return matches;
  }

  _togetherCard() {
    if (!this._group || !this._find(this._group)) {
      return '<div class="card muted">Select a keyframe to change it here, together with the same moment in other rooms.</div>';
    }
    const matches = this._matches();
    const name = this._profiles.find((p) => p.entry_id === this._group.entry).name;
    const k = this._find(this._group);
    if (isCurve(k)) {
      return `<div class="card"><h2>${esc(name)}: ${esc(this._describe(k))}</h2>
        <button data-act="edit-group">Edit in the room</button></div>`;
    }
    return `<div class="card">
      <h2>${esc(name)}: ${esc(this._describe(k))}</h2>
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
        <button data-act="dim" data-by="-5">Dimmer</button>
        <button data-act="dim" data-by="5">Brighter</button>
        <button data-act="warm" data-by="15">Warmer</button>
        <button data-act="warm" data-by="-15">Cooler</button>
      </div>
      <div class="row">
        <button data-act="group-transition" data-kind="blend">Blend from the previous</button>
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

  _describe(k) {
    if (k.name) return k.name;
    if (isCurve(k)) return "Sun curve";
    const a = k.anchor;
    if (a.type === "clock") return clock(a.minute);
    const offset = a.offset
      ? ` ${a.offset > 0 ? "+" : "−"}${Math.abs(Math.round(a.offset))} min`
      : "";
    return `${EVENTS[a.event]}${offset}`;
  }

  _profileView() {
    this._selectCurve();
    const draft = this._draft;
    if (!draft) {
      return `<div class="card">
        <p>These lights follow the sun curve of their Adaptive Lighting settings. A new timeline
        does exactly the same. You can then change the curve here, or add your own moments.</p>
        <button class="on" data-act="import" data-entry="${esc(this._entry)}">Create timeline</button>
        <div class="row" data-status="${esc(this._entry)}"></div></div>`;
    }
    const timeline = this._currentTimeline;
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
          ${this._onlyCurve(timeline) ? "" : '<button data-act="start-over" title="One sun curve with the settings of the profile">Start over with the sun curve</button>'}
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
          <button data-act="add-keyframe">Add keyframe</button>
        </div>
        <div class="chart row" data-chart="${esc(this._entry)}"></div>
        <div class="moments muted" data-moments></div>
        <div class="muted" data-notes></div>
      </div>
      ${this._currentKeyframe ? this._keyframeView() : '<div class="card muted">Select a keyframe in the chart, or add one. Double-click an empty spot to add one there.</div>'}`;
  }

  _keyframeView() {
    const k = this._currentKeyframe;
    const a = k.anchor;
    const sun = a.type === "sun";
    const t = k.transition;
    const fade = t.type === "fade";
    const height = sun && (a.event === "rising" || a.event === "setting");
    // One curve for the whole day has no moment or transition of its own.
    if (this._onlyCurve(this._currentTimeline)) return `<div class="card">${this._curveView(k)}</div>`;
    const limit = (key, label) =>
      `<label>${label} <input type="time" data-f="${key}" value="${a[key] === null ? "" : clock(a[key])}"></label>`;
    return `<div class="columns">
      <div class="card">
        <div class="row">
          <input type="text" class="grow" data-f="name" aria-label="Name of the keyframe" maxlength="64" placeholder="${esc(this._describe({ ...k, name: "" }))}" value="${esc(k.name)}">
          <button data-act="copy-keyframe">Copy</button>
          <button class="danger" data-act="delete-keyframe" ${this._currentTimeline.keyframes.length > 1 ? "" : "disabled"}>Delete</button>
        </div>
        <div class="row"><span class="label">Moment</span>
          <span class="seg">
            <button data-act="anchor" data-kind="clock" class="${sun ? "" : "on"}">Clock</button>
            <button data-act="anchor" data-kind="sun" class="${sun ? "on" : ""}">Sun</button>
          </span>
          ${sun ? "" : `<input type="time" data-f="minute" aria-label="Time" value="${clock(a.minute)}">`}
          <span class="muted" data-time></span>
        </div>
        ${
          sun
            ? `<div class="row"><span class="label">Follows</span>
                <select data-f="event" aria-label="Sun event">${Object.entries(EVENTS)
                  .map(([id, name]) => `<option value="${id}" ${id === a.event ? "selected" : ""}>${name}</option>`)
                  .join("")}</select>
                ${height ? `<input type="number" data-f="elevation" aria-label="Height in degrees" min="-18" max="60" step="0.5" value="${a.elevation}">°` : ""}
              </div>
              <div class="row"><span class="label">Offset</span>
                <input type="number" data-f="offset" aria-label="Offset in minutes" min="-720" max="720" step="5" value="${Math.round(a.offset)}"> min
              </div>
              <div class="row"><span class="label">Seasons</span>
                <input type="range" data-f="follow" aria-label="How much the time changes with the seasons" min="0" max="100" step="5" value="${a.follow}">
                <span class="value" data-out="follow">${a.follow}%</span></div>
              <div class="row"><span class="label">Limits</span>
                ${limit("earliest", "Not before")} ${limit("latest", "Not after")}</div>
              <div class="row"><div class="grow" data-year></div></div>`
            : ""
        }
        <div class="row"><span class="label">Transition</span>
          <span class="seg">
            <button data-act="transition" data-kind="blend" class="${fade ? "" : "on"}" ${isScene(k) ? "disabled" : ""}>Blend</button>
            <button data-act="transition" data-kind="fade" class="${fade ? "on" : ""}">Fade</button>
          </span>
          ${
            fade
              ? `<label>in the last <input type="number" data-f="minutes" min="0" max="100" step="1" value="${t.minutes}"> min</label>`
              : '<span class="muted">gradually from the previous keyframe (at most 30 min after a scene or the sun curve)</span>'
          }
        </div>
        ${
          isScene(k)
            ? ""
            : `<div class="row"><span class="label">Pace</span><select data-f="easing" aria-label="Pace of the transition">${Object.entries(
                EASINGS,
              )
                .map(([id, name]) => `<option value="${id}" ${id === t.easing ? "selected" : ""}>${name}</option>`)
                .join("")}</select></div>`
        }
        <label class="row"><input type="checkbox" data-f="auto_on" ${k.auto_on ? "checked" : ""}>
          Turn on the lights when this starts</label>
      </div>
      <div class="card">
        <div class="row"><span class="label">Lights show</span>
          <span class="seg">
            <button data-act="look" data-kind="light" class="${isLight(k) ? "on" : ""}">Own values</button>
            <button data-act="look" data-kind="scene" class="${isScene(k) ? "on" : ""}">Scene</button>
            <button data-act="look" data-kind="sun" class="${isCurve(k) ? "on" : ""}">Sun curve</button>
          </span></div>
        ${isScene(k) ? this._sceneView(k) : isCurve(k) ? this._curveView(k) : this._lightsView(k)}
      </div></div>`;
  }

  /** A setting of the sun curve: its own value, or that of the profile. */
  _curveValue(k, key) {
    return key in k.look.settings ? k.look.settings[key] : this._profile.curve[key];
  }

  /** Change a setting of the sun curve; the value of the profile isn't kept. */
  _setCurve(k, key, value) {
    if (same(value, this._profile.curve[key])) delete k.look.settings[key];
    else k.look.settings[key] = value;
  }

  _curveView(k) {
    const get = (key) => this._curveValue(k, key);
    const changed = Object.keys(k.look.settings).length;
    const number = (key, label, unit, { min = 0, max = 100, step = 1 } = {}) =>
      `<label>${label} <input type="number" data-f="curve:${key}:number" min="${min}" max="${max}" step="${step}" value="${get(key)}"> ${unit}</label>`;
    const minutes = (key, label, after = "min") =>
      `<label>${label} <input type="number" data-f="curve:${key}:minutes" min="0" max="720" step="5" value="${Math.round(get(key) / 6) / 10}"> ${after}</label>`;
    const time = (key, label) =>
      `<label>${label} <input type="time" data-f="curve:${key}:time" value="${(get(key) || "").slice(0, 5)}"></label>`;
    const choice = (key, options, label) =>
      `<select data-f="curve:${key}:choice" aria-label="${label}">${options
        .map(([value, name]) => `<option value="${esc(value)}" ${String(get(key) ?? "") === value ? "selected" : ""}>${esc(name)}</option>`)
        .join("")}</select>`;
    const offset = (key, event) =>
      `<label>Starts <input type="number" data-f="curve:${key}:offset" min="0" max="720" step="5" value="${Math.abs(Math.round(get(key) / 6) / 10)}"> min</label>
       <select data-f="curve:${key}:side" aria-label="Before or after ${event}">
         <option value="-1">before ${event}</option><option value="1" ${get(key) > 0 ? "selected" : ""}>after ${event}</option></select>`;
    const row = (label, keys, content) =>
      `<div class="setting ${keys.some((key) => key in k.look.settings) ? "changed" : ""}"><span class="label">${label}</span><div class="fields">${content}</div></div>`;
    const percent = { min: 1 };
    const kelvin = { min: 1000, max: 10000, step: 50 };
    const night = get("transition_until_sleep");
    const scenes = this._sceneOptions(get("sleep_mode_scene"));
    const evening = get("evening_brightness") > 0 || get("evening_color_temp") > 0;
    const ramp = get("brightness_mode") !== "default";
    const late = get("transition_until_sleep_after_ramp");
    return `<div class="row"><h2 class="grow" style="margin:0">Sun curve</h2>
        <button data-act="curve-reset" ${changed ? "" : "disabled"}>Use the profile’s settings</button></div>
      <p class="muted">${
        changed
          ? `Differs from the settings of the profile at the marked places.`
          : "Does exactly what the settings of the profile say."
      }</p>
      ${row("Brightness", ["min_brightness", "max_brightness"], number("min_brightness", "Lowest", "%", percent) + number("max_brightness", "Highest", "%", percent))}
      ${row("Color", ["min_color_temp", "max_color_temp"], number("min_color_temp", "Warmest", "K", kelvin) + number("max_color_temp", "Coolest", "K", kelvin))}
      ${row(
        "Shape",
        ["brightness_mode", "brightness_mode_time_light", "brightness_mode_time_dark"],
        choice("brightness_mode", Object.entries(MODES), "Shape of the brightness") +
          (ramp ? minutes("brightness_mode_time_light", "From", "min before sunset") : "") +
          (ramp || (night && late)
            ? minutes("brightness_mode_time_dark", ramp ? "to" : "Dimming takes", ramp ? "min after" : "min after sunset")
            : ""),
      )}
      ${row("Sunset", ["min_sunset_time", "max_sunset_time"], time("min_sunset_time", "Not before") + time("max_sunset_time", "Not after"))}
      ${row(
        "Evening",
        ["evening_brightness", "evening_color_temp", "evening_offset", "evening_duration"],
        number("evening_brightness", "Brightness", "% (0: off)") +
          number("evening_color_temp", "Color", "K (0: off)", { min: 0, max: 10000, step: 50 }) +
          (evening ? offset("evening_offset", "the real sunset") + minutes("evening_duration", "Takes") : ""),
      )}
      ${row(
        "Night",
        ["transition_until_sleep", "transition_until_sleep_after_ramp", "sleep_mode_scene", "sleep_mode_scene_transition"],
        choice("transition_until_sleep", [["false", "Stay at the lowest values"], ["true", "Start a scene, or go toward the sleep settings"]], "At night") +
          (night
            ? `<select data-f="curve:sleep_mode_scene:choice" aria-label="Scene at night">
                <option value="">No scene: the sleep settings</option>${scenes}</select>` +
              choice("transition_until_sleep_after_ramp", [["false", "From sunset"], ["true", "When dimming is finished"]], "Start of the night") +
              (get("sleep_mode_scene") ? minutes("sleep_mode_scene_transition", "Fades in during") : "")
            : ""),
      )}
      <details ${this._more ? "open" : ""}><summary data-act="more">More: sunrise, fixed times, shape of the color</summary>
      ${row("Sunrise", ["min_sunrise_time", "max_sunrise_time"], time("min_sunrise_time", "Not before") + time("max_sunrise_time", "Not after"))}
      ${row("Fixed times", ["sunrise_time", "sunset_time"], time("sunrise_time", "Sunrise") + time("sunset_time", "Sunset"))}
      ${row(
        "Move",
        ["sunrise_offset", "sunset_offset"],
        ["sunrise", "sunset"]
          .map((event) => offset(`${event}_offset`, `the real ${event}`).replace("Starts", event === "sunrise" ? "Sunrise" : "Sunset"))
          .join(""),
      )}
      ${row(
        "Shape of the color",
        ["color_temp_mode", "color_temp_mode_time_light", "color_temp_mode_time_dark"],
        choice("color_temp_mode", Object.entries(COLOR_MODES), "Shape of the color") +
          (get("color_temp_mode") === "default"
            ? ""
            : minutes("color_temp_mode_time_light", "From", "min before sunset") + minutes("color_temp_mode_time_dark", "to", "min after")),
      )}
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
      <p class="muted">The lights keep this scene until the next keyframe. Lights that are off stay off and get
      the scene when they turn on. Manually controlled lights are left alone.</p>`;
  }

  _lightsView(k) {
    const lights = this._profile.lights;
    const row = (id, name, values, own) => {
      const kelvin = values.color.kelvin;
      const key = id || "all";
      return `<div class="light">
        <div class="row"><strong class="grow">${esc(name)}</strong>
          ${
            id
              ? `<label class="row"><input type="checkbox" data-own="${esc(id)}" ${own ? "checked" : ""}>Own setting</label>`
              : ""
          }</div>
        ${
          id && !own
            ? ""
            : `<div class="row"><span class="label">Brightness</span>
                <input type="range" min="1" max="100" data-f="brightness:${esc(key)}" aria-label="Brightness of ${esc(name)}" value="${values.brightness}">
                <span class="value" data-out="brightness:${esc(key)}">${Math.round(values.brightness)}%</span></div>
              <div class="row"><span class="seg">
                  <button data-act="color" data-light="${esc(key)}" data-kind="kelvin" class="${kelvin ? "on" : ""}">White</button>
                  <button data-act="color" data-light="${esc(key)}" data-kind="rgb" class="${kelvin ? "" : "on"}">Color</button></span>
                ${
                  kelvin
                    ? `<input class="temp" type="range" min="1000" max="6500" step="50" data-f="kelvin:${esc(key)}" aria-label="Color temperature of ${esc(name)}" value="${kelvin}">
                       <span class="value" data-out="kelvin:${esc(key)}">${kelvin} K</span>`
                    : `<input type="color" data-f="rgb:${esc(key)}" aria-label="Color of ${esc(name)}" value="${toHex(values.color.rgb)}">`
                }</div>`
        }</div>`;
    };
    return `<div class="lights">${
      row(null, lights.length > 1 ? "All lights" : this._lightName(lights[0]), k.look, true) +
      (lights.length > 1
        ? lights
            .map((id) => row(id, this._lightName(id), k.look.lights[id] || k.look, id in k.look.lights))
            .join("")
        : "")
    }</div>${
      this._currentTimeline.keyframes.some(isCurve)
        ? '<p class="muted">The lights keep this until the next keyframe. To go back to the sun curve sooner, add a keyframe and choose Sun curve there.</p>'
        : ""
    }`;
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
    if (!element || !day) return;
    const big = entryId === this._entry;
    const timeline = this._drafts[entryId]?.timelines.find((t) => t.id === day.timeline);
    if (!timeline) return;
    const width = element.clientWidth || 600;
    const height = big ? 260 : 34;
    const left = big ? 34 : 6;
    const right = big ? 12 : 6;
    const labels = big && width >= 700 && day.moments.length;
    const top = big ? (labels ? 52 : 22) : 2;
    const bottom = big ? height - 24 : height - 2;
    const x = (minute) => left + (minute / 1440) * (width - left - right);
    const y = (brightness) => bottom - (brightness / 100) * (bottom - top);
    this._scale = big ? { left, right, top, bottom, width } : this._scale;
    const out = [];
    const clip = `clip-${entryId}`;
    if (big) {
      for (const value of [0, 25, 50, 75, 100]) {
        out.push(`<line class="grid" x1="${left}" x2="${width - right}" y1="${y(value)}" y2="${y(value)}"/>
          <text x="${left - 6}" y="${y(value) + 4}" text-anchor="end">${value}%</text>`);
      }
      const step = width < 600 ? 6 : 3;
      for (let hour = 0; hour <= 24; hour += step) {
        out.push(`<line class="grid" x1="${x(hour * 60)}" x2="${x(hour * 60)}" y1="${top}" y2="${bottom}"/>
          <text x="${x(hour * 60)}" y="${height - 8}" text-anchor="middle">${hour}:00</text>`);
      }
      for (const [event, symbol] of [["sunrise", "☀↑"], ["sunset", "☀↓"]]) {
        out.push(`<text x="${x(day[event])}" y="14" text-anchor="middle">${symbol} ${clock(day[event])}</text>`);
      }
    } else {
      out.push(`<clipPath id="${esc(clip)}"><rect x="${left}" y="${top}" width="${width - left - right}" height="${bottom - top}" rx="8"/></clipPath>`);
    }
    // The light itself: one strip per sample in the color it has.
    const { samples } = day;
    const strips = [];
    const lines = [];
    for (let i = 0; i < samples.length; i += 1) {
      const a = samples[i];
      const b = samples[i + 1] || { ...a, minute: 1440 };
      const x1 = x(a.minute);
      const x2 = x(b.minute);
      if (a.scene) {
        // One area for the whole scene.
        while (samples[i + 1]?.scene === a.scene) i += 1;
        const x2 = x(samples[i + 1]?.minute ?? 1440);
        strips.push(`<rect x="${x1}" y="${top}" width="${x2 - x1}" height="${bottom - top}" fill="${css(a.rgb)}" fill-opacity=".45"/>`);
      } else if (big) {
        const end = b.scene ? a.brightness : b.brightness;
        lines.push(`<line x1="${x1}" y1="${y(a.brightness)}" x2="${x2}" y2="${y(end)}" stroke="var(--primary-text-color)" stroke-opacity=".55" stroke-width="1.5"/>`);
        strips.push(`<polygon points="${x1},${bottom} ${x1},${y(a.brightness)} ${x2},${y(end)} ${x2},${bottom}" fill="${css(a.rgb)}" fill-opacity=".85"/>`);
      } else {
        strips.push(`<rect x="${x1}" y="${top}" width="${x2 - x1}" height="${bottom - top}" fill="${css(a.rgb)}" fill-opacity="${0.15 + (0.85 * a.brightness) / 100}"/>`);
      }
    }
    out.push(big ? `<g shape-rendering="crispEdges">${strips.join("")}</g>` : `<rect x="${left}" y="${top}" width="${width - left - right}" height="${bottom - top}" rx="8" fill="#26221d"/><g shape-rendering="crispEdges" clip-path="url(#${esc(clip)})">${strips.join("")}</g>`);
    if (big) out.push(lines.join(""), this._sceneLabels(samples, x, top));
    const line = (cls, minute) =>
      `<line class="${cls}" x1="${x(minute)}" x2="${x(minute)}" y1="${top}" y2="${bottom}"/>`;
    const now = this._nowMinute();
    if (now !== null) out.push(line("now", now));
    if (big && this._playing) out.push(line("play", this._playing.minute));
    if (big) out.push(this._momentHandles(day, { x, y, top, bottom, width, labels }));
    for (const { id, minute, start } of day.keyframes) {
      const k = timeline.keyframes.find((item) => item.id === id);
      // A curve that goes on all day has no moment to show.
      if (!k || this._onlyCurve(timeline)) continue;
      const scene = isScene(k);
      const cx = x(minute);
      const at = samples.find((s) => s.minute >= minute) || samples[samples.length - 1];
      const hidden = scene || (isCurve(k) && at.scene);
      const values = isCurve(k) ? { brightness: at.brightness ?? 0, color: {} } : big ? this._shown(k) : k.look;
      const cy = big ? (hidden ? top + 12 : y(values.brightness)) : (top + bottom) / 2;
      const selected = big ? id === this._keyframe : this._group?.entry === entryId && this._group.keyframe === id;
      const label = `${this._describe(k)}, ${clock(minute)}, ${scene ? this._sceneName(k.look.entity_id) : `${Math.round(values.brightness)}%`}`;
      const sample = samples.find((s) => s.minute >= minute && !s.scene === !scene) || samples[0];
      const r = big ? 9 : 6;
      out.push(`<g class="handle" tabindex="0" role="button" aria-label="${esc(label)}" data-entry="${esc(entryId)}" data-kf="${esc(id)}">
        <title>${esc(label)}</title>
        ${big ? `<line x1="${cx}" x2="${cx}" y1="${top}" y2="${bottom}"/>` : ""}
        ${big && k.transition.type === "fade" && minute - start > 1 ? `<rect x="${x(start)}" y="${bottom + 2}" width="${cx - x(start)}" height="4" rx="2" fill="var(--primary-color)"/>` : ""}
        <circle cx="${cx}" cy="${cy}" r="20" fill="transparent" style="stroke:none"/>
        ${selected ? `<circle class="ring" style="stroke:var(--primary-color);stroke-width:3" cx="${cx}" cy="${cy}" r="${r + 4}"/>` : ""}
        ${
          scene
            ? `<rect class="knob" x="${cx - r}" y="${cy - r}" width="${2 * r}" height="${2 * r}" rx="3" fill="${css(sample.rgb)}" stroke="#555"/>`
            : `<circle cx="${cx}" cy="${cy}" r="${r}" fill="${css(values.color.rgb || sample.rgb)}" style="stroke:#555"/>`
        }</g>`);
    }
    const active = this.shadowRoot.activeElement?.dataset;
    const focused = active?.kf;
    const focusedMoment = active?.moment;
    element.innerHTML = `<svg viewBox="0 0 ${width} ${height}" height="${height}">${out.join("")}</svg>`;
    if (focused && focused === this._keyframe) {
      element.querySelector(`[data-kf="${CSS.escape(focused)}"]`)?.focus({ preventScroll: true });
    } else if (focusedMoment) {
      element.querySelector(`[data-moment="${CSS.escape(focusedMoment)}"]`)?.focus({ preventScroll: true });
    }
  }

  /** The moments of the sun curve, which can be dragged to change a setting. */
  _momentHandles(day, { x, y, top, bottom, width, labels }) {
    const ends = [0, 0]; // Where the texts in both rows end.
    return day.moments
      .map(({ keyframe, kind, minute }) => {
        const sample = [...day.samples].reverse().find((s) => s.minute <= minute + 1) || day.samples[0];
        const cx = x(minute);
        const cy = sample.scene || kind === "scene" ? top + 12 : y(sample.brightness);
        const text = `${clock(minute)} ${MOMENTS[kind]}`;
        const half = text.length * 2.9;
        const middle = clamp(cx, half, width - half);
        const row = labels ? ends.findIndex((end) => middle - half > end + 6) : -1;
        if (row >= 0) ends[row] = middle + half;
        return `<g class="handle" tabindex="0" role="button" aria-label="${esc(text)}" data-curve="${esc(keyframe)}" data-moment="${esc(kind)}">
          <title>${esc(text)}</title>
          <line class="tick" x1="${cx}" x2="${cx}" y1="${row >= 0 ? top - 18 + row * 13 + 3 : top}" y2="${bottom}"/>
          <circle cx="${cx}" cy="${cy}" r="14" fill="transparent" style="stroke:none"/>
          <path d="M${cx},${cy - 7}l7,7l-7,7l-7,-7z"/>
          ${row >= 0 ? `<text x="${middle}" y="${top - 18 + row * 13}" text-anchor="middle">${esc(text)}</text>` : ""}</g>`;
      })
      .join("");
  }

  /** Move a moment of the sun curve by changing the setting behind it. */
  _moveMoment(k, moment, minutes) {
    const { option, value, step } = moment;
    if (typeof value === "string") {
      this._setCurve(k, option, `${clock(clamp(parseClock(value) + minutes, 0, LAST))}:00`);
    } else {
      const moved = value + minutes * step;
      this._setCurve(k, option, option.endsWith("offset") ? moved : Math.max(0, moved));
    }
  }

  /** The values of a keyframe for what the chart shows: all lights or one. */
  _shown(keyframe) {
    return keyframe.look.lights?.[this._light] || keyframe.look;
  }

  _sceneName(id) {
    return this._hass.states[id]?.attributes.friendly_name || id;
  }

  _sceneLabels(samples, x, top) {
    const labels = [];
    let begin = null;
    samples.forEach((sample, i) => {
      if (sample.scene && begin?.scene !== sample.scene) begin = sample;
      const following = samples[i + 1];
      if (begin && following?.scene !== begin.scene) {
        const end = following ? following.minute : 1440;
        const room = x(end) - x(begin.minute);
        const name = this._sceneName(begin.scene);
        if (room > name.length * 6.5) {
          labels.push(`<text x="${(x(begin.minute) + x(end)) / 2}" y="${top + 60}" text-anchor="middle" style="fill:var(--primary-text-color)">${esc(name)}</text>`);
        }
        begin = null;
      }
    });
    return labels.join("");
  }

  /** The texts that depend on the calculation. */
  _drawTimes() {
    const day = this._evaluated[this._entry];
    const root = this.shadowRoot;
    const notes = root.querySelector("[data-notes]");
    if (!day || !notes) return;
    const list = root.querySelector("[data-moments]");
    if (list) {
      list.innerHTML = day.moments
        .map(({ kind, minute }) => `<span><b>${clock(minute)}</b> ${esc(MOMENTS[kind])}</span>`)
        .join("");
    }
    const current = day.keyframes.find((k) => k.id === this._keyframe);
    const time = root.querySelector("[data-time]");
    if (time && current && this._currentKeyframe.anchor.type === "sun") {
      const [low, high] = current.span;
      time.textContent = `${clock(current.minute)} on this day; ${clock(low)}–${clock(high)} in the year`;
    }
    const names = day.overlaps.map((id) => {
      const k = this._currentTimeline.keyframes.find((item) => item.id === id);
      return k ? `“${this._describe(k)}”` : "";
    });
    notes.innerHTML = this._problem
      ? `<span class="warn">${esc(this._problem)}</span>`
      : names.length
        ? `<span class="warn">${esc(names.join(", "))} meets the next keyframe in part of the year. It then stays just before it. Limits or less change with the seasons prevent this.</span>`
        : "";
  }

  async _drawYear() {
    const k = this._currentKeyframe;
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
  _edit(change, key) {
    this._remember(key);
    change(this._currentKeyframe);
    this._updateHeader();
    this._evaluate(this._entry);
    this._drawYear();
  }

  _move(keyframe, minutes) {
    const a = keyframe.anchor;
    if (a.type === "clock") a.minute = clamp(a.minute + minutes, 0, LAST);
    else a.offset = clamp(Math.round(a.offset + minutes), -720, 720);
  }

  _setLook(keyframe, kind) {
    const old = keyframe.look;
    if (kind === old.type) return;
    this._oldLooks = { ...(this._oldLooks?.id === keyframe.id ? this._oldLooks : { id: keyframe.id }), [old.type]: old };
    const kept = this._oldLooks[kind];
    if (kept) {
      keyframe.look = kept;
    } else if (kind === "sun") {
      // The same curve as elsewhere in this timeline.
      const other = this._currentTimeline.keyframes.find((k) => k !== keyframe && isCurve(k));
      keyframe.look = { type: "sun", settings: clone(other?.look.settings ?? {}) };
    } else if (kind === "light") {
      keyframe.look = { type: "light", brightness: 50, color: { kelvin: 2700 }, lights: {} };
    } else {
      const scenes = Object.keys(this._hass.states).filter((id) => id.startsWith("scene.")).sort();
      // Preferably one with these lights, or the members of a light group.
      const lights = this._profile.lights.flatMap((id) => {
        const { entity_id: members, group_entities: device } = this._hass.states[id]?.attributes || {};
        return [id, ...(members || []), ...(device || [])];
      });
      const first =
        scenes.find((id) => this._hass.states[id].attributes.entity_id?.some((e) => lights.includes(e))) || scenes[0];
      if (!first) {
        this._toast("There are no scenes in Home Assistant yet.");
        return;
      }
      keyframe.look = { type: "scene", entity_id: first };
    }
    if (kind === "scene" && keyframe.transition.type === "blend") {
      keyframe.transition = { type: "fade", minutes: 5, easing: "linear" };
    }
  }

  _addKeyframe(minute) {
    const timeline = this._currentTimeline;
    const at = clamp(Math.round(minute / 5) * 5, 0, LAST);
    const samples = this._evaluated[this._entry]?.samples || [];
    const sample = [...samples].reverse().find((s) => s.minute <= at && !s.scene);
    this._remember();
    const keyframe = {
      id: newId(),
      name: "",
      anchor: { type: "clock", minute: at },
      transition: { type: "blend", minutes: 0, easing: "linear" },
      auto_on: false,
      look: {
        type: "light",
        brightness: clamp(Math.round(sample?.brightness ?? 50), 1, 100),
        color: sample?.rgb && !sample.kelvin ? { rgb: sample.rgb } : { kelvin: sample?.kelvin ?? 2700 },
        lights: {},
      },
    };
    timeline.keyframes.push(keyframe);
    this._keyframe = keyframe.id;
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
    this._keyframe = null;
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

  _open(entryId, keyframe = null) {
    this._stopPreview();
    this._entry = entryId;
    this._timeline = this._activeTimeline(entryId)?.id ?? null;
    this._keyframe = keyframe;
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
    const current =
      this._currentKeyframe &&
      !isCurve(this._currentKeyframe) &&
      this._evaluated[this._entry]?.keyframes.find((k) => k.id === this._keyframe);
    const at = minute ?? this._playing?.minute ?? (current || undefined)?.minute ?? this._nowMinute() ?? 720;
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
      if (chart && !event.target.closest("[data-kf], [data-moment]")) this._addKeyframe(this._minuteAt(chart, event));
    });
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
        this._entry = this._keyframe = null;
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
      "curve-reset": () => {
        this._remember();
        this._currentKeyframe.look.settings = {};
        this._render();
      },
      "start-over": async () => {
        const draft = await this._hass.callWS({ type: `${API}import`, entry_id: this._entry });
        this._remember();
        this._currentTimeline.keyframes = draft.timelines[0].keyframes;
        this._keyframe = null;
        this._render();
      },
      timeline: () => {
        this._timeline = data.id;
        this._keyframe = null;
        this._render();
      },
      "add-timeline": () => this._addTimeline(),
      "delete-timeline": () => this._deleteTimeline(),
      day: () => this._toggleDay(Number(data.day)),
      show: () => this._toggleShow(),
      play: () => this._togglePlay(),
      "add-keyframe": () => {
        // Halfway the longest gap.
        const minutes = [0, ...(this._evaluated[this._entry]?.keyframes.map((k) => k.minute) || []), 1440];
        let best = 0;
        minutes.forEach((m, i) => {
          if (i && m - minutes[i - 1] > minutes[best + 1] - minutes[best]) best = i - 1;
        });
        this._addKeyframe((minutes[best] + minutes[best + 1]) / 2);
      },
      "copy-keyframe": () => {
        this._remember();
        const copy = { ...clone(this._currentKeyframe), id: newId() };
        this._move(copy, 30);
        this._currentTimeline.keyframes.push(copy);
        this._keyframe = copy.id;
        this._render();
      },
      "delete-keyframe": () => {
        this._remember();
        const timeline = this._currentTimeline;
        timeline.keyframes = timeline.keyframes.filter((k) => k.id !== this._keyframe);
        this._keyframe = null;
        this._render();
      },
      anchor: () => {
        const k = this._currentKeyframe;
        if (k.anchor.type === data.kind) return;
        this._remember();
        const day = this._evaluated[this._entry];
        const minute = day?.keyframes.find((item) => item.id === k.id)?.minute ?? 720;
        if (data.kind === "clock") {
          k.anchor = { type: "clock", minute: Math.round(minute) };
        } else {
          const event = Math.abs(minute - day.sunrise) < Math.abs(minute - day.sunset) ? "sunrise" : "sunset";
          k.anchor = {
            type: "sun",
            event,
            elevation: 0,
            offset: clamp(Math.round(minute - day[event]), -720, 720),
            follow: 100,
            earliest: null,
            latest: null,
          };
        }
        this._render();
      },
      transition: () => {
        const t = this._currentKeyframe.transition;
        if (t.type === data.kind) return;
        this._remember();
        t.type = data.kind;
        if (data.kind === "fade" && !t.minutes) t.minutes = 30;
        this._render();
      },
      look: () => {
        this._remember();
        this._setLook(this._currentKeyframe, data.kind);
        this._render();
      },
      color: () => {
        this._remember();
        const k = this._currentKeyframe;
        const values = data.light === "all" ? k.look : k.look.lights[data.light];
        if (data.kind === "kelvin") values.color = { kelvin: values.color.kelvin || 2700 };
        else values.color = { rgb: values.color.rgb || [255, 140, 60] };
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
          if (!isLight(k)) return;
          for (const values of [k.look, ...Object.values(k.look.lights)]) {
            values.brightness = clamp(values.brightness + by, 1, 100);
          }
        }),
      warm: () =>
        this._changeTogether((k) => {
          if (!isLight(k)) return;
          for (const { color } of [k.look, ...Object.values(k.look.lights)]) {
            if (color.kelvin) color.kelvin = clamp(Math.round(1e6 / (1e6 / color.kelvin + by)), 1000, 10000);
          }
        }),
      "group-transition": () =>
        this._changeTogether((k) => {
          if (data.kind === "blend" && isScene(k)) return;
          k.transition.type = data.kind;
          if (data.kind === "fade") k.transition.minutes = 30;
        }),
      "edit-group": () => this._open(this._group.entry, this._group.keyframe),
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
      const { look } = this._currentKeyframe;
      if (target.checked) {
        look.lights[target.dataset.own] = clone({ brightness: look.brightness, color: look.color });
      } else {
        delete look.lights[target.dataset.own];
      }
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
      const k = this._currentKeyframe;
      const part = (name) => this.shadowRoot.querySelector(`[data-f="curve:${key}:${name}"]`);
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
    const number = clamp(Number(target.value) || 0, Number(target.min || -1e9), Number(target.max || 1e9));
    const change = (k) => {
      const values = !light || light === "all" ? k.look : k.look.lights[light];
      const set = {
        name: () => (k.name = target.value.trim()),
        minute: () => (k.anchor.minute = parseClock(target.value) ?? k.anchor.minute),
        event: () => (k.anchor.event = target.value),
        elevation: () => (k.anchor.elevation = number),
        offset: () => (k.anchor.offset = number),
        follow: () => (k.anchor.follow = number),
        earliest: () => (k.anchor.earliest = parseClock(target.value)),
        latest: () => (k.anchor.latest = parseClock(target.value)),
        minutes: () => (k.transition.minutes = number),
        easing: () => (k.transition.easing = target.value),
        auto_on: () => (k.auto_on = target.checked),
        scene: () => (k.look.entity_id = target.value),
        brightness: () => (values.brightness = number),
        kelvin: () => (values.color = { kelvin: number }),
        rgb: () => (values.color = { rgb: fromHex(target.value) }),
      };
      set[kind]();
    };
    if (slider) {
      // Its `change` event has the value of the last `input` event.
      if (done) return;
      this._edit(change, field);
      const out = this.shadowRoot.querySelector(`[data-out="${CSS.escape(field)}"]`);
      if (out) out.textContent = kind === "kelvin" ? `${number} K` : `${number}%`;
      return;
    }
    this._remember();
    change(this._currentKeyframe);
    this._render();
  }

  _pointerDown(event) {
    const handle = event.target.closest?.("[data-kf], [data-moment]");
    if (!handle || event.button) return;
    const entry = handle.dataset.entry ?? this._entry;
    const kf = handle.dataset.kf ?? handle.dataset.curve;
    if (!this._entry) {
      this._group = { entry, timeline: this._activeTimeline(entry).id, keyframe: kf };
      this._together.clear();
      this._render();
      return;
    }
    if (this._keyframe !== kf) {
      this._keyframe = kf;
      this._render();
    }
    // On a touch screen, a swipe scrolls: first hold the keyframe for a moment.
    const touch = event.pointerType === "touch";
    // Touch events keep going to the pressed element, also when it is redrawn.
    const pressed = event.target;
    const moment =
      handle.dataset.moment &&
      this._evaluated[entry].moments.find((m) => m.keyframe === kf && m.kind === handle.dataset.moment);
    const begin = {
      x: event.clientX,
      y: event.clientY,
      minute: (moment || this._evaluated[entry].keyframes.find((k) => k.id === kf)).minute,
      before: clone(this._currentKeyframe),
      active: !touch,
    };
    const hold = touch
      ? setTimeout(() => {
          begin.active = true;
          navigator.vibrate?.(20);
        }, 350)
      : null;
    const block = (e) => begin.active && e.preventDefault();
    const move = (e) => {
      const dx = e.clientX - begin.x;
      const dy = e.clientY - begin.y;
      if (!begin.active) {
        if (Math.hypot(dx, dy) > 10) end();
        return;
      }
      if (!this._drag) {
        if (Math.hypot(dx, dy) < 4) return;
        this._remember();
        this._drag = true;
      }
      const { left, right, top, bottom, width } = this._scale;
      const step = e.shiftKey ? 1 : 5;
      const k = this._currentKeyframe;
      const minute = clamp(
        Math.round((begin.minute + (dx / (width - left - right)) * 1440) / step) * step,
        0,
        LAST,
      );
      if (moment) {
        k.look = clone(begin.before.look);
        this._moveMoment(k, moment, Math.round(minute - begin.minute));
        this._evaluate(entry);
        return;
      }
      // A small sideways or vertical movement is not meant to change the other.
      k.anchor = clone(begin.before.anchor);
      if (Math.abs(dx) > 4) this._move(k, minute - begin.minute);
      if (k.anchor.type === "clock") k.anchor.minute = Math.round(k.anchor.minute);
      if (isLight(k) && Math.abs(dy) > 6) {
        this._shown(k).brightness = clamp(
          Math.round(this._shown(begin.before).brightness - (dy / (bottom - top)) * 100),
          1,
          100,
        );
      }
      this._evaluate(entry);
    };
    const end = () => {
      clearTimeout(hold);
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", end);
      window.removeEventListener("pointercancel", end);
      pressed.removeEventListener("touchmove", block);
      if (this._drag) {
        this._drag = false;
        this._render();
      }
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", end);
    window.addEventListener("pointercancel", end);
    pressed.addEventListener("touchmove", block, { passive: false });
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
    const point = target.closest?.("[data-moment]");
    if (point && (event.key === "ArrowLeft" || event.key === "ArrowRight")) {
      event.preventDefault();
      const { curve, moment: kind } = point.dataset;
      const moment = this._evaluated[this._entry].moments.find((m) => m.keyframe === curve && m.kind === kind);
      this._keyframe = curve;
      this._remember(`moment:${kind}`);
      this._moveMoment(this._currentKeyframe, moment, event.key === "ArrowLeft" ? -5 : 5);
      this._render();
      return;
    }
    const handle = target.closest?.("[data-kf]");
    if (!handle) return;
    const { entry, kf } = handle.dataset;
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      if (this._entry) this._keyframe = kf;
      else this._group = { entry, timeline: this._activeTimeline(entry).id, keyframe: kf };
      this._render();
      return;
    }
    const step = { ArrowLeft: [-5, 0], ArrowRight: [5, 0], ArrowUp: [0, 5], ArrowDown: [0, -5] }[event.key];
    if (!step || !this._entry) return;
    event.preventDefault();
    if (this._keyframe !== kf) {
      this._keyframe = kf;
      this._render();
    }
    this._edit((k) => {
      this._move(k, step[0]);
      if (isLight(k)) this._shown(k).brightness = clamp(this._shown(k).brightness + step[1], 1, 100);
    }, `keys:${kf}`);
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
