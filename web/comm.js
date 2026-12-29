// The talk with the orchestrator: a head-up display over the cockpit. Text from the model is set as text, never as HTML.
import { Core } from "./core.js";
import { ago, el } from "./pages.js";

const WATCH_MS = 450;
const byId = (id) => document.getElementById(id);
const dialog = byId("comm");
const core = new Core(byId("core"));

let api = null;             // { get(path), send(path, body), onSent(idea) }, from deck.js
let talk = null;            // the open talk; null for a new one
let watching = 0;
let seenText = 0;
let drawnTalk = "";
let failure = "";           // why the last request failed; the talk's own problem comes from the service

const busy = () => talk !== null && (talk.state === "thinking" || talk.state === "writing");

export function setUpComm(connection) {
  api = connection;
  byId("comm-close").addEventListener("click", () => dialog.close());
  byId("comm-new").addEventListener("click", () => { show(null); byId("comm-text").focus(); });
  dialog.addEventListener("close", () => { core.stop(); clearTimeout(watching); });
  dialog.addEventListener("click", (event) => { if (event.target === dialog) dialog.close(); });
  byId("comm-form").addEventListener("submit", (event) => { event.preventDefault(); say(); });
  byId("comm-text").addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing && matchMedia("(pointer: fine)").matches) { event.preventDefault(); say(); }
  });
  byId("comm-text").addEventListener("input", fitBox);
  byId("brief-write").addEventListener("click", () => act("brief"));
  byId("brief-form").addEventListener("submit", (event) => { event.preventDefault(); sendBrief(); });
}

/** Open the display with a new talk that begins with `text`, or with the talk `id`, or empty. */
export async function openComm({ text = "", id = null } = {}) {
  if (!dialog.open) dialog.showModal();
  core.start();
  failure = "";
  if (id) await load(id); else show(null);
  byId("comm-text").value = text;
  fitBox();
  if (matchMedia("(pointer: fine)").matches) byId("comm-text").focus();
  drawList();
  if (text) return say();
  return true;
}

export function setMachine(gpu, model) { core.setMachine(gpu?.utilization_percent ?? null, model?.output_tokens_per_second ?? null); }

function fitBox() {
  const box = byId("comm-text");
  box.style.height = "auto";
  box.style.height = `${Math.min(180, box.scrollHeight + 2)}px`;
}

async function drawList() {
  try {
    const { talks } = await api.get("/api/talks");
    byId("comm-list").replaceChildren(...talks.map(({ id, title, state, changed_at: at }) => {
      const row = el("button", id === talk?.id ? "chosen" : "", el("span", "", title), el("span", `mark ${state}`, state === "sent" ? "With Claude" : state === "ready" ? ago(at) : "Answering"));
      row.type = "button";
      row.addEventListener("click", () => load(id));
      return el("li", "", row);
    }));
    byId("comm-list-empty").hidden = talks.length > 0;
  } catch (error) { console.warn("No list of talks:", error.message); }
}

async function load(id) {
  try { show(await api.get(`/api/talks/${id}`)); failure = ""; } catch (error) { failure = error.message; }
  draw();
  drawList();
}

function show(next) {
  const before = talk;
  if (next?.id !== before?.id) { byId("brief-text").value = ""; seenText = 0; drawnTalk = ""; }
  talk = next;
  if (next?.brief && next.brief !== before?.brief) byId("brief-text").value = next.brief;
  if (next && !next.live && before?.live && before.id === next.id) drawList();
  const text = next?.live?.text.length ?? 0;
  if (text > seenText) core.pulse(text - seenText);
  seenText = text;
  draw();
  clearTimeout(watching);
  if (busy() && dialog.open) watching = setTimeout(watch, WATCH_MS);
}

async function watch() {
  const id = talk?.id;
  try {
    const next = await api.get(`/api/talks/${id}`);
    failure = "";
    if (talk?.id === id) show(next);
  } catch (error) {
    failure = `No link: ${error.message}. Your text is safe on the server.`;
    draw();
    if (talk?.id === id && dialog.open) watching = setTimeout(watch, 3000);
  }
}

async function request(path, body) {
  failure = "";
  try { return await api.send(path, body); } catch (error) { failure = error.message; draw(); return null; }
}

async function say() {
  const box = byId("comm-text");
  const text = box.value.trim();
  if (!text || busy()) return false;
  byId("comm-say").disabled = true;                       // a second press must not send it twice
  const next = await request(talk ? `/api/talks/${talk.id}` : "/api/talks", { text });
  byId("comm-say").disabled = false;
  if (!next) return false;                                // the text stays in the box
  box.value = "";
  fitBox();
  show(next);
  drawList();
  return true;
}

async function act(action) {
  if (!talk || busy()) return;
  const next = await request(`/api/talks/${talk.id}/${action}`, {});
  if (next) show(next);
}

async function sendBrief() {
  const text = byId("brief-text").value.trim();
  if (!talk || !text || busy() || talk.state === "sent") return;
  const both = await request(`/api/talks/${talk.id}/idea`, { text });
  if (!both) return;
  show(both.talk);
  drawList();
  api.onSent(both.idea);
}

// ---- drawing ----

/** Text with **strong** words; everything else as it is. */
function spoken(text) {
  return text.split(/\*\*(.+?)\*\*/gs).map((part, i) => (i % 2 ? el("strong", "", part) : part));
}

function said(who, text, note = "", live = false) {
  return el("li", `from-${who}${live ? " live" : ""}`, el("span", "who", who === "owner" ? "You" : "Deck", note ? el("time", "", note) : null), el("p", "", ...spoken(text)));
}

const clock = (at) => new Date(at).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });

function drawTalk() {
  const list = byId("comm-talk");
  const live = talk?.live;
  const signature = JSON.stringify([talk?.id, talk?.messages.length, talk?.state, talk?.problem, live, failure]);
  if (signature === drawnTalk) return;
  drawnTalk = signature;
  const atEnd = list.scrollHeight - list.scrollTop - list.clientHeight < 60;
  const lines = (talk?.messages ?? []).map(({ who, text, at }) => said(who, text, clock(at)));
  if (talk?.state === "thinking" && live?.text) lines.push(said("deck", live.text, "", true));
  const problem = failure || (talk?.problem ? `No answer: ${talk.problem}.` : "");
  if (problem) {
    const again = el("button", "key", "Ask again");
    again.type = "button";
    again.addEventListener("click", () => act("retry"));
    lines.push(el("li", "problem", el("p", "", problem), talk?.problem && talk.messages.at(-1).who === "owner" ? again : null));
  }
  list.replaceChildren(...lines);
  byId("comm-empty").hidden = lines.length > 0;
  if (atEnd || !live) list.scrollTop = list.scrollHeight;
}

function drawBrief() {
  const sent = talk?.state === "sent";
  const has = Boolean(talk?.brief);
  const writing = talk?.state === "writing";
  byId("brief-text").hidden = !has && !writing;
  byId("brief-text").readOnly = sent || writing;
  if (writing) byId("brief-text").value = talk.live?.text ?? "";
  byId("brief-empty").hidden = has || writing;
  byId("brief-write").disabled = !talk || busy() || sent || talk.messages.length < 2;
  byId("brief-write").textContent = has ? "Write it again" : "Write the brief";
  byId("brief-send").disabled = !has || busy() || sent;
  byId("brief-state").textContent = sent ? "With Claude Code. It is offered in the next session." : writing ? "Writing" : has ? "Edit it if you like, then send." : "";
  dialog.classList.toggle("has-brief", has || writing);
}

function draw() {
  const speaking = Boolean(talk?.live?.text);
  const state = failure || talk?.problem ? "problem" : busy() ? (speaking ? "speaking" : "thinking") : "idle";
  core.setState(state);
  dialog.dataset.state = state;
  const activity = talk?.live?.activity;
  byId("core-state").textContent = { problem: "Needs you", idle: talk?.state === "sent" ? "Handed over" : "Ready", thinking: activity || "Thinking", speaking: talk?.state === "writing" ? "Writing the brief" : "Answering" }[state];
  byId("comm-title").textContent = talk?.title ?? "New idea";
  byId("comm-text").disabled = talk?.state === "sent";
  byId("comm-text").placeholder = talk?.state === "sent" ? "This talk is closed. Start a new one." : talk ? "Your answer" : "What is the idea?";
  byId("comm-say").disabled = busy() || talk?.state === "sent";
  drawTalk();
  drawBrief();
}
