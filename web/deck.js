// Flight Deck: fetch the state every two seconds, hand it to the instruments, send switches and ideas back.
import { EngineDisplay, PrimaryDisplay } from "./instruments.js";
import { openComm, setMachine, setUpComm } from "./comm.js";
import { demoTalks } from "./demo-talks.js";
import { ago, briefPage, el, fleetPage, logPage, planPage, TRENDS, trendPage } from "./pages.js";

const POLL_MS = 2000;
const TOO_OLD_MS = 45000;           // a reading older than this is treated as failed
const GUARD_OPEN_MS = 5000;
const demo = new URLSearchParams(location.search).has("demo");
const byId = (id) => document.getElementById(id);

const primary = new PrimaryDisplay(byId("pfd"));
const engine = new EngineDisplay(byId("engine"));
let state = {};
let page = "plan";
let histories = {};
let acknowledged = new Set();
let switching = new Set();
let linked = true;

/** The value of a reading, or null when the source failed or has gone quiet. */
function value(name) {
  const reading = state[name];
  if (!linked || !reading?.ok) return null;
  return new Date(state.now) - new Date(reading.at) > TOO_OLD_MS ? null : reading.value;
}

async function getJson(path, options) {
  const response = await fetch(path, { cache: "no-store", signal: AbortSignal.timeout(options ? 35000 : 8000), ...options });
  const door = response.headers.get("X-Front-Door");           // the login in front of the panel, when there is one
  if (response.status === 401 && door) { toLogin(); throw new Error("Please log in again."); }
  const body = await response.json();
  if (!response.ok) throw Object.assign(new Error(body.error ?? `The service answered ${response.status}`), { needs: response.status === 403 && door === "confirm" ? "owner" : body.needs });
  return body;
}

/** The login page has our own address and brings the owner back. Not more than twice a minute, so that it never goes round. */
function toLogin() {
  const last = Number(sessionStorage.getItem("login"));
  if (Date.now() - last < 30000) return;
  sessionStorage.setItem("login", String(Date.now()));
  location.reload();
}

/** Ask the service to change something. Behind the login it may first want to see the owner again (Face ID). */
async function send(path, body) {
  const post = () => getJson(path, { method: "POST", headers: { "Content-Type": "application/json", "X-Flight-Deck": "1" }, body: JSON.stringify(body) });
  try { return await post(); } catch (error) {
    if (error.needs !== "owner") throw error;
    const { confirmOwner } = await import("/front-door/confirm.js");
    if (!(await confirmOwner())) throw new Error("not done, because you did not confirm");
    return post();
  }
}

/** Some switches could lock the owner out. Say what will happen; leaving it on is the first answer. */
function understands(what) {
  const dialog = byId("consequence");
  byId("consequence-text").textContent = what;
  dialog.returnValue = "";
  dialog.showModal();
  byId("consequence-leave").focus();
  return new Promise((resolve) => { dialog.addEventListener("close", () => resolve(dialog.returnValue === "off"), { once: true }); });
}

// ---- glareshield ----

function drawModes(gpu, model) {
  const running = value("queues")?.find((queue) => queue.running);
  const lent = gpu !== null && gpu.mode !== "code";          // the model is off on purpose: say so, without alarm
  const modes = [
    ["GPU mode", gpu ? { code: "Coding", media: "Media", switching: "Switching" }[gpu.mode] ?? gpu.mode : "XX", gpu ? "chosen" : "act"],
    ["Model", model ? model.id ?? "Off" : lent ? "GPU lent" : "XX", model ? "" : lent ? "none" : "act"],
    ["Queue", running ? running.name : "Idle", running ? "" : "none"],
    ["Sessions", model ? `${model.slots_busy} of ${model.slots_total}` : lent ? "None" : "XX", model ? (model.waiting ? "look" : "") : lent ? "none" : "act"],
    ["Link", demo ? "Demo" : linked ? "Live" : "Lost", demo ? "chosen" : linked ? "" : "act"],
  ];
  byId("fma").replaceChildren(...modes.map(([name, text, tone]) => el("div", "", el("dt", "", name), el("dd", tone, text))));
}

/** The instruments in words: what a phone shows instead of the gauges. */
function drawFacts(gpu, model) {
  const host = value("host");
  const gib = (mib) => (mib / 1024).toFixed(0);
  const facts = [
    ["Language model", model ? `${model.slots_busy} of ${model.slots_total} places taken${model.waiting ? `, ${model.waiting} waiting` : ""}` : gpu && gpu.mode !== "code" ? "off, the GPU is lent" : "unknown"],
    ["Graphics card", gpu ? `${gpu.temperature_c} °C, ${gpu.utilization_percent}% busy` : "unknown"],
    ["Its memory", gpu ? `${gib(gpu.memory_used_mib)} of ${gib(gpu.memory_total_mib)} GiB` : "unknown"],
    ["Memory", host ? `${gib(host.memory_used_mib)} of ${gib(host.memory_total_mib)} GiB` : "unknown"],
    ["Disk", host ? `${host.disk_free_gib.toFixed(0)} GiB free` : "unknown"],
    ["Load", host ? `${host.load_1m.toFixed(1)} on ${host.cores} cores` : "unknown"],
  ];
  byId("facts").replaceChildren(...facts.map(([name, text]) => el("div", "", el("dt", "", name), el("dd", text === "unknown" ? "act" : "", text))));
}

function drawAlerts() {
  const alerts = linked ? value("alerts") ?? [{ level: "caution", code: "alerts", text: "Alert monitor failed" }]
    : [{ level: "warning", code: "link", text: "No link to the deck service" }];
  const lines = alerts.map(({ level, text }) => el("li", level, `${level === "warning" ? "■" : level === "caution" ? "▲" : "–"} ${text}`));
  byId("alerts").replaceChildren(...(lines.length ? lines : [el("li", "normal", "All systems normal")]));
  const live = new Set(alerts.map((alert) => alert.code));
  acknowledged = new Set([...acknowledged].filter((code) => live.has(code)));
  for (const level of ["warning", "caution"]) {
    const current = alerts.filter((alert) => alert.level === level);
    const light = byId(`master-${level}`);
    light.classList.toggle("lit", current.length > 0);
    light.classList.toggle("seen", current.every((alert) => acknowledged.has(alert.code)));
    light.setAttribute("aria-label", current.length ? `${current.length} ${level}${current.length > 1 ? "s" : ""}. Press to acknowledge` : `No ${level}`);
    light.onclick = () => { for (const { code } of current) acknowledged.add(code); drawAlerts(); };
  }
}

function drawClock() {
  const now = new Date();
  byId("clock-local").textContent = now.toLocaleTimeString("en-GB");
  byId("clock-utc").textContent = `${now.toISOString().slice(11, 16)} UTC`;
  const jobs = (value("services") ?? []).filter((service) => service.next_run_at)
    .map((service) => ({ name: service.title, at: new Date(service.next_run_at) })).filter(({ at }) => at - now > 20 * 60000);
  primary.setDay(now, jobs);
}

// ---- overhead ----

function switchBay(service) {
  const on = service.state === "on" || service.state === "starting";
  const toggle = el("button", "toggle", el("span", "nut"), el("span", "bat"), service.guarded ? el("span", "guard") : null);
  toggle.type = "button";
  toggle.setAttribute("role", "switch");
  toggle.setAttribute("aria-checked", String(on));
  toggle.setAttribute("aria-label", `${service.title}${service.guarded ? ", guarded: press twice" : ""}`);
  toggle.disabled = switching.has(service.id);
  toggle.addEventListener("click", () => {
    if (service.guarded && !toggle.classList.contains("lifted")) {
      toggle.classList.add("lifted");
      setTimeout(() => toggle.classList.remove("lifted"), GUARD_OPEN_MS);
      return;
    }
    flip(service, !on, toggle);
  });
  const legend = { on: "On", off: "Off", starting: "Starting", failed: "Fault" }[service.state] ?? "?";
  return el("div", "bay", el("h3", "", service.title), toggle, el("span", `legend ${service.state}`, legend), el("p", "", service.note ?? service.purpose));
}

let overheadDrawn = "";
function drawOverhead() {
  const services = value("services");
  const signature = JSON.stringify([services?.map(({ id, state: s, guarded, note: why }) => [id, s, guarded, why]), [...switching], linked]);
  if (signature === overheadDrawn || document.querySelector(".toggle.lifted")) return;      // do not close a guard under the finger
  overheadDrawn = signature;
  byId("switches").replaceChildren(...(services ? services.map(switchBay) : [el("p", "", linked ? `Switches unavailable: ${state.services?.why ?? "no data"}` : "Switches unavailable: no link")]));
}

async function change(service, on) {
  const path = `api/services/${encodeURIComponent(service.id)}`;
  try { return await send(path, { on, confirmed: service.guarded }); } catch (error) {
    if (error.needs !== "understood") throw error;
    return (await understands(error.message)) ? send(path, { on, confirmed: service.guarded, understood: true }) : {};
  }
}

async function flip(service, on, toggle) {
  toggle.classList.remove("lifted");
  switching.add(service.id);
  toggle.setAttribute("aria-checked", String(on));
  try {
    if (demo) service.state = on ? "on" : "off";
    else Object.assign(service, await change(service, on));
  } catch (error) {
    note(`${service.title}: ${error.message}`, true);
  }
  switching.delete(service.id);
  overheadDrawn = "";
  drawOverhead();
}

// ---- multi-function display ----

function drawPage() {
  const pages = { plan: planPage, brief: briefPage, fleet: fleetPage, log: logPage, trend: () => trendPage(histories) };
  const screen = byId("page");
  const scroll = screen.scrollTop;
  screen.replaceChildren(...pages[page](linked ? state : {}));
  screen.scrollTop = scroll;
  screen.setAttribute("aria-labelledby", `tab-${page}`);
  for (const tab of document.querySelectorAll("[role=tab]")) {
    const chosen = tab.id === `tab-${page}`;
    tab.setAttribute("aria-selected", String(chosen));
    tab.tabIndex = chosen ? 0 : -1;
  }
}

async function loadTrends() {
  if (demo) { histories = Object.fromEntries(TRENDS.map(({ metric }, i) => [metric, demoHistory(i)])); return; }
  const answers = await Promise.allSettled(TRENDS.map(({ metric }) => getJson(`api/history?metric=${metric}&minutes=180`)));
  answers.forEach((answer, i) => { if (answer.status === "fulfilled") histories[TRENDS[i].metric] = answer.value.points; });
}

const demoHistory = (seed) => Array.from({ length: 180 }, (_, i) => [null, i > 96 && i < 108 ? null
  : [70, 28, 34000, 74][seed] * (1 + 0.22 * Math.sin(i / (9 + seed * 3)) + 0.06 * Math.sin(i * 1.7))]);

// ---- flight computer ----

function note(text, bad = false) {
  byId("idea-note").textContent = text;
  byId("idea-note").classList.toggle("bad", bad);
}

function drawIdeas() {
  const ideas = value("ideas");
  byId("idea-count").textContent = ideas ? `${ideas.open} open` : "XX";
  byId("idea-list").replaceChildren(...(ideas?.latest ?? []).map((idea) => el("li", "", el("span", "", idea.text), el("span", "", idea.status === "open" ? ago(idea.at) : idea.status))));
}

function savedIdea(idea) {
  const ideas = value("ideas");
  if (ideas && !ideas.latest.some(({ id }) => id === idea.id)) { ideas.latest = [idea, ...ideas.latest].slice(0, 5); ideas.open += 1; }
  note("Idea saved for Claude Code");
  drawIdeas();
}

byId("idea-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const box = byId("idea-text");
  const text = box.value.trim();
  if (!text) { note("Nothing to save yet", true); return; }
  try {
    const idea = demo ? { id: "demo", text, at: new Date().toISOString(), status: "open" } : await send("api/ideas", { text });
    box.value = "";
    savedIdea(idea);
  } catch (error) {
    note(`Not saved: ${error.message}`, true);          // the text stays in the box
  }
});
byId("idea-talk").addEventListener("click", async () => {
  const text = byId("idea-text").value.trim();
  if (await openComm({ text })) { byId("idea-text").value = ""; note(""); }
});
setUpComm(demo ? demoTalks(savedIdea) : { get: getJson, send, onSent: savedIdea });
byId("idea-text").addEventListener("keydown", (event) => {
  if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) byId("idea-form").requestSubmit();
});

// ---- the loop ----

function drawAll() {
  const gpu = value("gpu"); const model = value("model"); const host = value("host"); const claude = value("claude");
  primary.setGpu(gpu);
  setMachine(gpu, model);
  primary.setSpeed(model ? model.output_tokens_per_second : null);
  engine.setGpu(gpu); engine.setHost(host); engine.setModel(model);
  engine.setTokens(model ? model.output_tokens_today : null, claude ? claude.output_tokens_today : null);
  byId("pfd-text").textContent = gpu ? `GPU load ${gpu.utilization_percent} percent, memory ${(gpu.memory_used_mib / 1024).toFixed(1)} of ${(gpu.memory_total_mib / 1024).toFixed(0)} GiB, ${model?.output_tokens_per_second?.toFixed(0) ?? "unknown"} tokens per second` : "GPU data unavailable";
  byId("engine-text").textContent = gpu ? `GPU ${gpu.temperature_c} degrees, ${gpu.power_watts.toFixed(0)} watts` : "GPU data unavailable";
  drawFacts(gpu, model);
  drawModes(gpu, model); drawAlerts(); drawClock(); drawOverhead(); drawIdeas(); drawPage();
}

/** In the demonstration the sample moves a little, so the instruments can be seen working. */
function stirSample() {
  const t = Date.now() / 1000;
  for (const reading of Object.values(state)) if (reading?.ok) reading.at = new Date().toISOString();
  state.now = new Date().toISOString();
  Object.assign(state.gpu.value, { utilization_percent: Math.round(78 + 14 * Math.sin(t / 6)), power_watts: 262 + 24 * Math.sin(t / 5), temperature_c: Math.round(77 + 3 * Math.sin(t / 11)) });
  state.model.value.output_tokens_per_second = 38 + 6 * Math.sin(t / 4);
  state.model.value.output_tokens_today += 80;
}

async function refresh() {
  try {
    if (demo) { if (!state.now) state = await getJson("sample-state.json"); stirSample(); }
    else state = await getJson("api/state");
    linked = true;
  } catch (error) { linked = false; console.warn("No state:", error.message); }
  drawAll();
}

async function choosePage(name) {
  page = name;
  if (name === "trend") await loadTrends();
  drawPage();
}

for (const tab of document.querySelectorAll("[role=tab]")) {
  tab.addEventListener("click", () => choosePage(tab.id.slice(4)));
  tab.addEventListener("keydown", (event) => {
    const step = { ArrowRight: 1, ArrowLeft: -1 }[event.key];
    if (!step) return;
    const tabs = [...document.querySelectorAll("[role=tab]")];
    const next = tabs[(tabs.indexOf(tab) + step + tabs.length) % tabs.length];
    next.focus(); next.click();
  });
}

setInterval(drawClock, 1000);
setInterval(() => { if (!document.hidden) refresh(); }, POLL_MS);
setInterval(() => { if (page === "trend" && !document.hidden) loadTrends(); }, 30000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
refresh();

// on the address of the Captain this is his panel, and there is a way back
byId("home").hidden = !location.pathname.startsWith("/panel");
