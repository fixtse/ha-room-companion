// Room Companion timers card: every timer of a panel's timer feeds, from the
// integration's "<panel> timers" sensor (no timers to pick one by one).
// Served and loaded by the Room Companion integration; no resource to add.
(() => {
  const TAG = "room-companion-timers-card";
  if (customElements.get(TAG)) return;

  const seconds = (text) => {
    if (typeof text === "number") return text;
    const parts = String(text || "").split(":").map(Number);
    if (!parts.length || parts.some((n) => !Number.isFinite(n))) return 0;
    return parts.reduce((total, n) => total * 60 + n, 0);
  };
  const clock = (value) => {
    const s = Math.max(0, Math.round(value)), h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60;
    return (h ? h + ":" + String(m).padStart(2, "0") : String(m)) + ":" + String(r).padStart(2, "0");
  };
  const escape = (text) => String(text ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
  const isTimers = (state) => !!state && state.entity_id.startsWith("sensor.") && state.attributes?.room_companion_timers === true;

  class RoomCompanionTimersCard extends HTMLElement {
    static getConfigForm() {
      return {
        schema: [
          { name: "entity", required: true, selector: { entity: { domain: "sensor", integration: "room_companion" } } },
          { name: "title", selector: { text: {} } },
          { name: "hide_empty", selector: { boolean: {} } },
        ],
        computeLabel: (s) => ({ entity: "Room Companion timers sensor", title: "Title", hide_empty: "Hide when no timers run" })[s.name],
        computeHelper: (s) => (s.name === "entity" ? "The panel's “… timers” sensor: every timer of its timer feeds." : undefined),
      };
    }

    static getStubConfig(hass) {
      const found = Object.values(hass?.states || {}).find(isTimers);
      return { entity: found ? found.entity_id : "" };
    }

    setConfig(config) {
      if (!config || typeof config.entity !== "string" || !config.entity.startsWith("sensor."))
        throw new Error("Choose the panel's Room Companion timers sensor (entity).");
      this._config = { hide_empty: false, ...config };
      this._signature = "";
      this._render();
    }

    set hass(hass) {
      this._hass = hass;
      this._render();
    }

    getCardSize() {
      return 1 + Math.max(1, this._timers().length);
    }

    getGridOptions() {
      return { columns: 12, min_columns: 6, rows: "auto" };
    }

    connectedCallback() {
      this._tick = setInterval(() => this._update(), 1000);
    }

    disconnectedCallback() {
      clearInterval(this._tick);
    }

    _state() {
      return this._hass?.states?.[this._config?.entity];
    }

    _timers() {
      const rows = this._state()?.attributes?.timers;
      return Array.isArray(rows) ? rows.filter((t) => t && typeof t === "object") : [];
    }

    // Seconds left now: running timers count down to fire_time.
    _left(t) {
      if (t.status === "active" && Number.isFinite(t.fire_time)) return Math.max(0, t.fire_time - Date.now() / 1000);
      if (t.status === "ringing") return 0;
      return seconds(t.remaining);
    }

    _call(domain, service, data) {
      this._hass.callService(domain, service, data).catch((error) => {
        const toast = new Event("hass-notification", { bubbles: true, composed: true });
        toast.detail = { message: "Timer action failed: " + (error?.message || error) };
        this.dispatchEvent(toast);
      });
    }

    _act(t, action) {
      if (action === "stop" && t.stop_button) this._call("button", "press", { entity_id: t.stop_button });
      else if (t.helper) {
        const entity_id = t.helper;
        if (action === "pause") this._call("timer", "pause", { entity_id });
        else if (action === "resume") this._call("timer", "start", { entity_id });
        else if (action === "cancel") this._call("timer", "cancel", { entity_id });
        else if (action === "add_minute") this._call("timer", "change", { entity_id, duration: "00:01:00" });
      } else if (t.google_entity && t.timer_id && action === "cancel")
        this._call("google_home", "delete_timer", { entity_id: t.google_entity, timer_id: t.timer_id });
      else if (t.control_entity && t.timer_id)
        this._call("assistant_zero", "control_timer", { entity_id: t.control_entity, timer_id: t.timer_id, action });
    }

    // Controls a timer's source supports: Home Assistant timer helpers, Zero
    // timers, Google Home timers (cancel), and Stop for a ringing voice
    // satellite or panel timer.
    _controls(t) {
      const buttons = [];
      const running = t.status === "active" || t.status === "paused";
      if (t.status === "ringing" && t.stop_button && this._hass.states[t.stop_button]) buttons.push(["stop", "mdi:stop", "Stop"]);
      if (running && (t.helper || (t.control_entity && t.timer_id))) {
        buttons.push(t.status === "paused" ? ["resume", "mdi:play", "Resume"] : ["pause", "mdi:pause", "Pause"]);
        // timer.change only accepts running helpers.
        if (!t.helper || t.status === "active") buttons.push(["add_minute", "mdi:plus", "Add 1 minute"]);
        buttons.push(["cancel", "mdi:close", "Cancel"]);
      } else if (t.google_entity && t.timer_id && this._hass.services?.google_home?.delete_timer) {
        buttons.push(["cancel", "mdi:close", "Cancel"]);
      }
      return buttons;
    }

    _render() {
      if (!this._config || !this._hass) return;
      const state = this._state(), timers = this._timers();
      const signature = JSON.stringify([state?.state, state?.attributes?.timers, this._config, this._hass.themes?.darkMode,
        timers.map((t) => t.stop_button && !!this._hass.states[t.stop_button])]);
      if (signature === this._signature) return;
      this._signature = signature;
      if (!this.shadowRoot) this.attachShadow({ mode: "open" });
      const hidden = this._config.hide_empty && state && !timers.length;
      this.style.display = hidden ? "none" : "";
      const title = this._config.title ?? (state?.attributes?.friendly_name || "Timers");
      let body;
      if (!state) body = `<div class="empty warning">Entity not found: ${escape(this._config.entity)}</div>`;
      else if (!isTimers(state)) body = `<div class="empty warning">${escape(this._config.entity)} is not a Room Companion timers sensor.</div>`;
      else if (!timers.length) body = `<div class="empty"><ha-icon icon="mdi:timer-off-outline"></ha-icon><span>No timers running</span></div>`;
      else body = timers.map((t, i) => this._row(t, i)).join("");
      this.shadowRoot.innerHTML = `<style>${STYLE}</style><ha-card>${title ? `<div class="header">${escape(title)}</div>` : ""}<div class="list">${body}</div></ha-card>`;
      this.shadowRoot.querySelectorAll("ha-icon-button[data-action]").forEach((button) => {
        button.addEventListener("click", (event) => {
          event.stopPropagation();
          const t = timers[Number(button.dataset.index)];
          if (t) this._act(t, button.dataset.action);
        });
      });
      this._update();
    }

    _row(t, i) {
      const status = t.status === "ringing" ? "ringing" : t.status === "paused" ? "paused" : "active";
      const controls = this._controls(t).map(([action, icon, label]) =>
        `<ha-icon-button data-index="${i}" data-action="${action}" label="${label}" title="${label}"><ha-icon icon="${icon}"></ha-icon></ha-icon-button>`).join("");
      return `<div class="timer ${status}" data-index="${i}">
        <svg class="ring" viewBox="0 0 44 44" aria-hidden="true"><circle class="track" cx="22" cy="22" r="19"/><circle class="bar" cx="22" cy="22" r="19" pathLength="100"/></svg>
        <div class="text"><div class="name">${escape(t.label || "Timer")}</div><div class="detail"></div></div>
        <div class="time"></div>
        <div class="controls">${controls}</div>
      </div>`;
    }

    // Once a second: countdowns, rings and "ends at" lines, without re-rendering.
    _update() {
      if (!this.shadowRoot || !this._hass) return;
      const timers = this._timers();
      this.shadowRoot.querySelectorAll(".timer").forEach((row) => {
        const t = timers[Number(row.dataset.index)];
        if (!t) return;
        const left = this._left(t), total = seconds(t.duration) || left || 1;
        const done = t.status === "ringing" || (t.status === "active" && left <= 0);
        row.querySelector(".time").textContent = done ? "0:00" : clock(left);
        row.querySelector(".bar").style.strokeDasharray = `${done ? 100 : Math.max(0, Math.min(100, (left / total) * 100))} 100`;
        let detail = t.status === "paused" ? "Paused" : done ? "Time is up" : "";
        if (!detail && Number.isFinite(t.fire_time)) {
          const end = new Date(t.fire_time * 1000);
          detail = "Ends " + end.toLocaleTimeString(this._hass.locale?.language || undefined, { hour: "numeric", minute: "2-digit" });
        }
        detail += (detail ? " · " : "") + clock(total) + " timer";
        row.querySelector(".detail").textContent = detail;
        row.classList.toggle("ringing", done);
      });
    }
  }

  const STYLE = `
    ha-card { overflow: hidden; container-type: inline-size; }
    .header { padding: 16px 16px 4px; font-size: 1.1em; font-weight: 500; color: var(--primary-text-color); }
    .list { padding: 4px 8px 8px; display: flex; flex-direction: column; gap: 2px; }
    .timer { display: grid; grid-template-columns: 44px minmax(0, 1fr) auto auto; align-items: center; gap: 12px; padding: 8px; border-radius: 12px; }
    .timer.ringing { background: color-mix(in srgb, var(--error-color, #db4437) 14%, transparent); }
    .ring { width: 44px; height: 44px; transform: rotate(-90deg); }
    .ring circle { fill: none; stroke-width: 4; }
    .track { stroke: var(--divider-color, rgba(127, 127, 127, 0.25)); }
    .bar { stroke: var(--primary-color, #03a9f4); stroke-linecap: round; transition: stroke-dasharray 0.9s linear; }
    .paused .bar { stroke: var(--secondary-text-color, #727272); }
    .ringing .bar { stroke: var(--error-color, #db4437); }
    .text { min-width: 0; }
    .name { font-weight: 500; color: var(--primary-text-color); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .detail { font-size: 0.85em; color: var(--secondary-text-color); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .time { font-size: 1.5em; font-weight: 500; font-variant-numeric: tabular-nums; color: var(--primary-text-color); }
    .paused .time { color: var(--secondary-text-color); }
    .ringing .time { color: var(--error-color, #db4437); animation: blink 1s steps(2, start) infinite; }
    .controls { display: flex; color: var(--secondary-text-color); }
    .controls:empty { display: none; }
    .empty { display: flex; align-items: center; gap: 12px; padding: 12px 8px; color: var(--secondary-text-color); }
    .warning { color: var(--warning-color, #ffa600); }
    @keyframes blink { to { visibility: hidden; } }
    @media (prefers-reduced-motion: reduce) { .bar { transition: none; } .ringing .time { animation: none; } }
    @container (max-width: 340px) { .timer { grid-template-columns: 40px minmax(0, 1fr) auto; } .controls { grid-column: 2 / -1; justify-content: flex-end; } }
  `;

  customElements.define(TAG, RoomCompanionTimersCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: TAG,
    name: "Room Companion timers",
    description: "Every timer a Room Companion panel shows (timer feeds, its own Assist timers, timer helpers, Google Home timers), with live countdowns and controls.",
    preview: true,
    documentationURL: "https://github.com/fixtse/ha-room-companion/blob/main/docs/timers-card.md",
  });
})();
