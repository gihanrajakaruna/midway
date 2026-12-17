// Midway setup: a conversation that turns what you say or type into facts in the ontology.
// It talks to the local setup server (lib/midway/setup_server.py). What it notes is kept when you carry on, so a
// correction in your next reply changes it first.

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
const el = (tag, props = {}, ...children) => { const e = Object.assign(document.createElement(tag), props); e.append(...children); return e; };
const clone = id => $(`#${id}`).content.firstElementChild.cloneNode(true);
const slug = text => text.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
const lit = text => JSON.stringify(String(text)); // a JSON string is also a valid Turtle string
const className = cls => cls.replace(/^mw:/, "").replace(/([a-z])([A-Z])/g, "$1 $2");
const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)").matches;
const PALETTE = ["#2a9d8f", "#e0a33a", "#4a7fc1", "#d0643b", "#7aa33f", "#9b6bb5", "#3fb0c9", "#c25b86", "#8c7a5b", "#5b8c85", "#b8a03a", "#6c7a96"];

let sections = [];
const done = new Set();
let state = {}, clip, network, nodes, found = null;

// ----- plumbing -----

async function api(path, body, raw = false) {
  const res = await fetch(path, body === undefined ? {} : {
    method: "POST", body: raw ? body : JSON.stringify(body),
    headers: { "Content-Type": raw ? body.type || "application/octet-stream" : "application/json" },
  });
  if (res.headers.get("Content-Type")?.startsWith("audio/")) return res.blob();
  const data = await res.json();
  if (res.ok && !data.error && data.ok !== false) return data;
  throw Object.assign(new Error(data.error || data.problems?.join(" ") || "That did not work."), { problems: data.problems });
}

function toast(text, bad = false) {
  const box = $("#toast");
  box.textContent = text;
  box.className = bad ? "show bad" : "show";
  clearTimeout(box.timer);
  box.timer = setTimeout(() => (box.className = ""), bad ? 7000 : 3500);
}

// Runs work while the button shows a spinner; reports any failure and then returns undefined.
async function busy(button, work) {
  button.disabled = true;
  button.classList.add("busy");
  try { return await work(); } catch (e) { toast(e.message, true); }
  finally { button.disabled = false; button.classList.remove("busy"); }
}

const store = {
  get(key, fallback) { try { return JSON.parse(localStorage.getItem(`midway.${key}`)) ?? fallback; } catch { return fallback; } },
  set(key, value) { try { localStorage.setItem(`midway.${key}`, JSON.stringify(value)); } catch { /* private window */ } },
};

// ----- voice -----

const voiceOn = () => state.settings?.voice.provider === "elevenlabs" && state.voiceKey;

async function speak(text, always = false) {
  if (!text || !voiceOn() || !(always || state.settings.voice.speak_questions)) return;
  clip?.pause();
  try {
    clip = new Audio(URL.createObjectURL(await api("/api/tts", { text })));
    await clip.play();
  } catch (e) { if (always) toast(e.message, true); } // a blocked autoplay is not worth a message
}

async function record(button, heard) {
  if (button.recorder) return button.recorder.stop();
  let stream;
  try { stream = await navigator.mediaDevices.getUserMedia({ audio: true }); }
  catch { return toast("The microphone is blocked. Allow it in the browser, or type instead.", true); }
  const recorder = new MediaRecorder(stream), chunks = [];
  recorder.ondataavailable = e => chunks.push(e.data);
  recorder.onstop = () => {
    stream.getTracks().forEach(track => track.stop());
    button.recorder = null;
    button.classList.remove("recording");
    button.setAttribute("aria-label", "Speak your answer");
    busy(button, async () => heard((await api("/api/stt", new Blob(chunks, { type: recorder.mimeType }), true)).text.trim()));
  };
  clip?.pause();
  recorder.start();
  button.recorder = recorder;
  button.classList.add("recording");
  button.setAttribute("aria-label", "Stop and write it down");
}

// ----- steps -----

function go(index) {
  const current = Math.max(0, Math.min(sections.length - 1, index));
  sections.forEach((s, i) => (s.hidden = i !== current));
  $$("#steps button").forEach((b, i) => (i === current ? b.setAttribute("aria-current", "step") : b.removeAttribute("aria-current")));
  history.replaceState(null, "", `#${sections[current].id}`);
  scrollTo({ top: 0, behavior: reducedMotion ? "auto" : "smooth" });
  sections[current].dispatchEvent(new Event("enter"));
}

function markDone(id, yes = true) {
  yes ? done.add(id) : done.delete(id);
  const complete = Boolean(state.settings?.setup?.completed); // whatever is still open then is optional
  sections.forEach((s, i) => $$("#steps li")[i].classList.toggle("done", complete || done.has(s.id)));
  $("#progress").style.width = complete ? "100%" : `${(done.size / sections.length) * 100}%`;
  $("#progress-text").textContent = complete ? "Setup complete" : done.size ? `${done.size} of ${sections.length} steps done` : "Getting started";
}

function buildSteps() {
  sections = $$("main > section");
  sections.forEach((section, i) => {
    $("#steps").append(el("li", {}, el("button", { type: "button", onclick: () => go(i) },
      el("span", { className: "dot", textContent: i + 1 }), section.dataset.title)));
    $(".eyebrow", section).textContent = `Step ${i + 1} of ${sections.length}`;
    const back = i ? el("button", { type: "button", textContent: "Back", onclick: () => go(i - 1) }) : el("span");
    const next = i && sections[i + 1] ? [el("button", { type: "button", className: "next", textContent: `Continue to ${sections[i + 1].dataset.title}`, onclick: () => go(i + 1) })] : [];
    section.append(el("nav", { className: "step-nav" }, back, ...next));
  });
}

async function refresh() {
  state = await api("/api/state");
  showOrg();
  showTopics(state.topics);
  $("#made-by").hidden = !state.madeBy;
  $("#made-by").textContent = `Midway by ${state.madeBy}`;
  document.body.classList.toggle("voice-on", Boolean(voiceOn()));
  markDone("you", Boolean(state.principal));
  markDone("personas", signInsNeeded() === 0);
  markDone("knowledge", state.facts.personal + state.facts.business > 0);
  markDone("end", Boolean(state.settings.setup?.completed));
  markDone("voice", state.settings.voice.provider === "off" || state.voiceKey);
  $("#key-status").textContent = state.voiceKey ? "A key is saved in the keychain. Paste a new one to replace it." : "No key saved yet.";
}

// ----- You and Voice -----

function fillForms() {
  const p = state.principal || {}, you = $("#you-form").elements, voice = $("#voice-form").elements, v = state.settings.voice;
  Object.entries({ principal: p.principalName, call_name: p.callName, job_title: p.jobTitle, organisation: p.organisationName || state.org.organisation, orchestrator: p.orchestratorName, pronouns: p.pronouns })
    .forEach(([name, value]) => (you[name].value = value || ""));
  voice.provider.value = v.provider;
  voice.voice_id.value = v.voice_id;
  voice.speak.checked = v.speak_questions;
  showProvider();
}

// ----- Organisation -----

function showOrg() {
  const o = state.org, status = $("#org-status");
  $("#join").hidden = o.joined;
  status.hidden = !o.joined;
  if (o.joined && o.maintainer) status.replaceChildren(
    el("p", {}, el("strong", { textContent: "This install keeps the business's knowledge. " }), o.remote || "On this machine only."),
    el("p", { className: "hint", textContent: `Business: ${o.places.business}. Personal: ${o.places.personal}.` }));
  else if (o.joined) status.replaceChildren(
    el("p", {}, el("strong", { textContent: "Reading your organisation's shared knowledge. " }), o.remote),
    el("p", { className: "hint", textContent: `${o.graphs.length} shared graphs: ${o.graphs.join(", ")}. Setup now asks only about you.` }));
}

$("#org-form").onsubmit = e => {
  e.preventDefault();
  busy(e.submitter, async () => {
    const reply = await api("/api/join", Object.fromEntries(new FormData(e.target)));
    toast(reply.note);
    location.hash = "#you";
    location.reload(); // the steps change once the shared knowledge is in
  });
};

$("#you-form").onsubmit = e => {
  e.preventDefault();
  const body = Object.fromEntries(new FormData(e.target));
  busy(e.submitter, async () => {
    await api("/api/install", body);
    await refresh();
    toast(`Thanks, ${body.call_name}. ${body.orchestrator} knows who you are now.`);
    go(sections.indexOf($("#you")) + 1);
  });
};

$("#you-form").elements.principal.oninput = e => { // a first guess at what to call them, until they say
  const call = $("#you-form").elements.call_name;
  if (!call.dataset.chosen) call.value = e.target.value.trim().split(" ")[0];
};
$("#you-form").elements.call_name.oninput = e => (e.target.dataset.chosen = "yes");

const showProvider = () => document.body.classList.toggle("voice-chosen", $("#voice-form").elements.provider.value === "elevenlabs");

async function saveVoice() {
  const form = $("#voice-form").elements, key = form.key.value.trim();
  form.key.value = ""; // the key never stays on the page
  if (key) await api("/api/secret", { name: "elevenlabs", value: key });
  await api("/api/settings", { voice: { provider: form.provider.value || "off", voice_id: form.voice_id.value.trim(), speak_questions: form.speak.checked } });
  await refresh();
}

$("#voice-form").onchange = showProvider;
$("#voice-form").onsubmit = e => {
  e.preventDefault();
  busy(e.submitter, async () => { await saveVoice(); toast("Voice settings saved."); });
};
$("#test-voice").onclick = e => busy(e.currentTarget, async () => {
  await saveVoice();
  if (!voiceOn()) throw new Error("Add your ElevenLabs key first.");
  const name = state.principal?.callName || state.principal?.principalName;
  await speak(`Hello${name ? `, ${name}` : ""}. This is how I'll read your questions.`, true);
});

// ----- Talk: one conversation -----

const chat = { history: [], facts: [], next: null, open: false, waiting: false };
const chatKey = () => `chat.${state.principal?.principal || "new"}`;
const keepChat = () => store.set(chatKey(), { history: chat.history.slice(-60), facts: chat.facts, next: chat.next });

function bubble(who, text) {
  const b = el("div", { className: `bubble ${who}` }, el("p", { textContent: text }));
  $("#log").append(b);
  b.scrollIntoView({ block: "nearest", behavior: reducedMotion ? "auto" : "smooth" });
  return b;
}

function says(who, text) {
  if (!text) return;
  chat.history.push({ who, text });
  bubble(who, text);
}

function showTopics(list) {
  state.topics = list;
  const group = (about, title) => {
    const items = list.filter(t => t.about === about);
    return items.length ? [el("h4", { textContent: title }), el("ul", {}, ...items.map(t => {
      const b = el("button", { type: "button", textContent: t.title, onclick: () => turn("topic", "", t.key),
        title: { done: "Done. Choose it to add or change something.", later: "Left for later. Choose it to talk about it now.", open: "Talk about this now." }[t.state] });
      b.dataset.state = t.state;
      if (chat.next?.topic === t.key) b.setAttribute("aria-current", "true");
      return el("li", {}, b, t.state === "later" ? el("span", { className: "hint", textContent: "later" }) : "");
    }))] : [];
  };
  $("#topics").replaceChildren(...group("business", "Business"), ...group("personal", "Personal"));
  markDone("talk", list.every(t => t.state !== "open"));
}

function showNotes(problems = []) {
  $("#notes").hidden = !chat.facts.length;
  $(".problems", $("#notes")).hidden = !problems.length;
  $(".problems", $("#notes")).replaceChildren(el("strong", { textContent: "These don't fit yet. Put them another way, or remove them." }),
    el("ul", {}, ...problems.map(p => el("li", { textContent: p }))));
  $(".proposed", $("#notes")).replaceChildren(...chat.facts.map(fact => {
    const card = clone("fact");
    $(".fact-text", card).textContent = fact.text;
    card.classList.toggle("deletes", Boolean(fact.delete?.length));
    $("pre", card).textContent = (fact.delete?.length ? `Deletes: ${fact.delete.join(", ")}` : "") + fact.turtle.trim() + (fact.replaces ? `\n\nReplaces:\n${fact.replaces.trim()}` : "");
    const mark = () => $$(".about [data-about]", card).forEach(b => b.setAttribute("aria-pressed", b.dataset.about === fact.about));
    $$(".about [data-about]", card).forEach(b => (b.onclick = () => { fact.about = b.dataset.about; mark(); keepChat(); }));
    mark();
    $(".drop", card).onclick = () => { chat.facts.splice(chat.facts.indexOf(fact), 1); keepChat(); showNotes(); };
    return card;
  }));
}

function showQuestion() {
  $("#options").replaceChildren(...(chat.next?.options || []).map(text =>
    el("button", { type: "button", className: "chip", textContent: text, onclick: () => turn("say", text) })));
  $("#skip").hidden = !chat.next;
  $("#finish").hidden = !chat.facts.length;
  showTopics(state.topics);
}

// One turn: what they said goes up at once, then the reply, what was noted and the next question.
async function turn(action, text = "", topic = chat.next?.topic) {
  if (chat.waiting) return;
  chat.waiting = true;
  clip?.pause();
  if (action === "say") says("me", text);
  $("#options").replaceChildren();
  $$("#composer button, #skip, #finish, #topics button").forEach(b => (b.disabled = true));
  const typing = el("div", { className: "bubble them typing", ariaLabel: "Thinking" }, el("i"), el("i"), el("i"));
  $("#log").append(typing);
  typing.scrollIntoView({ block: "nearest" });
  try {
    const history = action === "say" ? chat.history.slice(0, -1) : chat.history;
    const reply = await api("/api/converse", { action, text, topic, history, pending: chat.facts, found: foundSummary() });
    typing.remove();
    chat.facts = reply.facts;
    chat.next = reply.next;
    const closing = !reply.next && action !== "finish" ? (reply.facts.length ? "That's everything I wanted to ask. Check the notes, then save them." : "That's everything I wanted to ask. Press Continue when you're ready, or pick any topic to add more.")
      : action === "finish" && !reply.problems.length ? "Saved. Come back to any topic whenever you like." : "";
    const words = [[reply.say, reply.next?.ask].filter(Boolean).join(" "), closing].filter(Boolean).join(" ");
    says("them", words);
    keepChat();
    showTopics(reply.topics);
    showNotes(reply.problems);
    showQuestion();
    if (reply.saved) {
      const where = [reply.saved.business && `business${reply.saved.held ? " (held until you share it)" : ""}`, reply.saved.personal && "personal"].filter(Boolean).join(" and ");
      if (where) toast(`Kept in your ${where} knowledge.${reply.saved.deleted ? ` Deleted ${reply.saved.deleted}.` : ""}`);
      else if (reply.saved.deleted) toast(`Deleted ${reply.saved.deleted} ${reply.saved.deleted === 1 ? "entry" : "entries"}.`);
    }
    if (action !== "topic" || store.get("aloud", true)) speak(words);
  } catch (e) {
    typing.remove();
    toast(e.message, true);
    if (action === "say") { // give them their words back rather than make them say it again
      chat.history.pop();
      $("#log").lastElementChild?.remove();
      $("#composer textarea").value = text;
    }
    showQuestion();
  } finally {
    chat.waiting = false;
    $$("#composer button, #skip, #finish, #topics button").forEach(b => (b.disabled = false));
    if (!$("#talk").hidden) $("#composer textarea").focus({ preventScroll: true });
  }
}

function enterTalk() {
  if (!state.principal) { toast("Tell me who you are first."); return go(0); }
  lookAround();
  if (chat.open) return;
  chat.open = true;
  const kept = store.get(chatKey(), null);
  if (!kept?.history?.length) return turn("open");
  Object.assign(chat, { history: kept.history, facts: kept.facts || [], next: kept.next });
  chat.history.forEach(h => bubble(h.who, h.text)); // carry on where we were: nothing is asked or read out again
  showNotes();
  showQuestion();
}

function send() {
  const box = $("#composer textarea"), text = box.value.trim();
  if (!text || chat.waiting) return box.focus();
  box.value = "";
  turn("say", text);
}

$("#composer").onsubmit = e => { e.preventDefault(); send(); };
$("#composer textarea").onkeydown = e => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); } };
$("#composer .mic").onclick = e => record(e.currentTarget, text => {
  const box = $("#composer textarea");
  box.value = `${box.value} ${text}`.trim();
  if ($("#hands-free").checked) send(); else box.focus();
});
$("#skip").onclick = () => turn("skip");
$("#finish").onclick = () => turn("finish");
$("#hands-free").checked = store.get("handsFree", true);
$("#hands-free").onchange = e => store.set("handsFree", e.target.checked);
$("#aloud").onchange = e => { if (!e.target.checked) clip?.pause(); store.set("aloud", e.target.checked); state.settings.voice.speak_questions = e.target.checked; };

// ----- what is on this machine -----

async function lookAround() {
  if (found) return;
  found = {};
  const chip = (group, label, detail) => {
    const b = el("button", { type: "button", className: "chip", textContent: label, title: detail });
    Object.assign(b.dataset, { group, detail });
    b.setAttribute("aria-pressed", "true");
    b.onclick = () => b.setAttribute("aria-pressed", b.getAttribute("aria-pressed") !== "true");
    return b;
  };
  try {
    const seen = await api("/api/discover");
    const mcp = Array.isArray(seen.mcp) ? seen.mcp.map(name => [name, ""]) : Object.entries(seen.mcp || {});
    const groups = [
      ["Connectors", mcp.map(([name, status]) => chip("Connectors", name, status ? `${name} (${status})` : name))],
      ["Command-line tools", Object.keys(seen.cli || {}).map(name => chip("Command-line tools", name, name))],
      ["Repositories", (seen.repositories || []).map(r => chip("Repositories", r.path.split("/").pop(), `${r.path}${r.remote ? ` (${r.remote})` : ""}`))],
      ["Token names", (seen.tokens || []).map(name => chip("Token names", name, name))],
    ].filter(([, chips]) => chips.length);
    $("#found").replaceChildren(el("p", { className: "hint", textContent: "Switch off anything that isn't for this work." }), ...groups.map(([title, chips]) =>
      el("div", {}, el("h4", { textContent: title }), el("div", { className: "chips" }, ...chips))));
  } catch (e) {
    found = null;
    $("#found").replaceChildren(el("p", { className: "hint", textContent: `I couldn't look around this machine (${e.message}).` }));
  }
}

function foundSummary() {
  const on = {};
  $$("#found .chip[aria-pressed='true']").forEach(c => (on[c.dataset.group] ??= []).push(c.dataset.detail));
  return on;
}

// ----- Personas: a sign-in per environment -----

function renderAccounts() {
  $("#environments").replaceChildren(...state.environments.map(e => el("option", { value: e.name })));
  const cards = state.personas.map(persona => {
    const card = clone("account"), form = $("form", card);
    $("summary", card).textContent = persona.label;
    form.elements.approved.onchange = e => ($(".words", form).hidden = !(form.elements.words.required = e.target.checked));
    form.onsubmit = e => { e.preventDefault(); busy(e.submitter, () => addAccount(persona, form)); };
    return card;
  });
  $("#accounts").replaceChildren(...(cards.length ? cards : [el("p", { className: "hint", textContent: "No kinds of user yet. Tell me about them in the conversation, and they appear here." })]));
}

async function addAccount(persona, form) {
  const v = Object.fromEntries(new FormData(form)), envName = v.environment.trim(), who = state.principal;
  form.elements.password.value = ""; // the password goes to the keychain only
  const env = state.environments.find(e => e.name.toLowerCase() === envName.toLowerCase());
  const envRef = env?.environment || `id:environment-${slug(envName)}`;
  const key = `${slug(envName)}-${slug(persona.label)}`, account = `id:testaccount-${key}`, secretRef = `${slug(envName)}/${slug(persona.label)}`;
  const turtle = [
    `${persona.id} mw:hasAccount ${account} .`,
    `${account} a mw:TestAccount ; rdfs:label ${lit(`${persona.label} on ${envName}`)} ; mw:forEnvironment ${envRef} ;
      mw:username ${lit(v.username.trim())} ; mw:secretRef ${lit(secretRef)} ; mw:approvedForProduction ${Boolean(v.approved)} .`,
    env ? "" : `${envRef} a mw:Environment ; rdfs:label ${lit(envName)} .`,
    v.approved ? `id:approvalpolicy-production-${key} a mw:ApprovalPolicy ; rdfs:label ${lit(`${persona.label} in production`)} ;
      mw:statement ${lit(v.words.trim())} ; mw:appliesTo ${account} ;${who ? ` mw:approvedBy ${who.principal} ;` : ""}
      mw:evidence ${lit(`Approved by ${who?.principalName || "the principal"} during setup on ${new Date().toISOString().slice(0, 10)}`)} .` : "",
  ].join("\n");
  if (v.password) await api("/api/secret", { name: secretRef, value: v.password });
  await api("/api/facts", { facts: [{ turtle }], step: "sign-ins" });
  form.reset();
  $(".words", form).hidden = true;
  toast(`Saved the sign-in.${v.password ? " The password is in the keychain." : ""}`);
  await refresh();
}

// ----- Knowledge: read, change and delete what is recorded -----

let entries = [], scope = "", opened = new Set(), undoable = null;

async function loadEntries() {
  entries = (await api("/api/knowledge")).entries;
  showEntries();
}

function showEntries() {
  const words = $("#entry-search").value.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const text = e => [e.title, e.kind, e.id, ...e.facts.map(f => `${f.label} ${f.shown}`)].join(" ").toLowerCase();
  const shown = entries.filter(e => (!scope || e.scope === scope) && words.every(w => text(e).includes(w)));
  $("#entry-count").textContent = `${shown.length} of ${entries.length} entries`;
  if (undoable) $("#entry-count").append(" · ", el("button", { type: "button", className: "link", textContent: `Put back “${undoable.title}”`, onclick: putBack }));
  const kinds = Map.groupBy ? Map.groupBy(shown, e => e.kind || "Other") : shown.reduce((m, e) => m.set(e.kind || "Other", [...(m.get(e.kind || "Other") || []), e]), new Map());
  $("#entries").replaceChildren(...(shown.length ? [...kinds].flatMap(([kind, list]) => [el("h3", { textContent: kind }), ...list.map(entryCard)])
    : [el("p", { className: "hint", textContent: entries.length ? "Nothing matches." : "Nothing is recorded yet." })]));
}

function entryCard(e) {
  const card = el("details", { className: "entry", open: opened.has(e.id) });
  card.ontoggle = () => (card.open ? opened.add(e.id) : opened.delete(e.id));
  card.append(el("summary", {}, el("span", { className: "entry-title", textContent: e.statement || e.title }), el("span", { className: `tag ${e.scope}`, textContent: e.scope })));
  const rows = el("dl", {});
  e.facts.forEach(f => {
    const value = el("dd", {}, el("span", { textContent: f.shown }));
    if (f.text && e.canEdit) value.append(el("button", { type: "button", className: "link", textContent: "Change", ariaLabel: `Change ${f.label}`, onclick: () => editValue(value, e, f) }));
    rows.append(el("dt", { textContent: f.label }), value);
  });
  const foot = el("div", { className: "entry-foot" }, el("code", { textContent: e.id }));
  if (e.canDelete) foot.append(el("button", { type: "button", className: "ghost small", textContent: "Delete", onclick: ev => askDelete(ev.currentTarget, e) }));
  else foot.append(el("span", { className: "hint", textContent: e.canEdit ? "Midway stands on this, so it can't be deleted" : "Your organisation's: read only here" }));
  card.append(rows, foot);
  return card;
}

function editValue(box, e, f) {
  const input = el("textarea", { value: f.value, rows: Math.min(5, Math.ceil(f.value.length / 70)), ariaLabel: f.label });
  const save = el("button", { type: "button", className: "primary small", textContent: "Save" });
  save.onclick = () => busy(save, async () => {
    if (input.value.trim() !== f.value) await api("/api/edit", { id: e.id, property: f.p, from: f.value, to: input.value });
    await loadEntries();
    toast("Saved.");
  });
  box.replaceChildren(input, el("div", { className: "actions" }, save, el("button", { type: "button", className: "ghost small", textContent: "Cancel", onclick: showEntries })));
  input.focus();
}

// Delete asks once, in place, and says what else links to the entry.
function askDelete(button, e) {
  const links = entries.filter(x => x.id !== e.id && x.facts.some(f => f.value === e.id)).map(x => x.title);
  const yes = el("button", { type: "button", className: "danger small", textContent: "Delete it" });
  yes.onclick = () => busy(yes, async () => {
    const { undo } = await api("/api/delete", { id: e.id });
    undoable = { title: e.title, undo };
    await loadEntries();
    toast(`Deleted “${e.title}”.`);
  });
  button.replaceWith(el("span", { className: "confirm" }, el("span", { className: "hint", textContent: links.length ? `Also unlinks ${links.join(", ")}.` : "Sure?" }), yes,
    el("button", { type: "button", className: "ghost small", textContent: "Keep", onclick: showEntries })));
}

async function putBack() {
  try {
    await api("/api/restore", { undo: undoable.undo });
    toast(`Put back “${undoable.title}”.`);
    undoable = null;
    await loadEntries();
  } catch (e) { toast(e.message, true); }
}

$("#entry-search").oninput = showEntries;
$$("#scope button").forEach(b => (b.onclick = () => {
  scope = b.dataset.scope;
  $$("#scope button").forEach(x => x.setAttribute("aria-pressed", x === b));
  showEntries();
}));
$("#add-entry").onclick = () => { // adding is said in your own words: what it notes can be checked before it is kept
  go(sections.indexOf($("#talk")));
  $("#composer textarea").placeholder = "Say what to add, change or delete";
  $("#composer textarea").focus();
};

// ----- Finish -----

const showStats = stats => $("#stats").replaceChildren(...stats.map(s =>
  el("div", { className: "stat" }, el("b", { textContent: Number(s.things).toLocaleString("en-AU") }), el("span", { textContent: className(s.class) }))));

const signInsNeeded = () => state.personas.filter(p => !p.accounts || p.accounts === "0").length;
const titles = list => list.map(t => t.title.toLowerCase()).join(", ");

// One line of the checklist: done, left (worth doing, but nothing stops for it) or later.
function check(mark, text, detail = "", link = null) {
  const item = el("li", { className: mark }, el("div", {}, el("strong", { textContent: text }), detail ? el("span", { textContent: detail }) : ""));
  if (link) item.append(el("button", { type: "button", className: "ghost small", textContent: link[0], onclick: link[1] }));
  return item;
}

function routinesLine(bot) { // the watchdog and the rest: only the desktop app's home session can make them
  const s = state.settings.setup || {}, left = s.routines || [];
  if (!s.desktop) return check("later", "Wake-ups and routines", `With the Claude desktop app, make a session ${bot}'s home: ${bot} creates its check-in watchdog and routines there`);
  if (s.routinesUnchecked) return check("later", "Wake-ups and routines", `Not checked (${s.routinesUnchecked}): ${bot} checks them again when its home session starts`);
  return left.length ? check("left", "Wake-ups and routines", `${bot} creates ${left.length} when you open its home session: ${left.join(", ")}`)
    : check("done", "Wake-ups and routines", "Every routine was found (a desktop task by its folder alone: the app's own list shows those it has)");
}

function showEnd() {
  const p = state.principal, bot = p?.orchestratorName || "Your orchestrator", call = p?.callName || p?.principalName;
  const completed = state.settings.setup?.completed, jobs = state.settings.jobs.run;
  const open = state.topics.filter(t => t.state === "open"), later = state.topics.filter(t => t.state === "later");
  const covered = state.topics.length - open.length - later.length;
  const unsaved = chat.facts.length || (store.get(chatKey(), null)?.facts || []).length, unsent = $("#composer textarea").value.trim();
  const talk = key => () => { go(sections.indexOf($("#talk"))); if (key) turn("topic", "", key); };
  const topicLines = [
    check(covered ? "done" : "left", `${covered} of ${state.topics.length} topics covered`),
    ...(open.length ? [check(completed ? "later" : "left", `${open.length} ${completed ? "optional, whenever you like" : "not answered yet"}`, `${titles(open)}. ${bot} can also learn these as you work.`, ["Answer now", talk(open[0].key)])] : []),
    ...(later.length ? [check("later", `${later.length} left for later`, titles(later))] : []),
  ];
  const signIns = !state.personas.length ? check("later", "Test sign-ins", "None needed until you have users to test as")
    : signInsNeeded() ? check("left", "Test sign-ins", `${signInsNeeded()} kinds of user have none yet`, ["Add", () => go(sections.indexOf($("#personas")))]) : check("done", "Test sign-ins");

  const loose = [
    ...(unsent ? [check("left", "An answer you typed but didn't send", unsent.slice(0, 90), ["Go back to it", talk()])] : []),
    ...(unsaved ? [check("left", `${unsaved} note${unsaved === 1 ? "" : "s"} not saved yet`, `${completed ? "Closing setup" : "Finishing"} saves them`, ["Check them", talk()])] : []),
  ];
  $("#unfinished").hidden = Boolean(completed);
  $(".step-nav", $("#end")).hidden = Boolean(completed); // its own buttons say what is next
  $("#finished").hidden = !completed;
  $("#end-title").textContent = completed ? "Setup is complete" : "Ready to finish?";
  $("#end-lede").textContent = completed ? `${bot} is ready to work for you, ${call}.` : "Here is where setup stands. Nothing below has to be perfect: you can finish now and come back.";
  if (completed) {
    $("#finished-when").textContent = `Finished ${new Date(completed).toLocaleString("en-AU", { dateStyle: "long", timeStyle: "short" })}`;
    $("#finished strong").textContent = loose.length ? "Complete, with something new to save." : "Everything is saved.";
    const failed = (state.settings.setup.jobs || []).filter(j => /: not scheduled[:,]/.test(j)); // not "so not scheduled on this machine as well"
    $("#finished-list").replaceChildren(...loose,
      check("done", "Personal knowledge", `${state.facts.personal} things, on this machine only`),
      check("done", "Business knowledge", `${state.facts.business} things, ${state.org.remote ? `shared at ${state.org.remote}` : "on this machine until you publish it"}`),
      jobs === "off" ? check("later", "Refresh jobs", "Not running yet") : check(failed.length || jobs === "cloud" ? "left" : "done", "Refresh jobs",
        jobs === "cloud" ? `Ask ${bot} to create them` : failed.length ? `${failed.length} could not be scheduled. ${failed[0]}` : "Scheduled on this machine"),
      routinesLine(bot), ...topicLines, signIns);
    $("#next-steps").replaceChildren(...[`Open a new Claude Code session. Sessions already open don't know what you said here.`,
      `Say hello to ${bot} and ask for something, such as "what do you know about ${p?.organisationName || "my work"}?"`,
      "Run midway setup again whenever you want to add or change something. It carries on from here."].map(t => el("li", { textContent: t })));
    return;
  }
  $("#checklist").replaceChildren(
    p ? check("done", `You and ${bot}`) : check("left", "Who you are", "Needed before you can finish", ["Fill in", () => go(0)]),
    done.has("voice") ? check("done", "Voice") : check("left", "Voice", "No key saved: typing works without one", ["Set up", () => go(sections.indexOf($("#voice")))]),
    ...topicLines,
    ...loose, signIns);
  if (!$("[name=jobs]:checked")) { // with nothing to reread yet, running them would only cost
    const something = state.topics.some(t => ["code", "reading", "users"].includes(t.key) && t.state === "done");
    $(`[name=jobs][value=${something ? state.settings.jobs.run : "off"}]`).checked = true;
  }
  $("#finish-setup").disabled = !p;
  $("#finish-hint").textContent = p ? "Checks every fact, saves it and closes setup." : "Tell Midway who you are first.";
}

async function saveNotes() {
  const kept = store.get(chatKey(), null);
  if (!chat.open) chat.facts = kept?.facts || [];
  if (!chat.facts.length) return;
  const reply = await api("/api/converse", { action: "finish", pending: chat.facts });
  chat.facts = reply.facts;
  if (kept) store.set(chatKey(), { ...kept, facts: reply.facts });
  showNotes(reply.problems);
  if (reply.problems.length) throw Object.assign(new Error(`Some notes could not be saved. ${reply.problems.join(" ")}`), { problems: reply.problems });
}

$("#finish-setup").onclick = e => busy(e.currentTarget, async () => {
  const problems = $("#unfinished .problems");
  problems.hidden = true;
  try {
    await saveNotes(); // what was noted last is kept before anything is called complete
    await api("/api/finish", { run: $("[name=jobs]:checked")?.value });
  } catch (err) {
    problems.hidden = false;
    problems.replaceChildren(el("strong", { textContent: "Setup is not complete yet." }), el("ul", {}, ...(err.problems || [err.message]).map(p => el("li", { textContent: p }))));
    return;
  }
  await refresh();
  showEnd();
  scrollTo({ top: 0, behavior: reducedMotion ? "auto" : "smooth" });
  await api("/api/close", {});
  stopped();
  toast("Setup is complete and has closed itself.");
});

// Once finished, setup stops by itself: the page stays to be read, with nothing on it that needs the server.
function stopped() {
  clip?.pause();
  $("#stopped").hidden = false;
  $("#finished .actions").hidden = true;
  $$("#finished-list button").forEach(b => b.remove());
  $$("#steps button").forEach(b => (b.disabled = true));
  removeEventListener("hashchange", fromHash);
}

$("#change").onclick = () => go(sections.indexOf($("#knowledge")));
$("#close-setup").onclick = e => busy(e.currentTarget, async () => {
  await saveNotes();
  await api("/api/close", {});
  clip?.pause();
  document.body.replaceChildren(el("div", { className: "closed" }, el("h1", { textContent: "Setup is closed" }),
    el("p", { className: "lede", textContent: "You can close this tab. Run midway setup to open it again." })));
});
$("#knows").ontoggle = e => { if (e.target.open) drawGraph().catch(err => toast(err.message, true)); };

async function drawGraph() {
  const box = $("#graph");
  network?.destroy();
  network = nodes = null;
  if (!window.vis) return box.replaceChildren(el("p", { className: "empty", textContent: "The graph needs an internet connection to load its drawing library." }));
  const data = await api("/api/graph"), seen = new Set();
  const things = data.nodes.filter(n => !seen.has(n.id) && seen.add(n.id));
  if (!things.length) return box.replaceChildren(el("p", { className: "empty", textContent: "Nothing to draw yet. Confirm some facts first." }));
  const classes = [...new Set(things.map(n => n.class))].sort();
  const colour = cls => PALETTE[classes.indexOf(cls) % PALETTE.length];
  const css = name => getComputedStyle(document.body).getPropertyValue(name).trim();
  nodes = new vis.DataSet(things.map(n => ({ id: n.id, label: n.label, cls: n.class, title: `${className(n.class)}: ${n.label}`, color: colour(n.class) })));
  const edges = new vis.DataSet(data.edges.map((e, i) => ({ id: i, from: e.from, to: e.to, title: e.label })));
  box.replaceChildren();
  network = new vis.Network(box, { nodes, edges }, {
    layout: { improvedLayout: things.length < 150 },
    nodes: { shape: "dot", size: 9, font: { color: css("--ink"), face: "Inter", size: 13, strokeWidth: 3, strokeColor: css("--panel") } },
    edges: { arrows: { to: { enabled: true, scaleFactor: 0.4 } }, color: { color: css("--line"), highlight: css("--accent"), hover: css("--muted") }, smooth: false },
    physics: { solver: "forceAtlas2Based", forceAtlas2Based: { gravitationalConstant: -45, springLength: 90 }, stabilization: { iterations: 300 } },
    interaction: { hover: true, tooltipDelay: 120 },
  });
  network.once("stabilizationIterationsDone", () => network.setOptions({ physics: false })); // then hold still
  $("#class-filter").replaceChildren(el("option", { value: "", textContent: "All classes" }), ...classes.map(c => el("option", { value: c, textContent: className(c) })));
  $("#legend").replaceChildren(...classes.map(c => {
    const pick = () => { $("#class-filter").value = $("#class-filter").value === c ? "" : c; filterGraph(); };
    const b = el("button", { type: "button", onclick: pick }, el("i", { style: `background: ${colour(c)}` }), `${className(c)} ${things.filter(n => n.class === c).length}`);
    b.dataset.cls = c;
    return b;
  }));
}

function filterGraph() {
  if (!nodes) return;
  const cls = $("#class-filter").value, text = $("#graph-search").value.trim().toLowerCase();
  nodes.update(nodes.map(n => ({ id: n.id, hidden: Boolean(cls) && n.cls !== cls })));
  $$("#legend button").forEach(b => b.setAttribute("aria-pressed", b.dataset.cls === cls));
  const hits = text ? nodes.getIds({ filter: n => !n.hidden && n.label.toLowerCase().includes(text) }) : [];
  network.selectNodes(hits);
  network.fit({ ...(hits.length ? { nodes: hits } : {}), animation: !reducedMotion });
}

let searchTimer;
$("#class-filter").onchange = filterGraph;
$("#graph-search").oninput = () => { clearTimeout(searchTimer); searchTimer = setTimeout(filterGraph, 300); };

// ----- start -----

$("#talk").addEventListener("enter", enterTalk);
$("#personas").addEventListener("enter", renderAccounts);
$("#end").addEventListener("enter", () => refresh().then(() => {
  showEnd();
}).catch(e => toast(e.message, true)));
$("#knowledge").addEventListener("enter", () => Promise.all([refresh(), loadEntries()]).then(() => {
  showStats(state.stats);
  $("#places").replaceChildren(el("li", { textContent: `Personal, on this machine only: ${state.org.places.personal}` }),
    el("li", { textContent: `Business${state.org.remote ? `, shared at ${state.org.remote}` : ""}: ${state.org.places.business}` }));
  if ($("#knows").open) drawGraph().catch(e => toast(e.message, true));
}).catch(e => toast(e.message, true)));

const fromHash = () => { // someone already set up goes straight to the conversation
  const named = sections.findIndex(s => `#${s.id}` === location.hash);
  go(named >= 0 ? named : state.settings.setup?.completed ? sections.indexOf($("#end")) : state.principal ? sections.indexOf($("#talk")) : 0);
};
addEventListener("hashchange", fromHash);
api("/api/state").then(s => { state = s; buildSteps(); return refresh(); })
  .then(() => { fillForms(); $("#aloud").checked = state.settings.voice.speak_questions = store.get("aloud", state.settings.voice.speak_questions); fromHash(); }).catch(e => toast(`The setup server isn't answering: ${e.message}`, true));
