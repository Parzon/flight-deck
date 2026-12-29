// A pretend orchestrator for the demonstration (?demo): answers from a short script, keeps nothing.

const REPLIES = [
  "That could live inside **11 Second Brain**, which already turns photos of documents into text. Handwriting is the new part.\n\nIs it for finding notes again, or for getting clean text to work with? I would guess finding them.",
  "Then the first version can be small: a folder on the phone, one photo per page, and a search box that shows the photo next to the words. Reading the handwriting badly is fine as long as search finds the page.\n\nShall I write that down?",
];
const BRIEF = "Handwritten notes you can search\n\nThe owner photographs a page, and finds it again later by any word on it.\n\nWhy: \"I write everything by hand and never find it again.\"\n\nBelongs to: 11 Second Brain.\n\nFirst version: one folder of photos, text read by the local vision model, one search box that shows the photo.\n\nLeft out: clean transcripts, editing, sorting.\n\nOpen: how well the model reads this handwriting. Try ten pages first.";

export function demoTalks(onSent) {
  const talks = new Map();
  const now = () => new Date().toISOString();
  const copy = (talk) => structuredClone(talk);

  function answer(talk, state, text, done) {
    Object.assign(talk, { state, live: { text: "", activity: "" }, problem: null });
    setTimeout(() => { talk.live = { text: "", activity: "Reading 11-second-brain.md" }; }, 700);
    const words = text.split(/(?<= )/);
    words.forEach((_, i) => setTimeout(() => { talk.live = { text: words.slice(0, i + 1).join(""), activity: "" }; }, 2200 + i * 45));
    setTimeout(() => { Object.assign(talk, { state: "ready", live: null, changed_at: now() }); done(); }, 2400 + words.length * 45);
  }

  function reply(talk) {
    const text = REPLIES[Math.min(REPLIES.length - 1, talk.messages.filter(({ who }) => who === "deck").length)];
    answer(talk, "thinking", text, () => talk.messages.push({ who: "deck", text, at: now() }));
  }

  return {
    onSent,
    async get(path) {
      const id = path.split("/")[3];
      if (id) return copy(talks.get(id));
      return { enabled: true, talks: [...talks.values()].reverse().map(({ id: key, title, state, changed_at }) => ({ id: key, title, state, changed_at })) };
    },
    async send(path, body) {
      const [, , , id, action] = path.split("/");
      if (!id) {
        const talk = { id: `demo-${talks.size}`, title: body.text.split("\n")[0].slice(0, 70), state: "ready", messages: [{ who: "owner", text: body.text, at: now() }], brief: null, problem: null, live: null, changed_at: now() };
        talks.set(talk.id, talk);
        reply(talk);
        return copy(talk);
      }
      const talk = talks.get(id);
      if (action === "idea") {
        Object.assign(talk, { state: "sent", brief: body.text });
        return { talk: copy(talk), idea: { id: talk.id, text: body.text, at: now(), status: "open" } };
      }
      if (action === "brief") answer(talk, "writing", BRIEF, () => { talk.brief = BRIEF; });
      else { talk.messages.push({ who: "owner", text: body.text, at: now() }); reply(talk); }
      return copy(talk);
    },
  };
}
