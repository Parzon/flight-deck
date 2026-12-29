// The five pages of the multi-function display. All text from outside is set as text, never as HTML.

/** Create an element: el("p", "class", "text" or children...). */
export function el(tag, className = "", ...children) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  element.append(...children.filter((child) => child !== null && child !== undefined));
  return element;
}

const heading = (title, note = "") => el("h3", "", title, el("span", "", note));
const unavailable = (what, reading) => [heading(what), el("p", "empty", reading?.why ? `No data: ${reading.why}.` : "No data yet.")];

export function ago(iso, now = new Date()) {
  const minutes = Math.round((now - new Date(iso)) / 60000);
  if (minutes < 1) return "now";
  if (minutes < 60) return `${minutes} min`;
  if (minutes < 60 * 36) return `${Math.round(minutes / 60)} h`;
  return `${Math.round(minutes / 1440)} d`;
}

/** Queues as a flight plan: finished legs, the active one, and those still ahead. */
export function planPage(state) {
  if (!state.queues?.ok) return unavailable("Queues", state.queues);
  const queues = state.queues.value;
  if (!queues.length) return [heading("Queues"), el("p", "empty", "No queues. Ask Claude Code to plan one with /plan-local.")];
  const open = queues.filter((q) => q.done < q.total).length;
  return [heading("Queues", `${open} open of ${queues.length}`), ...queues.map((q) => {
    const phase = q.running ? "active" : q.total && q.done === q.total ? "done" : q.stopped || q.blocked.length ? "stopped" : "ahead";
    const detail = q.running ? `${q.running.task}, attempt ${q.running.attempt}, ${ago(q.running.since)}: ${q.running.title}`
      : q.problem ? q.problem : q.blocked.length ? `Needs you: ${q.blocked.join(", ")}` : q.stopped && q.done < q.total ? "Stopped" : "";
    return el("div", `leg ${phase}`, el("span", "fix"), el("span", "name", q.name), el("span", "count", `${q.done}/${q.total}`), detail ? el("span", "sub", detail) : null);
  })];
}

export function briefPage(state) {
  if (!state.news?.ok) return unavailable("Morning brief", state.news);
  const { date, items } = state.news.value;
  return [heading("Morning brief", date), ...items.map((item) => {
    const link = el("a", "", item.title);
    if (/^https?:\/\//.test(item.url)) { link.href = item.url; link.target = "_blank"; link.rel = "noopener noreferrer"; }
    return el("article", "item", link, item.summary ? el("p", "", item.summary) : null, el("small", "", item.source));
  })];
}

export function fleetPage(state) {
  if (!state.projects?.ok) return unavailable("Projects", state.projects);
  const row = (project) => {
    const name = el("td", project.status, project.title);
    const cells = [project.feasibility, project.daily_use, project.cool, project.gpu_use].map((n) => el("td", "num", String(n ?? "")));
    return el("tr", "", el("td", "", String(project.id).padStart(2, "0")), name, el("td", "", project.verdict.replace("-", " ")), ...cells);
  };
  const head = el("tr", "", ...["", "Project", "Verdict"].map((t) => el("th", "", t)), ...["Can do", "Useful", "Cool", "GPU"].map((t) => el("th", "num", t)));
  const running = state.projects.value.filter((p) => p.status === "running" || p.status === "started").length;
  return [heading("Projects", `${running} under way of ${state.projects.value.length}`), el("table", "fleet", el("thead", "", head), el("tbody", "", ...state.projects.value.map(row)))];
}

const MARKS = { running: ["●", "running"], ok: ["✓", "finished"], failed: ["✕", "failed"], interrupted: ["!", "cut off"] };

/** What last happened on the server, newest first. */
export function logPage(state) {
  if (!state.log) return [heading("Log"), el("p", "empty", "No recorder is set up. Name one in the switchboard.")];
  if (!state.log.ok) return unavailable("Log", state.log);
  const entries = state.log.value;
  if (!entries.length) return [heading("Log"), el("p", "empty", "Nothing has run yet.")];
  const running = entries.filter((entry) => entry.state === "running").length;
  return [heading("Log", `${running} running`), ...entries.map((entry) => {
    const [mark, word] = MARKS[entry.state] ?? ["?", entry.state];
    const sign = el("span", "", mark);
    sign.setAttribute("aria-label", word);
    return el("div", `entry ${entry.state}`, sign, el("span", "what", `${entry.name}: ${entry.title}`), el("span", "when", ago(entry.ended_at ?? entry.started_at)), entry.summary ? el("span", "why", entry.summary) : null);
  })];
}

export const TRENDS = [
  { metric: "gpu.utilization_percent", label: "GPU load", unit: "%", max: 100 },
  { metric: "model.output_tokens_per_second", label: "Tokens per second", unit: "", max: null },
  { metric: "gpu.memory_used_mib", label: "GPU memory", unit: " GiB", max: 48, scale: 1 / 1024 },
  { metric: "gpu.temperature_c", label: "GPU temperature", unit: " °C", max: 100 },
];

/** A line that breaks where there is no data. */
export function trendPath(points, max) {
  let pen = "M";
  return points.map(([, value], i) => {
    if (value === null) { pen = "M"; return ""; }
    const step = `${pen}${((i / Math.max(1, points.length - 1)) * 100).toFixed(2)} ${(100 - (value / max) * 96).toFixed(2)}`;
    pen = "L";
    return step;
  }).join("");
}

export function trendPage(histories) {
  return [heading("Last three hours"), ...TRENDS.map(({ metric, label, unit, max, scale = 1 }) => {
    const points = (histories[metric] ?? []).map(([at, value]) => [at, value === null ? null : value * scale]);
    const values = points.map(([, value]) => value).filter((value) => value !== null);
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 100 100"); svg.setAttribute("preserveAspectRatio", "none"); svg.setAttribute("aria-hidden", "true");
    const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
    path.setAttribute("d", trendPath(points, max ?? Math.max(10, ...values) * 1.1));
    svg.append(path);
    const note = values.length ? `now ${values.at(-1).toFixed(0)}${unit}, peak ${Math.max(...values).toFixed(0)}${unit}` : "no data";
    return el("div", "trend", heading(label, note), svg);
  })];
}
