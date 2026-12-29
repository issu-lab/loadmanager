// Optional Lovelace card. All control decisions and clocks belong to the integration.
const tag = "loadmanager-card";
const escapeText = value => String(value ?? "").replaceAll("&", "&amp;")
  .replaceAll("<", "&lt;").replaceAll(">", "&gt;").replaceAll('"', "&quot;");
const language = h => (h?.language || h?.config?.language || "en").startsWith("it") ? "it" : "en";
const translate = h => language(h) === "it" ? (it => it) : ((it, en) => en);
const valid = e => e && !["unknown", "unavailable"].includes(e.state);
const watts = e => valid(e) ? Number(e.state) *
  ({W:1, kW:1000, MW:1000000}[e.attributes.unit_of_measurement] ?? 1) : null;
const icon = name => `<ha-icon icon="mdi:${name}" aria-hidden="true"></ha-icon>`;

// Use registry metadata, never translated names or assumed entity IDs.
function devices(h) {
  const result = new Map();
  for (const e of Object.values(h?.entities || {})) {
    if (e.platform !== "loadmanager" || !e.device_id || !e.translation_key) continue;
    if (!result.has(e.device_id)) result.set(e.device_id, {});
    result.get(e.device_id)[e.translation_key] = e.entity_id;
  }
  return result;
}
function selected(config, entries) {
  return config.device_id || (entries.size === 1 ? entries.keys().next().value : "");
}
const sections = t => ({
  loads:t("Carichi gestiti","Managed loads"), controls:t("Controlli","Controls"),
  history:t("Registro interventi","Intervention log")
});
const styles = `
:host{display:block;color:var(--primary-text-color);font:inherit;
 --ok:var(--success-color,green);--bad:var(--error-color,red);
 --warn:var(--warning-color,orange);--secondary:var(--secondary-text-color);
 --surface:var(--ha-card-background,var(--card-background-color));
 --line:var(--divider-color);--accent:var(--primary-color)}
*{box-sizing:border-box;min-width:0;overflow-wrap:anywhere}
ha-card{display:block;padding:0 16px;font-size:14px;line-height:1.4;font-variant-numeric:tabular-nums}
button,summary,label,.row{display:flex;align-items:center;gap:8px;justify-content:space-between}
button,summary{cursor:pointer;color:inherit;background:none;border:0;text-align:left;width:100%;font:inherit;min-height:44px;padding:10px 0}
summary{list-style:none}summary::-webkit-details-marker{display:none}
button:focus-visible,summary:focus-visible{outline:2px solid var(--accent)}
ha-icon{color:var(--accent);--mdc-icon-size:20px;flex:none}
.grow{flex:1}small{display:block;color:var(--secondary);font-size:12.5px;font-weight:400}
.head{font-size:16px;min-height:56px;padding:12px 0;flex-wrap:wrap}
.zone{font-size:13px;font-weight:600}
.green,.positive{color:color-mix(in srgb,var(--ok) 76%,var(--primary-text-color))}
.red,.negative{color:color-mix(in srgb,var(--bad) 76%,var(--primary-text-color))}
.yellow{color:color-mix(in srgb,var(--warn) 65%,var(--primary-text-color))}
.meter{padding:0 0 14px}.watts{font-size:38px;line-height:1.2;font-weight:600;letter-spacing:-1px}
.bar{margin:12px 0 10px;height:7px;position:relative;border-radius:6px;background:linear-gradient(to right,#64a98a 0 var(--y),#d2a44e var(--y) var(--r),#cf7184 var(--r) 100%)}
.compact{container-type:inline-size}
.compact>button{min-height:90px}
.compact .head{padding:0;min-height:32px;gap:5px}
.compact .head strong{font-size:15px}
@container (max-width:310px){.compact .head>ha-icon:first-child{display:none}.compact .zone{font-size:12px}}
[data-signal="fault"]{--tint:var(--bad)}
[data-signal="shedding"]{--tint:var(--yellow-color,#edb500)}
[data-signal="shed"],[data-signal="restoring"]{--tint:var(--orange-color,#f28822)}
[data-signal="paused"]{--tint:var(--secondary)}
ha-card[data-signal]{background:color-mix(in srgb,var(--tint) 10%,var(--surface));
 border-color:color-mix(in srgb,var(--tint) 48%,var(--line));
 outline:1px solid color-mix(in srgb,var(--tint) 48%,var(--line));outline-offset:-1px}
.signal{margin-left:auto;display:inline-flex;align-items:center}
.signal ha-icon{--mdc-icon-size:18px;color:color-mix(in srgb,var(--tint,var(--warn)) 69%,var(--primary-text-color))}
.power-summary{padding:0;min-height:var(--summary-height);display:grid;align-content:stretch}
.power-summary button{display:grid;grid-template-rows:auto 6px auto;gap:6px;align-content:space-evenly;justify-content:stretch;padding:5px 13px;touch-action:manipulation;user-select:none;-webkit-touch-callout:none}
.power-summary .row{flex-wrap:wrap;gap:0 6px}
.power-summary .value{font-size:clamp(20px,calc(var(--summary-height)*.25),28px);line-height:1.1}
.power-summary .bar{margin:0;height:6px}
.power-summary .bar i{height:12px;top:-3px}
.power-summary .metrics{margin:0;line-height:1.12}
.power-summary .metrics small{font-size:12px;line-height:1.2}
.power-summary .metrics b{font-size:clamp(15px,calc(var(--summary-height)*.18),21px)}
.bar i{position:absolute;height:15px;top:-4px;width:3px;background:var(--primary-text-color);border-radius:4px}
.metrics{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-top:12px}
.metrics>div{display:flex;flex-direction:column;justify-content:space-between}
.metrics>div:last-child{text-align:right}.metrics b{font-size:22px;font-weight:600}
section,details+details,.load+.load{border-top:1px solid var(--line)}
section>button{font-weight:500;font-size:15px;padding:12px 0}
section>button ha-icon:last-child{color:var(--secondary)}
.metrics>button{flex-direction:column;align-items:flex-start;gap:0;padding:0}
.metrics>button:last-child{align-items:flex-end;text-align:right}
.metrics>button small{font-size:clamp(12px,3.3vw,12.5px);overflow-wrap:normal}
.explanation{padding-top:8px}
footer{text-align:center;color:var(--secondary);font-size:11px;padding:4px 0 12px}
.badge{position:relative;width:32px;height:32px;display:grid;place-items:center;background:var(--line);border-radius:50%}
.badge b{position:absolute;bottom:-4px;right:-5px;color:var(--surface);background:var(--primary-text-color);border-radius:14px;min-width:17px;text-align:center;font-size:11px;padding:1px 3px}
.load details.readings,.load .reading{grid-column:2/-1}
.readings summary{padding:0;min-height:44px}
.readings[open] summary ha-icon{transform:rotate(180deg)}
.load{display:grid;grid-template-columns:38px minmax(0,1fr) auto;gap:5px 8px;padding:10px 0;font-size:13px}
.load .status{text-align:right;max-width:98px;font-size:12px;font-weight:500}
.load.shed{background:color-mix(in srgb,var(--bad) 10%,var(--surface));border-radius:11px;padding:11px 9px;margin:2px -5px 9px;border:0}
.shed+.load{border-top:0}.phase{grid-column:2/-1;font-size:12.5px}
.phase summary,.phase .row{padding:3px 16px 3px 0;display:grid;grid-template-columns:1fr max-content;gap:6px}
.phase summary{position:relative}.phase summary:after{content:"⌄";position:absolute;right:0}
.phase[open] summary:after{transform:rotate(180deg)}
.phase .row{color:var(--secondary)}.phase .row b{color:var(--primary-text-color)}
.notice{padding:10px;margin-bottom:10px;background:color-mix(in srgb,var(--warn) 10%,var(--surface));border-radius:10px;font-size:13px}
label{padding:9px 0 14px;font-weight:500}
input[role=switch]{appearance:none;flex:none;width:40px;height:23px;border:0;border-radius:20px;background:var(--secondary);padding:3px;cursor:pointer}
input[role=switch]:checked{background:var(--switch-checked-color,var(--accent))}
input[role=switch]:before{content:"";display:block;width:17px;height:17px;background:var(--surface);border-radius:50%}
input[role=switch]:checked:before{transform:translateX(17px)}
input:disabled{opacity:.55;cursor:default}
.event{font-size:13px}.event summary{flex-wrap:wrap}.event time{color:var(--secondary);font-size:12px}
.event>small{padding-bottom:10px}
.link{color:var(--accent);justify-content:center;font-weight:500}
dialog{background:var(--surface);color:inherit;border:0;border-radius:16px;padding:0;width:min(420px,94vw);max-height:90dvh}
dialog::backdrop{background:rgb(0 0 0 / 45%)}dialog .close{position:sticky;top:0;background:var(--surface);z-index:1}
`;

// Only confirmed faults override a normal startup or a command awaiting feedback.
function compactSignal(data, zone, queued, pending, fault, t) {
  if (fault) return ["fault","alert-outline",t("Anomalia","Warning")];
  if (zone === "off") return ["paused","pause",t("Gestione disattivata","Automation disabled")];
  if (pending.some(cmd=>cmd.target==="off") ||
      (["yellow","red"].includes(zone) && data.disconnection_countdown.attributes.entity_id))
    return ["shedding","flash-outline",t("Possibile distacco","Possible disconnection")];
  const status = data.restoration_status.state;
  if (queued.length || pending.some(cmd=>cmd.target==="on")) {
    if (["checking","waiting_power","countdown","suspended","pending_command"].includes(status))
      return ["restoring","timer-sand",t("Ripristino in attesa","Waiting to restore")];
    return ["shed","flash-outline",t("Carico distaccato","Load shed")];
  }
  return [];
}

function summaryHeight(height) {
  return Number.isFinite(height) ? Math.min(200, Math.max(80, Math.round(height))) : 90;
}

function meter(data, t, w, summary = null, help = null) {
  const p = watts(data.real_power), avg = watts(data.average_power), margin = watts(data.available_margin);
  const {yellow_threshold:y, red_threshold:r} = data.zone.attributes;
  const overload = data.zone.state === "red" && margin > 0;
  const scale = Math.max(r * 1.14, p || 0, 1);
  const bar = y > 0 && r >= y ? `
    <div class="bar" style="--y:${100*y/scale}%;--r:${100*r/scale}%">
      ${Number.isFinite(p) ? `<i style="left:${Math.min(99,100*Math.max(0,p)/scale)}%"></i>` : ""}
    </div>` : "";
  const metric = (key,label,value,tone) => {
    const content = `<small>${label}</small><b class="${tone}">${value}</b>`;
    return summary ? `<div>${content}</div>` :
      `<button data-action="${key}" aria-expanded="${help===key}">${content}</button>`;
  };
  const metrics = `<div class="metrics">
    ${metric("margin",t("Margine disponibile","Available margin"),
      overload ? t("Sovraccarico","Overload") : w(margin),overload || margin < 0 ? "negative" : margin > 0 ? "positive" : "")}
    ${metric("average",t("Consumo stabilizzato","Smoothed power"),w(avg),avg > y ? "yellow" : "")}
  </div>`;
  const explanation = help === "margin" ?
    t("È la distanza dalla soglia gialla attiva. Per il ripristino si usa un limite diverso.",
      "Power remaining before the active yellow threshold. Restoration uses a different limit.") +
    ([y,avg,margin].every(Number.isFinite) && !overload ? ` ${w(y)} − ${w(avg)} = ${w(margin)}` : "") :
    help === "average" ? t("È il consumo medio degli ultimi 20 secondi. Ogni lettura pesa in base alla sua durata, così i picchi brevi incidono meno.",
      "Average power over the last 20 seconds. Each reading is weighted by its duration, so brief spikes have less impact.") : "";
  if (summary) {
    return `<ha-card class="power-summary"${summary.signal} style="--summary-height:${summaryHeight(summary.height)}px">
      <button data-action="open">
        <span class="row"><strong class="value">${w(p)}</strong>${summary.zone}</span>
        ${bar || '<span></span>'}${metrics}
        ${summary.error ? `<small role="alert">${t("Verifica il percorso della vista","Check the view path")}</small>` : ""}
      </button></ha-card>`;
  }
  return `<div class="meter"><small>${t("Potenza istantanea","Instantaneous power")}</small>
    <div class="watts">${w(p)}</div>${bar}
    <div class="row"><small>${t("Gialla","Yellow")} · ${w(y)}</small><small>${t("Rossa","Red")} · ${w(r)}</small></div>
    ${metrics}${explanation ? `<small class="explanation">${explanation}</small>` : ""}</div>`;
}

function duration(seconds) {
  const hours = Math.floor(seconds/3600), minutes = Math.floor(seconds/60)%60;
  const rest = seconds%60;
  const pad = n => String(n).padStart(2,"0");
  const parts = [];
  if (hours) parts.push(hours+" h");
  if (minutes || (hours && rest)) parts.push((hours ? pad(minutes) : minutes)+" min");
  if (rest) parts.push((hours || minutes ? pad(rest) : rest)+" s");
  return parts.join(" ");
}

// Anchor to the sensor report, even when opening a popup between samples.
function countdown(entity, seconds) {
  const stamp = Date.parse(entity.last_updated);
  const base = Number.isFinite(stamp) ? Math.min(stamp,Date.now()) : Date.now();
  const value = Number(seconds);
  const end = base + (Number.isFinite(value) ? Math.max(0,value)*1000 : 0);
  return `<span data-deadline="${end}"></span>`;
}

function progress(data, t, w) {
  const result = new Map();
  if (data.automation?.state !== "on") return result;
  const stop = data.disconnection_countdown;
  if (valid(stop) && stop.attributes.entity_id && ["red","yellow"].includes(data.zone.state)) {
    result.set(stop.attributes.entity_id, {
      text:stop.attributes.waiting_for_report && Number(stop.state) === 0
        ? t("In attesa di una nuova lettura","Waiting for a new reading")
        : t("Possibile distacco","Possible disconnection") + " · " + countdown(stop,stop.state)
    });
  }
  const status = data.restoration_status;
  if (!valid(status)) return result;
  const {entity_id,remaining_seconds,expected_w,available_w,missing_w} = status.attributes;
  const phase = {
    backoff:t("Pausa prima del ripristino","Restore backoff"),
    checking:t("Verifica ripristino","Checking restoration"),
    countdown:t("Ripristino","Restoration"),
    load_unavailable:t("Ripristino sospeso · Carico non disponibile","Restoration paused · Load unavailable"),
    waiting_power:t("Ripristino in attesa","Waiting to restore")
  }[status.state];
  if (!entity_id || !phase) return result;
  const timed = ["backoff","countdown"].includes(status.state);
  const missing = missing_w > 0 ? t("Mancano ","Short by ") + w(missing_w) : "";
  const text = phase + (timed ? " · " + countdown(status,remaining_seconds) : missing ? " · " + missing : "");
  const details = missing ? `<details class="phase" data-key="budget">
    <summary><span>${phase}</span><b class="yellow">${missing}</b></summary>
    <div class="row">${t("Potenza prevista","Expected power")}<b>${w(expected_w)}</b></div>
    <div class="row">${t("Potenza disponibile","Available power")}<b>${w(available_w)}</b></div>
    </details>` : "";
  result.set(entity_id,{text,details});
  return result;
}

function loadRow(d, phase, t, w, expanded, entityIcon) {
  const shed = d.shed_by_loadmanager;
  const on = d.state === "on", lost = d.state === "unavailable";
  let state = lost ? t("Non disponibile","Unavailable") : on ? t("Acceso","On") : t("Spento","Off");
  if (shed) state = on || lost ? state + t(" · In coda"," · Queued") : t("Distaccato","Shed");
  if (!d.enabled) state = t("Disabilitato","Disabled") + " · " + state;
  let detail = "";
  if (d.enabled && !phase?.details) {
    if (shed && d.power_w > 0) detail = t("Previsti ","Expected ") + w(d.power_w);
    else if (on && Number.isFinite(d.measured_w)) detail = w(d.measured_w);
    else if (on && d.estimated_w > 0) detail = t("Stima ","Estimate ") + w(d.estimated_w);
  }
  const readings = [[t("Stima","Estimate"),d.estimated_w],[t("Ultima positiva","Last positive"),d.last_positive_w],
    [t("Picco 30 min","30 min peak"),d.recent_peak_w]].filter(([,v])=>v>0)
    .map(([label,v])=>label+" "+w(v));
  if (expanded && d.power_w > 0 && !phase?.details) {
    if (on && Number.isFinite(d.measured_w)) readings.unshift(t("Misurati ","Measured ")+w(d.measured_w));
    detail = t("Previsti ","Expected ") + w(d.power_w);
  }
  if (d.measurement_stale) detail = [detail,t("Lettura non aggiornata","Stale reading")].filter(Boolean).join(" · ");
  const tone = shed ? "red" : lost ? "yellow" : on && d.enabled ? "green" : "";
  const fallback = d.entity_id?.startsWith("climate.") ? "mdi:thermostat" : "mdi:power-plug";
  const label = `<span class="grow">${escapeText(d.name)}<small>${detail}</small></span><span class="status ${tone}">${state}</span>`;
  const row = expanded && readings.length ?
    `<details class="readings" data-key="load-${escapeText(d.entity_id)}"><summary>${label}${icon("chevron-down")}</summary>
      <small>${readings.join(" · ")}</small></details>` : `<div class="reading row">${label}</div>`;
  return `<div class="load ${shed ? "shed" : ""}">
    <span class="badge"><ha-icon aria-hidden="true" icon="${escapeText(entityIcon || fallback)}"></ha-icon>
    <b aria-label="${t("Priorità","Priority")} ${Number(d.priority)}">${Number(d.priority)}</b></span>${row}
    ${phase?.details || (phase ? `<b class="phase yellow">${phase.text}</b>` : "")}</div>`;
}

function logRows(events, t, w, locale, timeZone, expanded, all) {
  const date = new Intl.DateTimeFormat(locale, {timeZone,day:"2-digit",month:"2-digit",year:"numeric"});
  const clock = new Intl.DateTimeFormat(locale, {timeZone,hour:"2-digit",minute:"2-digit"});
  const reasons = {
    external:t("Fuori gestione","External control"),
    cycle_protection:t("Ripristino sospeso per distacchi frequenti","Restoration suspended after frequent shedding"),
    red_threshold:t("Soglia rossa superata","Red threshold exceeded"),
    yellow_threshold:t("Soglia gialla superata","Yellow threshold exceeded"),
    power_available:t("Potenza disponibile","Power available")
  };
  return events.slice(0,expanded ? all ? 20 : 5 : 1).map(e => {
    const when = new Date(Number(e.timestamp)*1000);
    const time = (date.format(when) === date.format(new Date()) ? "" : date.format(when)+" · ") + clock.format(when);
    const restore = e.type === "RIACCENSIONE" || e.type === "EXTERNAL";
    const title = (e.type === "EXTERNAL" ? t("Riaccensione esterna","External activation") : restore ? t("Ripristino","Restored") : t("Distacco","Shed")) + " · " + escapeText(e.device);
    const reason = reasons[e.reason] || t("Motivo non registrato","Reason not recorded");
    if (!expanded) return `${time} · ${title} · ${reason}`;
    const tone = restore ? "green" : e.reason === "red_threshold" ? "red" : "yellow";
    return `<details class="event" data-key="event-${Number(e.timestamp)}">
      <summary><span class="grow"><b class="${tone}">${restore ? "↗" : "↘"}</b> ${title}
      <small>${reason}</small></span><time>${time}</time></summary>
      <small>${t("Priorità","Priority")} ${Number(e.priority)} · ${t("Potenza prevista","Expected power")} ${w(e.power)}</small>
      </details>`;
  }).join("");
}

class LoadManagerCard extends HTMLElement {
  static getConfigElement() { return document.createElement(tag+"-editor"); }
  static getStubConfig(hass) {
    const id = selected({},devices(hass));
    return id ? {device_id:id} : {};
  }
  constructor() {
    super();
    this.attachShadow({mode:"open"});
    this.shadowRoot.innerHTML = `<style>${styles}</style><div id="body"></div><dialog></dialog>`;
    this.body = this.shadowRoot.querySelector("#body");
    this.popup = this.shadowRoot.querySelector("dialog");
    this.open = new Set();
    this.body.addEventListener("pointerdown", e => {
      this.press = null;
      if (e.isPrimary && e.button === 0 && e.target.closest('[data-action="open"]'))
        this.press = {id:e.pointerId,x:e.clientX,y:e.clientY,start:e.timeStamp};
    });
    this.body.addEventListener("pointercancel", () => { this.press = null; });
    this.body.addEventListener("contextmenu", e => {
      if (this.config.hold_action && e.target.closest('[data-action="open"]')) e.preventDefault();
    });
    this.shadowRoot.addEventListener("click", e => {
      const action = e.target.closest("button")?.dataset.action;
      if (action === "open" && e.detail && this.press) {
        const press = this.press;
        this.press = null;
        if (Math.hypot(e.clientX-press.x, e.clientY-press.y) > 12) return;
        if (this.config.hold_action && e.timeStamp-press.start >= 500) {
          this.act("open", this.config.hold_action);
          return;
        }
      }
      if (action) this.act(action);
    });
    this.shadowRoot.addEventListener("change", e => {
      const key = e.target.dataset.switch;
      if (!key) return;
      e.target.checked = this.data[key].state === "on";
      if (key === "automation" && e.target.checked) {
        this.confirming = true;
        this.render();
        this.shadowRoot.querySelector('[data-action="cancel"]')?.focus();
      } else this.command(key);
    });
    this.popup.oncancel = e => { e.preventDefault(); this.act("close"); };
  }
  setConfig(config) {
    this.config = {...config};
    this.pathError = false;
    this.expanded = this.confirming = false;
    this.popup.close();
    this.open.clear();
    this.help = null;
    this.render();
  }
  connectedCallback() {
    this.updateClocks();
  }
  disconnectedCallback() {
    clearTimeout(this.clockTimer);
  }
  updateClocks() {
    clearTimeout(this.clockTimer);
    if (!this.isConnected || !this.target) return;
    const now = Date.now();
    let next = Infinity;
    for (const node of this.target.querySelectorAll("[data-deadline]")) {
      const ms = Number(node.dataset.deadline) - now;
      const seconds = Math.ceil(ms/1000);
      node.textContent = seconds > 0 ? duration(seconds) :
        translate(this.h)("Verifica in corso…","Checking…");
      if (ms > 0) next = Math.min(next,ms - (seconds-1)*1000);
    }
    // Only the text changes. No HA requests or inferred state transitions.
    if (Number.isFinite(next)) this.clockTimer = setTimeout(()=>this.updateClocks(),next);
  }
  getCardSize() {
    if (!this.config?.compact || (this.expanded && this.openBehavior === "expand")) return 8;
    return this.config.compact === "power" ? Math.ceil(summaryHeight(this.config.height)/50) : 2;
  }
  set hass(h) {
    const changed = !this.h || h.entities !== this.h.entities || h.language !== this.h.language ||
      h.config !== this.h.config || Object.values(this.ids || {}).some(id => h.states[id] !== this.h.states[id]);
    this.h = h;
    if (changed) this.render();
  }
  act(action, behavior = this.config.action) {
    if (action === "margin" || action === "average") {
      this.help = this.help === action ? null : action;
    } else if (action === "open") {
      this.pathError = false;
      if (behavior === "navigate") {
        const path = this.config.path;
        if (typeof path !== "string" || !/^\/[a-zA-Z0-9_-]+(?:\/[a-zA-Z0-9_-]+)*\/?$/.test(path)) {
          this.pathError = true;
          this.render();
          return;
        }
        history.pushState(null,"",path);
        window.dispatchEvent(new CustomEvent("location-changed",{detail:{replace:false}}));
        return;
      }
      this.openBehavior = behavior;
      this.expanded = true;
    } else if (action === "close") {
      this.expanded = this.confirming = false;
      this.popup.close();
    } else if (action === "disable") {
      if (this.confirming && this.data.automation?.state === "on") this.command("automation");
      return;
    } else if (action === "cancel") this.confirming = false;
    else {
      if (action === "controls") this.confirming = false;
      if (action === "history") this.open.delete("more");
      if (this.open.has(action)) this.open.delete(action);
      else this.open.add(action);
    }
    this.render();
    if (action === "close") this.shadowRoot.querySelector('[data-action="open"]')?.focus();
  }
  async command(key) {
    const target = this.data[key];
    if (this.pending || !["automation","aggressive"].includes(key) ||
        !["on","off"].includes(target?.state) || this.config.show_controls === false) return;
    const disable = target.state === "on";
    if (key === "automation" && disable && !this.confirming) return;
    this.confirming = this.failed = false;
    const request = {key, expected:disable ? "off" : "on"};
    this.pending = request;
    const fail = () => {
      if (this.pending !== request) return;
      this.pending = null;
      this.failed = true;
      this.render();
    };
    request.timer = setTimeout(fail,10000);
    this.render();
    try {
      await this.h.callService("switch",disable ? "turn_off" : "turn_on",{entity_id:target.entity_id});
    } catch { clearTimeout(request.timer); fail(); }
  }
  controls(t) {
    const toggle = (key,title,description) => {
      const state = this.data[key]?.state;
      const available = ["on","off"].includes(state);
      return `<label><span class="grow">${title}<small>${available ? description : t("Non disponibile","Unavailable")}</small></span>
        <input role="switch" type="checkbox" data-switch="${key}" aria-label="${title}"
        ${state === "on" ? "checked" : ""} ${!available || this.pending || this.confirming ? "disabled" : ""}></label>`;
    };
    const ask = this.confirming ? `<div class="notice" role="alert">
      ${t("Disattivare la gestione automatica? Anche i ripristini verranno sospesi.","Disable automatic management? Restorations will also pause.")}
      <div class="row"><button class="link" data-action="cancel">${t("Annulla","Cancel")}</button>
      <button class="red" data-action="disable">${t("Disattiva","Disable")}</button></div></div>` : "";
    return toggle("automation",t("Gestione automatica","Automatic management"),
      t("Gestisce distacco e ripristino dei carichi.","Automatically sheds and restores loads.")) + ask +
      toggle("aggressive",t("Modalità aggressiva","Aggressive mode"),
      t("Può ridurre soglie e tempi di attesa prima del distacco.","Can lower thresholds and shorten delays before shedding."));
  }
  full(t,w,locale,model) {
    const {head,warning,loads,phases,summary} = model;
    const data = this.data;
    const names = sections(t);
    const section = (key,iconName,info,content) => {
      if (this.config["show_"+key] === false) return "";
      const expanded = this.open.has(key);
      return `<section><button data-action="${key}" aria-expanded="${expanded}">${icon(iconName)}
        <span class="grow">${names[key]}<small>${info}</small></span>${icon(expanded?"chevron-up":"chevron-down")}</button>${content}</section>`;
    };
    const rows = loads.filter(d => this.open.has("loads") || d.shed_by_loadmanager || phases.has(d.entity_id))
      .map(d => loadRow(d,phases.get(d.entity_id),t,w,this.open.has("loads"),
        d.icon || this.h.entities?.[d.entity_id]?.icon || this.h.states[d.entity_id]?.attributes?.icon)).join("");
    const mode = e => e?.state === "on" ? t("attiva","on") : e?.state === "off" ? t("disattivata","off") : "—";
    const modes = t("Automatica ","Automatic ")+mode(data.automation)+t(" · Aggressiva "," · Aggressive ")+mode(data.aggressive);
    const events = valid(data.last_event) ? data.last_event.attributes.events || [] : [];
    const expanded = this.open.has("history"), all = this.open.has("more");
    const log = logRows(events,t,w,locale,this.h.config.time_zone,expanded,all);
    const latest = !valid(data.last_event) ? t("Registro non disponibile","Log unavailable") :
      !events.length ? t("Nessun intervento registrato","No interventions recorded") :
      expanded ? "" : log;
    const more = events.length > 5 ? `<button class="link" data-action="more">${all ?
      t("Mostra solo gli ultimi 5","Show latest 5") : t("Mostra altri ","Show more · ")+(events.length-5)}</button>` : "";
    const version = data.zone.attributes.integration_version;
    return `<ha-card><div class="row head">${head}</div>${meter(data,t,w,null,this.help)}
      ${warning ? `<div class="notice" role="status">${warning}</div>` : ""}
      ${section("loads","format-list-numbered",summary,rows)}
      ${section("controls","tune",modes,this.open.has("controls") ? this.controls(t) : "")}
      ${section("history","history",latest,expanded ? log+more : "")}
      ${version ? `<footer>loadManager v${escapeText(version)}</footer>` : ""}</ha-card>`;
  }

  render() {
    if (!this.config || !this.h) return;
    const h = this.h, cfg = this.config, t = translate(h), locale = language(h);
    const entries = devices(h);
    const id = selected(cfg,entries);
    if (this.device !== id) {
      this.confirming = this.failed = false;
      clearTimeout(this.pending?.timer);
      this.pending = null;
      this.device = id;
    }
    this.ids = entries.get(id) || {};
    const data = this.data = Object.fromEntries(Object.entries(this.ids).map(([k,v])=>[k,h.states[v]]));
    if (this.pending && data[this.pending.key]?.state === this.pending.expected) {
      clearTimeout(this.pending.timer);
      this.pending = null;
    }
    if (data.automation?.state !== "on") this.confirming = false;
    if (!valid(data.zone)) {
      this.popup.close();
      this.expanded = this.confirming = false;
      clearTimeout(this.clockTimer);
      this.target = null;
      this.previous = null;
      this.body.innerHTML = `<ha-card${cfg.compact ? ' data-signal="fault"' : ""}><div class="head">${cfg.compact ? icon("alert-outline") : ""}${t("loadManager non disponibile","loadManager unavailable")}</div></ha-card>`;
      return;
    }
    const num = new Intl.NumberFormat(locale,{maximumFractionDigits:0,useGrouping:"always"});
    const w = value => Number.isFinite(value) ? num.format(value)+" W" : "—";
    const zone = data.zone.state === "power_unavailable" ? data.zone.state :
      data.automation?.state === "off" ? "off" : data.zone.state;
    const labels = {
      off:t("Gestione sospesa","Paused"), startup:t("Stabilizzazione","Starting"),
      power_unavailable:t("Potenza assente","Power unavailable"),
      green:t("Zona verde","Green zone"), yellow:t("Zona gialla","Yellow zone"), red:t("Zona rossa","Red zone")
    };
    const tone = ["green","yellow","red"].includes(zone) ? zone : "";
    const zoneLabel = `<span class="zone ${tone}">${tone ? "● " : ""}${labels[zone] || "—"}</span>`;
    const heading = `${icon("flash-outline")}<strong class="grow">${escapeText(cfg.title || "loadManager")}</strong>`;
    const phases = progress(data,t,w);
    const known = valid(data.managed_loads);
    const loads = known ? data.managed_loads.attributes.loads || [] : [];
    const enabled = loads.filter(d=>d.enabled);
    const queued = loads.filter(d=>d.shed_by_loadmanager);
    const plural = (n,one,many,en) => [n,t(n===1 ? one : many,en)];
    const counts = [
      plural(enabled.length,"abilitato","abilitati","enabled"),
      plural(enabled.filter(d=>!d.shed_by_loadmanager && d.state==="on").length,"acceso","accesi","on"),
      plural(enabled.filter(d=>!d.shed_by_loadmanager && d.state==="off").length,"spento","spenti","off"),
      [queued.length,t("in coda","queued")],
      plural(enabled.filter(d=>d.state==="unavailable").length,"non disponibile","non disponibili","unavailable")
    ];
    const summary = !known ? t("Elenco non disponibile","List unavailable") :
      !loads.length ? t("Nessun carico configurato","No loads configured") :
      !enabled.length ? t("Nessun carico abilitato","No enabled loads") :
      counts.filter(([n])=>n).map(([n,label])=>n+" "+label).join(" · ");
    const warnings = [];
    const attr = data.zone.attributes;
    if (attr.storage_locked) warnings.push(t("Dati salvati illeggibili · Gestione sospesa","Unreadable stored state · Management paused"));
    else if (attr.storage_error) warnings.push(t("Salvataggio fallito · Interventi sospesi","Storage failed · Actions paused"));
    const unknownPower = loads.filter(d=>d.needs_estimate);
    if (unknownPower.length) warnings.push(t("Aggiungi stima o sensore per il ripristino · ","Add an estimate or sensor for restoration · ")+unknownPower.map(d=>escapeText(d.name)).join(", "));
    if (attr.repair_available) warnings.push(t("Impostazioni dell’integrazione → Ripristino dati","Integration settings → Recover data"));
    if (attr.invalid_settings) warnings.push(t("Gestione sospesa · Correggi le impostazioni dell’integrazione","Management paused · Correct integration settings"));
    if (attr.no_shedding_candidate) warnings.push(t("Sovraccarico in corso · Nessun carico disponibile per il distacco",
      "Overload · No load available to shed"));
    if (attr.settings_warnings?.length) warnings.push(t("Verifica impostazioni · ","Check settings · ")+escapeText(attr.settings_warnings.join(", ")));
    if (zone !== "off" && !attr.power_error && attr.irregular_reports)
      warnings.push(t("Aggiornamenti irregolari · ","Irregular updates · ")+num.format(attr.late_reports_pct)+t("% in ritardo","% late"));
    const commands = attr.pending_commands || (attr.pending_command ? [attr.pending_command] : []);
    const diagnostic = warnings.length > 0;
    for (const pending of commands) {
      const device = loads.find(d=>d.entity_id===pending.entity_id);
      const status = pending.uncertain ? t("Verifica manuale necessaria","Manual check required") :
        pending.warned ? t("Nessuna conferma dopo 30 s","No confirmation after 30 s") :
        t("In attesa di conferma","Awaiting confirmation");
      warnings.push(escapeText(device?.name || pending.entity_id) + " · " + status +
        t(" · Ripristini sospesi"," · Restorations paused"));
    }
    for (const load of loads) {
      const reason = {
        missing_power:t("Potenza del carico sconosciuta","Load power unknown"),
        disabled:t("Gestione disabilitata","Management disabled"),
        unavailable:t("Carico non disponibile","Load unavailable"),
        invalid_data:t("Dati da verificare","Check stored data")
      }[load.restore_block];
      if (reason) phases.set(load.entity_id,{text:t("Ripristino bloccato · ","Restoration blocked · ")+reason});
      else if (load.shed_by_loadmanager && !phases.has(load.entity_id))
        phases.set(load.entity_id,{text:t("In coda per il ripristino","Queued for restoration")});
      if (load.suspended_seconds > 0) phases.set(load.entity_id, {
        text:t("Ripristino automatico sospeso","Automatic restoration suspended")+" · "+countdown(data.managed_loads,load.suspended_seconds)
      });
    }
    const staleFirst = !warnings.length && attr.power_status === "stale" && zone !== "off";
    if (zone !== "off" && attr.power_status === "startup") warnings.push(t("In attesa del sensore di potenza","Waiting for power sensor"));
    else if (zone !== "off" && attr.power_status === "stale") warnings.push(t("Ultima lettura della potenza · ","Last power report · ")+num.format(attr.report_age_s)+t(" s fa · Interventi sospesi"," s ago · Actions paused"));
    else if (zone === "power_unavailable") warnings.push(t("Potenza non disponibile · Interventi sospesi","Power unavailable · Actions paused"));
    else if (zone === "off") warnings.push(t("Distacco e ripristino sospesi","Shedding and restoration paused"));
    else if (zone === "startup") warnings.push(t("Stabilizzazione in corso","Stabilization in progress"));
    const incomplete = !known || !valid(data.automation) || !valid(data.restoration_status) || !valid(data.disconnection_countdown);
    if (incomplete)
      warnings.push(t("Alcuni dati di gestione non sono disponibili","Some management data is unavailable"));
    if (this.failed) warnings.push(t("Cambio di stato non confermato","State change not confirmed"));
    if (this.pending) warnings.push(t("In attesa di conferma","Awaiting confirmation"));
    const fault = diagnostic || incomplete || this.failed || zone === "power_unavailable" ||
      attr.power_status === "stale" || (attr.power_error && attr.power_status !== "startup") ||
      commands.some(cmd=>cmd.warned || cmd.uncertain) || data.restoration_status?.state === "load_unavailable";
    const actions = [];
    for (const [key,phase] of phases) {
      const load = loads.find(d=>d.entity_id===key);
      const text = escapeText(load?.name || key)+" · "+phase.text;
      actions.push(text);
      if (!load || cfg.show_loads === false) warnings.push(text);
    }
    const hiddenQueue = queued.filter(d=>!phases.has(d.entity_id));
    if (cfg.show_loads === false && hiddenQueue.length)
      warnings.push(t("Carichi in coda · ","Queued loads · ")+hiddenQueue.map(d=>escapeText(d.name)).join(", "));
    const model = {head:heading+zoneLabel,warning:warnings.join("<br>"),loads,phases,summary};
    const compact = cfg.compact && !this.expanded;
    const popup = cfg.compact && this.expanded && this.openBehavior !== "expand";
    let content;
    const [kind, glyph, hint] = compact ? compactSignal(data,zone,queued,commands,fault,t) : [];
    const signal = kind ? ` data-signal="${kind}"` : "";
    const marker = glyph ? `<span class="signal" role="img" aria-label="${hint}" title="${hint}">${icon(glyph)}</span>` : "";
    if (compact && cfg.compact === "power") {
      content = meter(data,t,w,{height:cfg.height,signal,zone:(marker || (warnings.length ? "⚠ " : ""))+zoneLabel,error:this.pathError});
    } else if (compact) {
      const margin = watts(data.available_margin);
      const info = staleFirst ? t("Lettura scaduta · Interventi sospesi","Stale reading · Actions paused") :
        warnings[0] || actions[0] || (queued.length ? t("In coda · ","Queued · ")+queued.length :
        w(watts(data.real_power))+" · "+(zone === "red" && margin > 0 ?
          '<span class="negative">'+t("Sovraccarico","Overload")+'</span>' : t("Margine disponibile ","Available margin ")+w(margin)));
      content = `<ha-card class="compact"${signal}><button data-action="open"><span class="grow"><span class="row head">${heading}${marker}${zoneLabel}</span>
        <small>${this.pathError ? t("Verifica il percorso della vista","Check the view path") : info}</small></span>${icon("chevron-right")}</button></ha-card>`;
    } else {
      const close = this.expanded ? `<button class="link close" data-action="close">${icon(popup?"close":"chevron-up")}
        ${popup?t("Chiudi","Close"):t("Riduci","Collapse")}</button>` : "";
      content = close+this.full(t,w,locale,model);
    }
    const target = popup ? this.popup : this.body;
    if (popup) this.popup.setAttribute("aria-label",cfg.title || "loadManager");
    else this.popup.replaceChildren();
    // Preserve disclosure, focus and scroll state across controller ticks.
    if (this.previous !== content || this.target !== target) {
      const keys = new Set([...target.querySelectorAll("details[open]")].map(d=>d.dataset.key));
      const focus = this.shadowRoot.activeElement?.dataset;
      const scroll = target.scrollTop;
      target.innerHTML = content;
      for (const d of target.querySelectorAll("details")) d.open = keys.has(d.dataset.key);
      if (focus) [...target.querySelectorAll("button,input")].find(el=>
        (focus.action && el.dataset.action===focus.action) || (focus.switch && el.dataset.switch===focus.switch)
      )?.focus({preventScroll:true});
      target.scrollTop = scroll;
      this.previous = content;
      this.target = target;
    }
    this.updateClocks();
    if (popup && !this.popup.open && this.isConnected) this.popup.showModal();
  }
}

class LoadManagerEditor extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({mode:"open"});
    this.shadowRoot.addEventListener("change",e=>this.update(e.target));
    this.shadowRoot.addEventListener("input",e=>{
      if (e.target.type==="text") this.update(e.target);
    });
  }
  setConfig(config) { this.config = {...config}; this.render(); }
  set hass(h) {
    const changed = !this.h || h.entities!==this.h.entities || h.devices!==this.h.devices ||
      h.language!==this.h.language;
    this.h = h;
    if (changed) this.render();
  }
  update(el) {
    const key = el.name;
    if (!key) return;
    let value = el.type === "checkbox" ? el.checked : el.value;
    if (key === "compact" && value !== "power") value = value === "compact";
    if (key === "height") value = summaryHeight(el.valueAsNumber);
    if (this.config[key]===value) return;
    this.config = {...this.config,[key]:value};
    const id = selected(this.config,devices(this.h));
    if (id) this.config.device_id=id;
    this.dispatchEvent(new CustomEvent("config-changed",{
      detail:{config:this.config},bubbles:true,composed:true
    }));
    if (el.type!=="text") this.render();
  }
  render() {
    if (!this.config || !this.h) return;
    const t=translate(this.h), cfg=this.config, entries=devices(this.h);
    const id=selected(cfg,entries), action=cfg.action||"popup";
    const options = (pairs,current)=>pairs.map(([value,name])=>
      `<option value="${escapeText(value)}" ${value===current?"selected":""}>${escapeText(name)}</option>`).join("");
    const behaviors = [["popup","Popup"],["expand",t("Espansione","Expand")],["navigate",t("Navigazione","Navigate")]];
    const list=[...entries.keys()].map(key=>{
      const d=this.h.devices?.[key];
      return [key,d?.name_by_user || d?.name || "loadManager"];
    });
    if (!entries.has(id)) list.unshift(["",t("Seleziona dispositivo","Select device")]);
    const focus=this.shadowRoot.activeElement;
    const cursor=focus?.selectionStart;
    this.shadowRoot.innerHTML=`<style>
      label{display:block;margin:14px 0;color:var(--primary-text-color)}
      input[type=text],input[type=number],select{display:block;box-sizing:border-box;width:100%;margin-top:5px;padding:12px;
        border:1px solid var(--divider-color);border-radius:8px;font:inherit;color:inherit;background:var(--card-background-color)}
      input[type=checkbox]{accent-color:var(--primary-color);margin-right:8px}
    </style>
    <label>${t("Dispositivo","Device")}<select name="device_id">${options(list,id)}</select></label>
    <label>${t("Titolo","Title")}<input type="text" name="title" value="${escapeText(cfg.title??"loadManager")}"></label>
    <label>${t("Formato","Layout")}<select name="compact">${options([
      ["full",t("Completo","Full")],["compact",t("Compatto","Compact")],
      ["power",t("Riepilogo potenza","Power summary")]],cfg.compact==="power"?"power":cfg.compact?"compact":"full")}</select></label>
    ${cfg.compact==="power"?`<label>${t("Altezza minima (px)","Minimum height (px)")}<input type="number" min="80" max="200" name="height" value="${summaryHeight(cfg.height)}"></label>`:""}
    ${cfg.compact?`<label>${t("Azione al tocco","Tap action")}<select name="action">${options(behaviors,action)}</select></label>
      <label>${t("Pressione prolungata","Hold action")}<select name="hold_action">${options([
      ["",t("Come il tocco","Same as tap")],...behaviors],cfg.hold_action||"")}</select></label>`:""}
    ${cfg.compact && (action==="navigate" || cfg.hold_action==="navigate")?
      `<label>${t("Percorso della vista","View path")}<input type="text" name="path" placeholder="/dashboard/home" value="${escapeText(cfg.path)}"></label>` : ""}
    ${cfg.compact && action==="navigate" && (!cfg.hold_action || cfg.hold_action==="navigate") ? "" :
      Object.entries(sections(t)).map(([key,title])=>
        `<label><input type="checkbox" name="show_${key}" ${cfg["show_"+key]===false?"":"checked"}>${title}</label>`).join("")}`;
    if (focus?.name) {
      const field=this.shadowRoot.querySelector('[name="'+focus.name+'"]');
      field?.focus();
      if (cursor!=null) field?.setSelectionRange(cursor,cursor);
    }
  }
}

if (!customElements.get(tag)) {
  customElements.define(tag+"-editor",LoadManagerEditor);
  customElements.define(tag,LoadManagerCard);
  window.customCards ||= [];
  window.customCards.push({type:tag,name:"loadManager",preview:true});
}
