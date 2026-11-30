// Theater Assistant sidebar panel. Read-only: rooms, equipment, wiring, remotes, and a dry-run plan.
// Plain web component, no build step. Data comes from the theater_assistant/state and
// theater_assistant/plan and theater_assistant/check_remote websocket commands (admin only).

const ROLE_ORDER = ["source", "switch", "processor", "display"];
const ROLE_LABEL = {
  source: "Sources",
  switch: "Switches",
  processor: "Receivers",
  display: "Displays",
};
const STATE_LABEL = {
  off: "Off",
  starting: "Starting",
  on: "On",
  degraded: "Degraded",
  stopping: "Turning off",
};

const esc = (value) =>
  String(value ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

class TheaterAssistantPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._tab = "rooms";
    this._data = null;
    this._error = null;
    this._plans = {};
    this._checks = {};
    this._open = {};
    this._timer = null;
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    if (first) this._load();
  }

  set narrow(value) {
    this._narrow = value;
  }

  connectedCallback() {
    this._timer = setInterval(() => this._load(), 3000);
    this._render();
  }

  disconnectedCallback() {
    clearInterval(this._timer);
  }

  async _load() {
    if (!this._hass || document.hidden) return;
    try {
      this._data = await this._hass.callWS({ type: "theater_assistant/state" });
      this._error = null;
    } catch (err) {
      this._error = err.message || String(err);
    }
    this._render();
  }

  async _plan(roomId) {
    const select = this.shadowRoot.querySelector(`select[data-room="${roomId}"]`);
    if (!select) return;
    this._plans[roomId] = { loading: true };
    this._render();
    try {
      const plan = await this._hass.callWS({ type: "theater_assistant/plan", room: roomId, source: select.value });
      this._plans[roomId] = { plan, source: select.value };
    } catch (err) {
      this._plans[roomId] = { error: err.message || String(err) };
    }
    this._render();
  }

  async _check(remoteId) {
    this._checks[remoteId] = { loading: true };
    this._render();
    try {
      const result = await this._hass.callWS({ type: "theater_assistant/check_remote", remote: remoteId });
      this._checks[remoteId] = { result };
    } catch (err) {
      this._checks[remoteId] = { error: err.message || String(err) };
    }
    this._render();
  }

  _render() {
    const root = this.shadowRoot;
    const scroll = root.querySelector(".content")?.scrollTop ?? 0;
    root.innerHTML = `<style>${STYLE}</style>
      <div class="toolbar">
        <div class="title">Theater Assistant</div>
        <div class="tabs" role="tablist">
          ${["rooms", "equipment", "wiring", "remotes"]
            .map(
              (t) =>
                `<button role="tab" class="tab ${this._tab === t ? "active" : ""}" data-tab="${t}" aria-selected="${this._tab === t}">${t[0].toUpperCase() + t.slice(1)}</button>`
            )
            .join("")}
        </div>
      </div>
      <div class="content">${this._body()}</div>`;
    root.querySelector(".content").scrollTop = scroll;
    root.querySelectorAll("[data-tab]").forEach((b) =>
      b.addEventListener("click", () => {
        this._tab = b.dataset.tab;
        this._render();
      })
    );
    root.querySelectorAll("[data-check]").forEach((b) => b.addEventListener("click", () => this._check(b.dataset.check)));
    root.querySelectorAll("[data-plan]").forEach((b) => b.addEventListener("click", () => this._plan(b.dataset.plan)));
    root.querySelectorAll("details[data-key]").forEach((d) =>
      d.addEventListener("toggle", () => {
        this._open[d.dataset.key] = d.open;
      })
    );
    root.querySelectorAll("select[data-room]").forEach((s) => {
      const saved = this._plans[s.dataset.room]?.source;
      if (saved) s.value = saved;
    });
  }

  _body() {
    if (this._error) return `<div class="notice error">Couldn't read Theater Assistant: ${esc(this._error)}</div>`;
    if (!this._data) return `<div class="notice">Loading…</div>`;
    const warn = this._data.warnings.length
      ? `<div class="notice warn">${this._data.warnings.map(esc).join("<br>")}</div>`
      : "";
    if (this._tab === "equipment") return warn + this._equipment();
    if (this._tab === "wiring") return warn + this._wiring();
    if (this._tab === "remotes") return warn + this._remotes();
    return warn + this._rooms();
  }

  _rooms() {
    if (!this._data.rooms.length)
      return `<div class="notice">No rooms yet. A room is a Home Assistant area with a TV or projector in it: add the TV as a device and give it an area.</div>`;
    return `<div class="grid">${this._data.rooms.map((r) => this._roomCard(r)).join("")}</div>`;
  }

  _roomCard(room) {
    const path = room.path.length
      ? room.path
          .slice()
          .reverse()
          .map((d) => `<span class="chip">${esc(d.name)}</span>`)
          .join(`<span class="arrow" aria-hidden="true">→</span>`)
      : `<span class="muted">Nothing on</span>`;
    const degraded = Object.entries(room.degraded_devices)
      .map(([id, why]) => `<div class="problem">${esc(this._deviceName(id))}: ${esc(why)}</div>`)
      .join("");
    const plan = this._plans[room.id];
    const run = room.last_run;
    return `<div class="card">
      <div class="card-head">
        <div>
          <div class="card-title">${esc(room.name)}</div>
          <div class="muted small">${esc(room.entity_id)}</div>
        </div>
        <span class="badge ${esc(room.state)}">${esc(STATE_LABEL[room.state] || room.state)}</span>
      </div>
      <div class="row"><span class="label">Watching</span><span>${esc(room.source_name || "—")}</span></div>
      <div class="path">${path}</div>
      ${degraded}
      <div class="plan-row">
        <label class="label" for="plan-${esc(room.id)}">Plan</label>
        <select id="plan-${esc(room.id)}" data-room="${esc(room.id)}">
          ${room.sources.map((s) => `<option value="${esc(s.id)}" ${s.id === room.default_source ? "selected" : ""}>${esc(s.name)}</option>`).join("")}
        </select>
        <button class="button" data-plan="${esc(room.id)}">Show plan</button>
      </div>
      ${this._planResult(plan)}
      ${
        run
          ? `<details data-key="run-${esc(room.id)}" ${this._open[`run-${room.id}`] ? "open" : ""}>
              <summary>Last run: ${esc(run.kind)} ${esc(run.source ? this._deviceName(run.source) : "")} · ${esc(run.started)}${run.degraded.length ? ` · <span class="bad">${run.degraded.length} problem(s)</span>` : ""}</summary>
              <table class="steps"><tbody>
                ${run.steps
                  .map(
                    (s) =>
                      `<tr><td class="num">${esc(s.t)} s</td><td>${esc(this._deviceName(s.device))}</td><td>${esc(s.step)}</td><td class="${["failed", "timeout", "degraded"].includes(s.result) ? "bad" : ""}">${esc(s.result)}${s.detail ? ` <span class="muted">${esc(s.detail)}</span>` : ""}</td></tr>`
                  )
                  .join("")}
              </tbody></table>
            </details>`
          : `<div class="muted small">No runs since Home Assistant started.</div>`
      }
    </div>`;
  }

  _planResult(plan) {
    if (!plan) return "";
    if (plan.loading) return `<div class="muted small">Working it out…</div>`;
    if (plan.error) return `<div class="problem">${esc(plan.error)}</div>`;
    const p = plan.plan;
    if (p.errors.length) return `<div class="problem">${p.errors.map(esc).join("<br>")}</div>`;
    return `<div class="plan">
      <div class="muted small">Dry run: nothing was sent.</div>
      <table class="steps"><tbody>
        ${p.steps.map((s) => `<tr><td>${esc(s.device)}</td><td><b>${esc(s.action)}</b></td><td class="muted">${esc(s.why)}</td></tr>`).join("")}
      </tbody></table>
    </div>`;
  }

  _deviceName(id) {
    return this._data?.devices.find((d) => d.id === id)?.name || id;
  }

  _equipment() {
    const groups = ROLE_ORDER.map((role) => [role, this._data.devices.filter((d) => d.role === role)]).filter(([, list]) => list.length);
    return groups
      .map(
        ([role, list]) => `<h2>${ROLE_LABEL[role]}</h2>
        <div class="grid">${list.map((d) => this._deviceCard(d)).join("")}</div>`
      )
      .join("");
  }

  _deviceCard(d) {
    const power = d.on === true ? "On" : d.on === false ? "Off" : "Unknown";
    const users = [...d.rooms, ...d.external];
    return `<div class="card">
      <div class="card-head">
        <div>
          <div class="card-title">${esc(d.name)}</div>
          <div class="muted small">${esc(d.area || "No area")}${d.label ? " · label only" : ""}</div>
        </div>
        <span class="badge ${d.on === true ? "on" : d.on === false ? "off" : "unknown"}">${power}</span>
      </div>
      ${d.degraded ? `<div class="problem">${esc(d.degraded)}</div>` : ""}
      <div class="row"><span class="label">In use by</span><span>${users.length ? users.map(esc).join(", ") : "—"}</span></div>
      <div class="row"><span class="label">Power</span><span>${esc(this._control(d.power.control))} · ${esc(this._monitor(d.power))}</span></div>
      ${
        d.inputs.length
          ? `<div class="label block">Inputs</div><ul class="ports">${d.inputs
              .map((i) => `<li class="${i.active ? "active" : ""}">${esc(i.name)} <span class="muted">← ${i.from ? esc(i.from.device_name) : "not connected"}</span></li>`)
              .join("")}</ul>`
          : ""
      }
      ${d.outputs.length ? `<div class="label block">Outputs</div><ul class="ports">${d.outputs.map((o) => `<li>${esc(o.name)}</li>`).join("")}</ul>` : ""}
    </div>`;
  }

  _control(c) {
    return { ha: "controlled by Home Assistant", none: "manual", never: "never powered", sofabaton: "controlled by SofaBaton" }[c] || c;
  }

  _monitor(p) {
    if (p.monitor === "template") return "watched by a template";
    if (p.monitor === "assumed") return "state assumed";
    return `watched by ${p.entity}`;
  }

  _remotes() {
    const remotes = this._data.remotes || [];
    if (!remotes.length)
      return `<div class="notice">No remotes yet. Link a SofaBaton hub with <code>theater_assistant.set_remote</code>, then run <code>theater_assistant.create_hub_devices</code> (see the README's Remotes section).</div>`;
    return `<div class="grid">${remotes.map((r) => this._remoteCard(r)).join("")}</div>`;
  }

  _remoteCard(r) {
    const check = this._checks[r.id];
    return `<div class="card">
      <div class="card-head">
        <div>
          <div class="card-title">${esc(r.name)}</div>
          <div class="muted small">${esc(r.hub || "hub not found")} · ${esc(r.id)}</div>
        </div>
      </div>
      <div class="row"><span class="label">Rooms</span><span>${esc(r.rooms.join(", ") || "—")}</span></div>
      <div class="label block">Devices on the hub</div>
      <ul class="ports">${r.devices.map((d) => `<li>${esc(d)}${this._onHub(check, d)}</li>`).join("")}</ul>
      <div class="plan-row"><button class="button" data-check="${esc(r.id)}">Check activities</button>
        <span class="muted small">Reads the hub's activities: steps, order and delays.</span></div>
      ${this._checkResult(check)}
    </div>`;
  }

  _onHub(check, name) {
    const dev = check?.result?.devices.find((d) => d.name === name);
    if (!dev) return "";
    return dev.on_hub ? "" : ` <span class="bad">not on the hub: run create_hub_devices</span>`;
  }

  _checkResult(check) {
    if (!check) return "";
    if (check.loading) return `<div class="muted small">Reading the hub…</div>`;
    if (check.error) return `<div class="problem">${esc(check.error)}</div>`;
    const acts = check.result.activities;
    if (!acts.length) return `<div class="muted small">The hub has no activities.</div>`;
    return acts
      .map((a) => {
        const ok = !a.warnings.length;
        const steps = (list) =>
          list.length
            ? `<table class="steps"><tbody>${list
                .map(
                  (s) =>
                    `<tr><td>${esc(s.device)}${s.ours ? "" : ` <span class="muted">(hub)</span>`}</td><td>${esc(s.step)}</td><td class="num">${s.delay ? esc(s.delay) + " s" : ""}</td></tr>`
                )
                .join("")}</tbody></table>`
            : `<div class="muted small">No steps.</div>`;
        return `<details data-key="act-${esc(a.id)}" ${this._open[`act-${a.id}`] ? "open" : ""}>
          <summary>${esc(a.name)} · ${
            !a.uses_theater_assistant
              ? `<span class="muted">no Theater Assistant devices</span>`
              : ok
                ? "looks right"
                : `<span class="bad">${a.warnings.length} to fix</span>`
          }</summary>
          ${a.warnings.map((w) => `<div class="problem">${esc(w)}</div>`).join("")}
          <div class="label block">Start</div>${steps(a.start)}
          <div class="label block">Off</div>${steps(a.stop)}
        </details>`;
      })
      .join("");
  }

  _wiring() {
    const devices = this._data.devices;
    if (!devices.length) return `<div class="notice">No devices yet.</div>`;
    const cols = ROLE_ORDER.map((role) => devices.filter((d) => d.role === role));
    const W = 190, H = 44, GX = 90, GY = 22, PAD = 16;
    const pos = {};
    let maxRows = 0;
    cols.forEach((list, c) => {
      maxRows = Math.max(maxRows, list.length);
      list.forEach((d, r) => (pos[d.id] = { x: PAD + c * (W + GX), y: PAD + 28 + r * (H + GY) }));
    });
    const width = PAD * 2 + cols.length * W + (cols.length - 1) * GX;
    const height = PAD * 2 + 28 + maxRows * (H + GY);
    const edges = this._data.edges
      .filter((e) => pos[e.from] && pos[e.to])
      .map((e) => {
        const a = pos[e.from], b = pos[e.to];
        const x1 = a.x + W, y1 = a.y + H / 2, x2 = b.x, y2 = b.y + H / 2;
        const mx = (x1 + x2) / 2;
        const label = [e.from_port, e.to_port].filter(Boolean).join(" → ");
        return `<path class="edge ${e.active ? "active" : ""}" d="M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2},${y2}"><title>${esc(label)}</title></path>`;
      })
      .join("");
    const heads = ROLE_ORDER.map((role, c) => `<text class="col" x="${PAD + c * (W + GX)}" y="${PAD + 12}">${ROLE_LABEL[role]}</text>`).join("");
    const nodes = devices
      .map((d) => {
        const p = pos[d.id];
        if (!p) return "";
        const used = d.rooms.length || d.external.length;
        return `<g class="node ${d.on === true ? "on" : ""} ${used ? "used" : ""}">
          <rect x="${p.x}" y="${p.y}" width="${W}" height="${H}" rx="8"></rect>
          <text x="${p.x + 10}" y="${p.y + 18}">${esc(d.name.length > 24 ? d.name.slice(0, 23) + "…" : d.name)}</text>
          <text class="sub" x="${p.x + 10}" y="${p.y + 34}">${esc(d.on === true ? "On" : d.on === false ? "Off" : "Unknown")}${used ? " · " + esc([...d.rooms, ...d.external].join(", ")) : ""}</text>
          <title>${esc(d.name)}</title>
        </g>`;
      })
      .join("");
    return `<div class="legend"><span class="key active"></span> in use now <span class="key"></span> connected</div>
      <div class="wiring"><svg viewBox="0 0 ${width} ${height}" width="${width}" height="${height}" role="img" aria-label="Wiring diagram">${heads}${edges}${nodes}</svg></div>`;
  }
}

const STYLE = `
:host { display:block; height:100%; background: var(--primary-background-color); color: var(--primary-text-color);
  font-family: var(--paper-font-body1_-_font-family, Roboto, sans-serif); }
.toolbar { display:flex; flex-wrap:wrap; align-items:center; gap:8px 24px; padding: 12px 16px;
  background: var(--app-header-background-color, var(--primary-color)); color: var(--app-header-text-color, #fff); }
.title { font-size: 20px; }
.tabs { display:flex; gap:4px; }
.tab { background:none; border:none; color:inherit; font: inherit; padding:8px 12px; border-radius: 8px; cursor:pointer; opacity:.75; }
.tab.active { opacity:1; background: rgba(255,255,255,.18); }
.content { padding: 16px; overflow:auto; height: calc(100% - 64px); box-sizing:border-box; }
.grid { display:grid; grid-template-columns: repeat(auto-fill, minmax(320px, 1fr)); gap: 16px; }
@media (max-width: 600px) { .grid { grid-template-columns: 1fr; } .content { padding: 12px; } }
h2 { font-size: 16px; font-weight: 500; margin: 20px 0 10px; color: var(--secondary-text-color); }
h2:first-child { margin-top: 0; }
.card { background: var(--card-background-color); border-radius: var(--ha-card-border-radius, 12px);
  border: 1px solid var(--divider-color); padding: 16px; display:flex; flex-direction:column; gap:10px; min-width:0; }
.card-head { display:flex; justify-content:space-between; align-items:flex-start; gap:12px; }
.card-title { font-size: 17px; font-weight:500; }
.muted { color: var(--secondary-text-color); }
.small { font-size: 12px; }
.row { display:flex; gap:12px; }
.label { color: var(--secondary-text-color); min-width: 76px; font-size: 14px; }
.label.block { margin-bottom:-4px; }
.badge { font-size: 12px; padding: 3px 10px; border-radius: 12px; white-space:nowrap;
  background: var(--secondary-background-color); color: var(--secondary-text-color); }
.badge.on { background: var(--success-color, #43a047); color:#fff; }
.badge.starting, .badge.stopping { background: var(--info-color, #039be5); color:#fff; }
.badge.degraded { background: var(--warning-color, #ffa600); color:#000; }
.path { display:flex; flex-wrap:wrap; align-items:center; gap:6px; }
.chip { background: var(--secondary-background-color); border-radius: 8px; padding: 4px 8px; font-size: 13px; }
.arrow { color: var(--secondary-text-color); }
.problem, .bad { color: var(--error-color, #db4437); }
.problem { font-size: 14px; }
.plan-row { display:flex; flex-wrap:wrap; align-items:center; gap:8px; }
select { font: inherit; padding: 6px 8px; border-radius: 6px; border: 1px solid var(--divider-color);
  background: var(--card-background-color); color: var(--primary-text-color); max-width: 100%; }
.button { font: inherit; padding: 6px 12px; border-radius: 6px; border:none; cursor:pointer;
  background: var(--primary-color); color: var(--text-primary-color, #fff); }
.plan { display:flex; flex-direction:column; gap:6px; }
table.steps { border-collapse: collapse; width:100%; font-size: 13px; }
table.steps td { padding: 4px 6px; border-top: 1px solid var(--divider-color); vertical-align: top; }
td.num { white-space:nowrap; color: var(--secondary-text-color); font-variant-numeric: tabular-nums; }
details summary { cursor:pointer; font-size: 14px; color: var(--secondary-text-color); }
ul.ports { margin: 0; padding-left: 18px; font-size: 14px; }
ul.ports li.active { color: var(--primary-color); font-weight: 500; }
.notice { padding: 12px 16px; border-radius: 8px; background: var(--card-background-color); border:1px solid var(--divider-color); margin-bottom: 16px; }
.notice.warn { border-color: var(--warning-color, #ffa600); }
.notice.error { border-color: var(--error-color, #db4437); }
.wiring { overflow:auto; background: var(--card-background-color); border-radius: 12px; border:1px solid var(--divider-color); }
.legend { display:flex; align-items:center; gap:8px; margin-bottom: 10px; font-size: 13px; color: var(--secondary-text-color); }
.key { display:inline-block; width:24px; height:0; border-top: 2px solid var(--divider-color); margin-left: 8px; }
.key.active { border-top: 3px solid var(--primary-color); margin-left:0; }
svg text { fill: var(--primary-text-color); font-size: 13px; }
svg text.sub { fill: var(--secondary-text-color); font-size: 11px; }
svg text.col { fill: var(--secondary-text-color); font-size: 12px; text-transform: uppercase; letter-spacing: .05em; }
.node rect { fill: var(--secondary-background-color); stroke: var(--divider-color); stroke-width: 1; }
.node.on rect { stroke: var(--success-color, #43a047); }
.node.used rect { stroke: var(--primary-color); stroke-width: 2; }
.edge { fill:none; stroke: var(--divider-color); stroke-width: 2; }
.edge.active { stroke: var(--primary-color); stroke-width: 3; }
`;

customElements.define("theater-assistant-panel", TheaterAssistantPanel);
