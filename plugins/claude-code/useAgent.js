// The assistant's conversation (Claude Code running in the workspace, see
// agent.py): the events the server keeps, folded into what the panel shows —
// messages, the tools Claude Code used with their results, the plan, and the questions
// waiting for the user (an edit or a command it wants to run). Also the prompts (Claude
// Code's commands), the typed history, and the earlier conversations of the folder
// (Claude Code's transcripts): one picked comes back on screen and goes on (--resume).

import { useState, useEffect, useRef } from "/dist/fluxaway.js";
import { usePersistedState } from "/components/common/usePersistedState.js";
import { t } from "/i18n.js";

export const EDITS = new Set(["Write", "Edit", "MultiEdit", "NotebookEdit"]);
// A command line: Claude Code on Windows has PowerShell beside (or instead of) Bash.
export const SHELLS = new Set(["Bash", "PowerShell"]);
// labels: message keys, translated where they show
export const MODES = [
  { key: "ask", label: "agent.modeAsk", short: "agent.modeAskShort", icon: "bi-shield-check" },
  { key: "edits", label: "agent.modeEdits", short: "agent.modeEditsShort", icon: "bi-lightning-charge" },
  { key: "plan", label: "agent.modePlan", short: "agent.modePlanShort", icon: "bi-list-check" },
];
// [value, label, short label (the prompt box)]; "" = Claude Code's own choice for the user's plan.
// The labels go through t(): message keys, and model names that come back as they are.
export const MODELS = [["", "agent.modelDefault", "agent.model"], ["opus", "Opus", "Opus"], ["sonnet", "Sonnet", "Sonnet"],
  ["haiku", "Haiku", "Haiku"]];
export const EFFORTS = [["", "agent.effortDefault", "agent.effort"], ["low", "agent.effortLow", "agent.effortLowShort"],
  ["medium", "agent.effortMedium", "agent.effortMediumShort"], ["high", "agent.effortHigh", "agent.effortHighShort"],
  ["xhigh", "agent.effortXhigh", "agent.effortXhighShort"], ["max", "agent.effortMax", "agent.effortMaxShort"]];

export async function post(url, body) {
  const res = await fetch(url, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body ?? {}),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail ?? `HTTP ${res.status}`);
  return data;
}

// Events (as the server sent them) → items on screen.
export function fold(events) {
  const items = [];
  const tools = {}; // every tool call by id — a subagent's steps included (they live in their Agent call's `steps`)
  let model = null;
  let busy = false;
  let mode = null;
  let thinking = null; // the tokens Claude Code says it is thinking with, until it says something
  let since = null; // when the current turn began (the last message of the user's)
  // The Agent call a subagent's events belong to — made up front when its task_started comes first.
  const host = (id) => {
    if (!tools[id]) { tools[id] = { type: "tool", id, name: "Agent", input: {}, result: null, ask: null, steps: [] }; items.push(tools[id]); }
    tools[id].steps ??= [];
    return tools[id];
  };
  const open = () => { const last = items[items.length - 1]; return last && last.type === "assistant" && last.draft ? last : null; };
  const step = (e) => {
    switch (e.kind) {
      case "user": items.push({ type: "user", text: e.text, file: e.file, images: e.images }); busy = true; since = e.t ?? null; thinking = null; break;
      case "session": model = e.model; break;
      case "mode": mode = e.mode; break;
      case "thinking": thinking = e.tokens; break;
      case "task": { thinking = null; const h = host(e.id); h.task = { ...(h.task ?? {}), description: e.description, agent: e.agent, background: e.background, started: e.t ?? null }; break; }
      case "task_progress": { thinking = null; const h = host(e.id); h.task = { ...(h.task ?? {}), progress: e.description, last: e.last, tokens: e.tokens, tools: e.tools }; break; }
      case "task_done": { const h = host(e.id); h.task = { ...(h.task ?? {}), status: e.status, summary: e.summary }; break; }
      case "delta": {
        thinking = null;
        const draft = open();
        if (draft) draft.text += e.text; else items.push({ type: "assistant", text: e.text, draft: true });
        break;
      }
      case "text": {
        thinking = null;
        const draft = open();
        if (draft) { draft.text = e.text; draft.draft = false; } else items.push({ type: "assistant", text: e.text });
        break;
      }
      case "tool": {
        thinking = null;
        const draft = open();
        if (draft) draft.draft = false;
        const call = { type: "tool", id: e.id, name: e.name, input: e.input, path: e.path, result: null, ask: null, started: e.t ?? null };
        if (e.parent) { host(e.parent).steps.push(call); tools[e.id] = call; break; } // a subagent's step
        if (tools[e.id]?.steps) { Object.assign(tools[e.id], call, { steps: tools[e.id].steps, task: tools[e.id].task }); break; }
        tools[e.id] = call;
        items.push(call);
        break;
      }
      case "approval": {
        const ask = { id: e.id, name: e.name, input: e.input, path: e.path, before: e.before, prefix: e.prefix, outside: e.outside, decided: null };
        if (tools[e.id]) tools[e.id].ask = ask; else items.push({ type: "tool", id: e.id, name: e.name, input: e.input, path: e.path, result: null, ask });
        break;
      }
      case "decided": if (tools[e.id] && tools[e.id].ask) tools[e.id].ask.decided = e.allow ? "allowed" : "denied"; break;
      case "auto": if (tools[e.id]) tools[e.id].auto = true; break;
      case "tool_result": if (tools[e.id]) tools[e.id].result = { text: e.text, error: e.error }; break;
      case "plan": items.push({ type: "plan", text: e.text, path: e.path }); break;
      case "note": items.push({ type: "note", text: e.text }); break;
      case "done": busy = false; thinking = null; if (!e.ok) items.push({ type: "error", text: e.text }); break;
      case "stopped": busy = false; items.push({ type: "note", text: t("agent.stopped") }); break;
      case "exit": busy = false; break;
      case "log": items.push({ type: "log", text: e.text }); break;
      // an earlier conversation, as its transcript has it: done, nothing waiting
      case "history": e.events.forEach(step); busy = false; break;
      default: break;
    }
  };
  events.forEach(step);
  const waiting = Object.values(tools).some((it) => it.ask && !it.ask.decided);
  // what is going on right now, for the line at the bottom: the last call without a result
  // (a subagent's step counts for its Agent call)
  let activity = null;
  for (let i = items.length - 1; i >= 0 && !activity; i--) {
    const it = items[i];
    if (it.type === "user") break;
    if (it.type === "tool" && !it.result) activity = it;
  }
  return { items, model, busy, waiting, mode, thinking: busy ? thinking : null, since, activity };
}

export function useAgent({ onFilesChanged, config }) {
  const [available, setAvailable] = useState(null); // null = checking; else {claude, path, version}
  // Where Claude Code runs, when it is the company's server: "served" (this page comes from there) or
  // "remote" (the editor is the person's own, on their machine). null: on this computer.
  const [hosted, setHosted] = useState(null);
  const [id, setId] = useState(null);
  const [events, setEvents] = useState([]);
  const [error, setError] = useState(null);
  const [prompts, setPrompts] = useState([]);
  const [history, setHistory] = usePersistedState("ce-agent-history", []); // newest first
  const [sessions, setSessions] = useState(null); // earlier conversations, the latest first; null = not read yet
  // What the conversation runs with: the settings' defaults, changed here for this one.
  const defaults = () => ({
    mode: config?.claudeMode || "ask", model: config?.claudeModel || "", effort: config?.claudeEffort || "",
  });
  const [setup, setSetup] = useState(defaults);
  const source = useRef(null);
  const names = useRef({}); // tool_use id → tool name: only edits and commands change files
  const changed = useRef(onFilesChanged);
  changed.current = onFilesChanged;

  // Installed? Signed in, as whom? (asked again after signing in or out)
  function recheck() {
    return fetch("/api/plugins/claude-code/available").then((r) => r.json()).then(setAvailable)
      .catch(() => setAvailable({ claude: false }));
  }
  useEffect(() => { setAvailable(null); recheck(); }, [config?.claudePath, config?.claudeEnv]);
  useEffect(() => {
    fetch("/api/access").then((r) => r.json())
      .then((access) => setHosted(access.remote ? "remote" : access.served ? "served" : null))
      .catch(() => {}); // an editor that doesn't know of servers: on this computer
  }, []);

  // New defaults in the settings: the next conversation takes them.
  useEffect(() => { if (!id) setSetup(defaults()); }, [config?.claudeMode, config?.claudeModel, config?.claudeEffort]);

  function refreshPrompts() {
    fetch("/api/plugins/claude-code/prompts").then((r) => r.json()).then((d) => setPrompts(d.prompts ?? []))
      .catch(() => setPrompts([]));
  }
  useEffect(refreshPrompts, [config?.workspaceRoot, config?.language]); // the labels follow the language
  useEffect(() => { // a skill installed (skills.js)
    window.addEventListener("ce:prompts-changed", refreshPrompts);
    return () => window.removeEventListener("ce:prompts-changed", refreshPrompts);
  }, []);

  function refreshSessions() {
    fetch("/api/plugins/claude-code/sessions").then((r) => (r.ok ? r.json() : { sessions: [] }))
      .then((d) => setSessions(d.sessions ?? [])).catch(() => setSessions([]));
  }
  useEffect(refreshSessions, [config?.workspaceRoot, config?.claudeEnv]); // CLAUDE_CONFIG_DIR: elsewhere

  // One stream of events per conversation; a file Claude Code edited reloads in the IDE —
  // right after an edit or a command, and again when its turn ends (whatever else it used:
  // a subagent, an MCP tool).
  useEffect(() => {
    if (!id) return undefined;
    const es = new EventSource(`/api/plugins/claude-code/${id}/events`);
    source.current = es;
    es.onmessage = (msg) => {
      if (source.current !== es) return; // a conversation already left
      const e = { ...JSON.parse(msg.data), t: Date.now() };
      setEvents((list) => (e.i < list.length ? list : [...list, e]));
      if (e.kind === "tool") names.current[e.id] = e.name;
      const name = names.current[e.id];
      if ((e.kind === "tool_result" && !e.error && (EDITS.has(name) || SHELLS.has(name))) || e.kind === "done") {
        changed.current?.();
        refreshPrompts(); // it may have written one
      }
    };
    return () => {
      es.close();
      if (source.current === es) source.current = null;
    };
  }, [id]);

  async function ensure() {
    if (id) return id;
    const started = await post("/api/plugins/claude-code/start", setup);
    setEvents([]);
    setId(started.id);
    return started.id;
  }

  async function send(message) {
    setError(null);
    setHistory((list) => [message.text, ...list.filter((t) => t !== message.text)].slice(0, 50));
    try {
      const agentId = await ensure();
      await post(`/api/plugins/claude-code/${agentId}/send`, message);
    } catch (e) { setError(e.message); }
  }

  async function answer(askId, allow, { allEdits = false, always = false } = {}) {
    try {
      await post(`/api/plugins/claude-code/${id}/approve`, { id: askId, allow, all_edits: allEdits, always });
    } catch (e) { setError(e.message); }
  }

  // Mode, model or effort: for this conversation (the running Claude Code is told).
  async function change(part) {
    setSetup((s) => ({ ...s, ...part }));
    if (!id) return;
    try { await post(`/api/plugins/claude-code/${id}/settings`, part); } catch (e) { setError(e.message); }
  }

  async function approvePlan(mode) {
    await change({ mode });
    // shown as the user's message and read by Claude: in the interface's language
    await send({ text: t("agent.planApprovedMessage") });
  }

  async function stop() { if (id) await post(`/api/plugins/claude-code/${id}/stop`).catch(() => {}); }

  async function reset() {
    await stop();
    setId(null);
    setEvents([]);
    setError(null);
    setSetup((s) => ({ ...s, mode: config?.claudeMode || "ask" }));
    refreshSessions(); // the one that ended is one of them now
  }

  // An earlier conversation: back on screen as it was; the next message continues it.
  async function resume(session) {
    await stop();
    setError(null);
    const next = { ...setup, mode: config?.claudeMode || "ask" };
    setSetup(next);
    try {
      const started = await post("/api/plugins/claude-code/start", { ...next, resume: session.id });
      source.current?.close(); // the one on screen: nothing more from it
      source.current = null;
      setEvents([]);
      setId(started.id);
    } catch (e) { setError(e.message); }
  }

  const folded = fold(events);
  return {
    available, hosted, recheck, ...folded, mode: (id && folded.mode) || setup.mode, setup, error, setError,
    prompts, refreshPrompts, history, send, answer, change, approvePlan, stop, reset,
    sessions, refreshSessions, resume,
  };
}
