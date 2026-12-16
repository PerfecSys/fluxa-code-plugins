// The Codex conversation (codex.py: Codex's app-server in the workspace): the events the server
// keeps, folded into what the panel shows — messages, what Codex did (commands, changes to
// files, tools) with their results, the plan, its work plan, and what waits for the user (an
// approval, the plan mode's questions). Also the prompts and skills (/name), the typed history,
// the models the user's Codex offers, and the earlier conversations of the folder (Codex's
// threads): one picked comes back on screen and goes on.

import { useState, useEffect, useRef } from "/dist/fluxaway.js";
import { usePersistedState } from "/components/common/usePersistedState.js";
import { t } from "/i18n.js";

export const API = "/api/plugins/codex";
// labels: message keys, translated where they show
export const MODES = [
  { key: "ask", label: "codex.modeAsk", short: "codex.modeAskShort", icon: "bi-shield-check" },
  { key: "edits", label: "codex.modeEdits", short: "codex.modeEditsShort", icon: "bi-lightning-charge" },
  { key: "plan", label: "codex.modePlan", short: "codex.modePlanShort", icon: "bi-list-check" },
];
export const EFFORTS = [["", "codex.effortDefault", "codex.effort"], ["low", "codex.effortLow", "codex.effortLow"],
  ["medium", "codex.effortMedium", "codex.effortMedium"], ["high", "codex.effortHigh", "codex.effortHigh"],
  ["xhigh", "codex.effortXhigh", "codex.effortXhigh"], ["max", "codex.effortMax", "codex.effortMax"]];

export async function post(url, body) {
  const res = await fetch(url, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body ?? {}),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail ?? `HTTP ${res.status}`);
  return data;
}

// Signing in or out (the panel, the settings): every Codex panel asks again who is signed in.
export const authChanged = () => window.dispatchEvent(new CustomEvent("ce:codex-auth-changed"));

// Installed? Signed in, as whom? GET /available — a 404: the assistants run on the company's
// server, and Codex isn't one of those it has.
export const lookUp = () => fetch(`${API}/available`)
  .then((r) => (r.status === 404 ? { codex: false, hosted: true, notOffered: true } : r.json()))
  .catch(() => ({ codex: false }));

// Sign in with ChatGPT — Codex's own login: its page opens in the browser, and this waits up to
// fifteen minutes for it (how long a one-time code lasts). → the login's state: {done, ok, error}.
// `setWaiting`: {url, code} while it waits — the code the person types on that page, where Codex
// runs on the company's server (codex.py: login) —, then false.
export async function login(setWaiting) {
  const { url, code } = await post(`${API}/login`);
  setWaiting({ url, code });
  await post("/api/config/open-url", { url }).catch(() => window.open(url, "_blank"));
  try {
    for (let i = 0; i < 900; i++) {
      await new Promise((r) => setTimeout(r, 1000));
      const state = await fetch(`${API}/login`).then((r) => r.json());
      if (state.given_up) return { done: false };
      if (state.done) {
        if (state.ok) authChanged();
        return state;
      }
    }
    return { done: false };
  } finally { setWaiting(false); }
}

// Events (as the server sent them) → items on screen.
export function fold(events) {
  const items = [];
  const tools = {}; // what Codex did, by item id
  const questions = {};
  let model = null;
  let busy = false;
  let mode = null;
  let thinking = false;
  let since = null; // when the current turn began (the last message of the user's)
  let todo = null; // this turn's work plan (turn/plan/updated), shown once and updated
  const draft = (id) => items.find((it) => it.type === "assistant" && it.id === id);
  const step = (e) => {
    switch (e.kind) {
      case "user": items.push({ type: "user", text: e.text, file: e.file, images: e.images }); busy = true; since = e.t ?? null; thinking = false; todo = null; break;
      case "session": model = e.model; break;
      case "mode": mode = e.mode; break;
      case "thinking": thinking = true; break;
      case "reasoning": thinking = false; items.push({ type: "reasoning", text: e.text }); break;
      case "delta": {
        thinking = false;
        const open = draft(e.id);
        if (open) open.text += e.text; else items.push({ type: "assistant", id: e.id, text: e.text, draft: true });
        break;
      }
      case "text": {
        thinking = false;
        const open = draft(e.id);
        if (open) { open.text = e.text; open.draft = false; } else items.push({ type: "assistant", id: e.id, text: e.text });
        break;
      }
      case "tool": {
        thinking = false;
        const call = { ...e, type: "tool", kind: e.type, result: null, ask: tools[e.id]?.ask ?? null, started: e.t ?? null };
        if (tools[e.id]) Object.assign(tools[e.id], call); else { tools[e.id] = call; items.push(call); }
        break;
      }
      case "approval": {
        const ask = { ...e, decided: null };
        if (tools[e.id]) {
          tools[e.id].ask = ask;
          if (e.changes) tools[e.id].changes = e.changes; // read again as it is asked
        } else {
          tools[e.id] = { type: "tool", id: e.id, kind: e.type, command: e.command, changes: e.changes, tool: e.tool,
            server: e.server, input: e.input, result: null, ask };
          items.push(tools[e.id]);
        }
        break;
      }
      case "decided": if (tools[e.id]?.ask) tools[e.id].ask.decided = e.allow ? "allowed" : "denied"; break;
      case "auto": if (tools[e.id]) tools[e.id].auto = true; break;
      case "tool_result": if (tools[e.id]) tools[e.id].result = { text: e.text, error: e.error, status: e.status, exit: e.exit }; break;
      case "question": questions[e.id] = { type: "question", id: e.id, questions: e.questions, answered: null }; items.push(questions[e.id]); break;
      case "answered": if (questions[e.id]) questions[e.id].answered = e.answers; break;
      case "todo":
        if (todo) { todo.steps = e.steps; todo.explanation = e.explanation; } else { todo = { type: "todo", steps: e.steps, explanation: e.explanation }; items.push(todo); }
        break;
      case "plan": items.push({ type: "plan", text: e.text }); break;
      case "note": items.push({ type: "note", text: e.text }); break;
      case "log": items.push({ type: "log", text: e.text }); break;
      case "done": busy = false; thinking = false; if (!e.ok && e.text) items.push({ type: "error", text: e.text }); break;
      case "stopped": busy = false; thinking = false; items.push({ type: "note", text: t("codex.stopped") }); break;
      case "exit": busy = false; thinking = false; items.push({ type: "error", text: t("codex.exited", { text: e.text ?? "" }).trim() }); break;
      // an earlier conversation, as Codex keeps it: done, nothing waiting
      case "history": e.events.forEach(step); busy = false; break;
      default: break;
    }
  };
  events.forEach(step);
  const waiting = Object.values(tools).some((it) => it.ask && !it.ask.decided)
    || Object.values(questions).some((q) => !q.answered);
  // what is going on right now, for the line at the bottom: the last call without a result
  let activity = null;
  for (let i = items.length - 1; i >= 0 && !activity; i--) {
    const it = items[i];
    if (it.type === "user") break;
    if (it.type === "tool" && !it.result) activity = it;
  }
  return { items, model, busy, waiting, mode, thinking: busy && thinking, since, activity };
}

export function useCodex({ onFilesChanged, config }) {
  const [available, setAvailable] = useState(null); // null = checking; else {codex, path, version, auth}
  const [models, setModels] = useState([]);
  const [prompts, setPrompts] = useState([]);
  const [id, setId] = useState(null);
  const [events, setEvents] = useState([]);
  const [error, setError] = useState(null);
  const [history, setHistory] = usePersistedState("ce-codex-history", []); // newest first
  const [sessions, setSessions] = useState(null); // earlier conversations, the latest first; null = not read yet
  // What the conversation runs with: the settings' defaults, changed here for this one.
  const defaults = () => ({ mode: config?.codexMode || "ask", model: config?.codexModel || "", effort: config?.codexEffort || "" });
  const [setup, setSetup] = useState(defaults);
  const source = useRef(null);
  const changed = useRef(onFilesChanged);
  changed.current = onFilesChanged;

  const recheck = () => lookUp().then(setAvailable); // again after signing in or out
  useEffect(() => { setAvailable(null); recheck(); }, [config?.codexPath, config?.workspaceRoot]);
  useEffect(() => { // signed in or out elsewhere (Settings → Codex)
    window.addEventListener("ce:codex-auth-changed", recheck);
    return () => window.removeEventListener("ce:codex-auth-changed", recheck);
  }, []);

  const ready = available?.codex && available?.auth?.loggedIn;
  useEffect(() => {
    if (!ready) return;
    fetch(`${API}/models`).then((r) => (r.ok ? r.json() : { models: [] })).then((d) => setModels(d.models ?? []))
      .catch(() => setModels([]));
  }, [ready]);

  function refreshPrompts() {
    fetch(`${API}/prompts`).then((r) => (r.ok ? r.json() : { prompts: [] })).then((d) => setPrompts(d.prompts ?? []))
      .catch(() => setPrompts([]));
  }
  useEffect(() => { if (ready) refreshPrompts(); }, [ready, config?.workspaceRoot, config?.language]); // labels follow the language
  useEffect(() => { // a skill installed (skills.js)
    window.addEventListener("ce:codex-prompts-changed", refreshPrompts);
    return () => window.removeEventListener("ce:codex-prompts-changed", refreshPrompts);
  }, []);

  // New defaults in the settings: the next conversation takes them.
  useEffect(() => { if (!id) setSetup(defaults()); }, [config?.codexMode, config?.codexModel, config?.codexEffort]);

  function refreshSessions() {
    fetch(`${API}/sessions`).then((r) => (r.ok ? r.json() : { sessions: [] }))
      .then((d) => setSessions(d.sessions ?? [])).catch(() => setSessions([]));
  }
  useEffect(() => { if (ready) refreshSessions(); }, [ready, config?.workspaceRoot]);

  // One stream of events per conversation; a file Codex changed reloads in the IDE — after a
  // change or a command, and again when its turn ends (whatever else it used).
  useEffect(() => {
    if (!id) return undefined;
    const es = new EventSource(`${API}/${id}/events`);
    source.current = es;
    const kinds = {}; // item id → what it is: only changes and commands change files
    es.onmessage = (msg) => {
      if (source.current !== es) return; // a conversation already left
      const e = { ...JSON.parse(msg.data), t: Date.now() };
      setEvents((list) => (e.i < list.length ? list : [...list, e]));
      if (e.kind === "tool") kinds[e.id] = e.type;
      if ((e.kind === "tool_result" && !e.error && ["edit", "command"].includes(kinds[e.id])) || e.kind === "done") {
        changed.current?.();
        if (e.kind === "done") refreshPrompts(); // it may have written one
      }
      if (e.kind === "done" && !e.ok) recheck(); // signed out meanwhile (the Codex app, say): the sign-in shows
    };
    return () => {
      es.close();
      if (source.current === es) source.current = null;
    };
  }, [id]);

  async function ensure() {
    if (id) return id;
    const started = await post(`${API}/start`, setup);
    setEvents([]);
    setId(started.id);
    return started.id;
  }

  async function send(message) {
    setError(null);
    setHistory((list) => [message.text, ...list.filter((x) => x !== message.text)].slice(0, 50));
    try {
      const conv = await ensure();
      await post(`${API}/${conv}/send`, message);
    } catch (e) { setError(e.message); }
  }

  async function answer(askId, allow, { session = false, allEdits = false, always = false } = {}) {
    try {
      await post(`${API}/${id}/approve`, { id: askId, allow, session, all_edits: allEdits, always });
    } catch (e) { setError(e.message); }
  }

  async function reply(askId, answers) {
    try { await post(`${API}/${id}/answer`, { id: askId, answers }); } catch (e) { setError(e.message); }
  }

  // Mode, model or effort: for this conversation (Codex takes them at the next message).
  async function change(part) {
    setSetup((s) => ({ ...s, ...part }));
    if (!id) return;
    try { await post(`${API}/${id}/settings`, part); } catch (e) { setError(e.message); }
  }

  async function approvePlan(mode) {
    await change({ mode });
    // shown as the user's message and read by Codex: in the interface's language
    await send({ text: t("codex.planApprovedMessage") });
  }

  async function stop() { if (id) await post(`${API}/${id}/stop`).catch(() => {}); }

  async function reset() {
    await stop();
    setId(null);
    setEvents([]);
    setError(null);
    setSetup((s) => ({ ...s, mode: config?.codexMode || "ask" }));
    refreshSessions(); // the one that ended is one of them now
  }

  // An earlier conversation: back on screen as it was; the next message continues it.
  async function resume(session) {
    await stop();
    setError(null);
    const next = { ...setup, mode: config?.codexMode || "ask" };
    setSetup(next);
    try {
      const started = await post(`${API}/start`, { ...next, resume: session.id });
      source.current?.close(); // the one on screen: nothing more from it
      source.current = null;
      setEvents([]);
      setId(started.id);
    } catch (e) { setError(e.message); }
  }

  const folded = fold(events);
  return {
    available, recheck, models, prompts, refreshPrompts, ...folded, mode: (id && folded.mode) || setup.mode, setup,
    error, setError, history, send, answer, reply, change, approvePlan, stop, reset, sessions, refreshSessions, resume,
  };
}
