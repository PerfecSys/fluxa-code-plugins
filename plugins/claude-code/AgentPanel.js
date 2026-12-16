// The assistant panel: Claude Code in the workspace, as in VS Code. The user writes,
// Claude Code reads, plans, edits files and runs commands — and every edit or
// command waits here for the user's answer, with the diff or the command in front
// (unless the mode or an "always allow" says otherwise). Earlier conversations of the
// folder come back from the clock in the header; the magnifier (Ctrl+F) finds in this one.
// Each message copies; the user's go back to the box.

import { h, useState, useRef, useEffect, useI18n } from "/dist/fluxaway.js";
import { Button, IconButton, Badge, Alert, Spinner, EmptyState } from "/dist/fluxaway-components.js";
import { useAgent, post, EDITS, SHELLS, MODES, MODELS, EFFORTS } from "./useAgent.js";
import { Composer } from "/components/assistant/Composer.js";
import { Prompts, PromptPicker } from "/components/assistant/Prompts.js";
import { AgentSettings } from "./AgentSettings.js";
import { SignIn } from "./SignIn.js";
import { SessionList, RecentSessions } from "/components/assistant/Sessions.js";
import { FindBar } from "/components/assistant/Find.js";
import { CopyButton } from "/components/assistant/copy.js";
import { renderMarkdown } from "/components/assistant/markdown.js";
import { DiffView } from "/components/assistant/DiffView.js";
import { usePrompt } from "/components/common/dialogs.js";

// The plugins' tools come through the editor's MCP server (the core's routers/mcp.py) as
// mcp__editor__<name>; the panel shows them by their own name.
const PLUGIN_TOOL = /^mcp__editor__/;
const toolName = (name) => name.replace(PLUGIN_TOOL, "");
const isAgentCall = (item) => item.name === "Agent" || item.name === "Task";

// A render a second while `active`, for the elapsed times on screen.
function useTick(active) {
  const [, setTick] = useState(0);
  useEffect(() => {
    if (!active) return undefined;
    const id = setInterval(() => setTick((n) => n + 1), 1000);
    return () => clearInterval(id);
  }, [active]);
}

// "12 s", "1 min 05 s", "12 min" — since a timestamp
function elapsed(since) {
  if (!since) return "";
  const total = Math.max(0, Math.round((Date.now() - since) / 1000));
  if (total < 60) return `${total} s`;
  const min = Math.floor(total / 60);
  return min < 10 ? `${min} min ${String(total % 60).padStart(2, "0")} s` : `${min} min`;
}

const tokensLabel = (n) => (n >= 1000 ? `${(n / 1000).toFixed(n < 10000 ? 1 : 0)} mil` : String(n));

function summary(item) {
  const i = item.input || {};
  if (PLUGIN_TOOL.test(item.name)) {
    const sql = (i.sql || "").replace(/\s+/g, " ").trim();
    return [i.conexao, sql.length > 90 ? `${sql.slice(0, 90)}…` : sql, i.tabela].filter(Boolean).join(" — ");
  }
  if (isAgentCall(item)) return item.task?.description || i.description || "";
  switch (item.name) {
    case "Bash": case "PowerShell": return i.description || i.command;
    case "Read": case "Write": case "Edit": case "MultiEdit": return item.path || i.file_path;
    case "Glob": case "Grep": return i.pattern;
    case "WebFetch": return i.url;
    case "WebSearch": return i.query;
    default: return "";
  }
}

function Change({ item }) {
  const i = item.input || {};
  const ask = item.ask;
  switch (item.name) {
    case "Write": return h(DiffView, { oldContent: ask && ask.before ? ask.before : null, newContent: i.content });
    case "Edit": return h(DiffView, { oldContent: i.old_string, newContent: i.new_string });
    case "MultiEdit": return h("div", null, (i.edits || []).map((ed, k) =>
      h(DiffView, { key: k, oldContent: ed.old_string, newContent: ed.new_string })));
    case "Bash": return h("pre", { className: "ce-proposal-content" }, `$ ${i.command}`);
    case "PowerShell": return h("pre", { className: "ce-proposal-content" }, `PS> ${i.command}`);
    default:
      if (PLUGIN_TOOL.test(item.name) && i.sql) {
        return h("pre", { className: "ce-proposal-content" }, `-- ${i.conexao ?? ""}\n${i.sql}`);
      }
      return h("pre", { className: "ce-proposal-content" }, JSON.stringify(i, null, 2));
  }
}

// A tool call — or an Agent call: a subagent, with its steps (the tools it used) inside, a
// line saying what it is doing while it runs, and Claude Code's summary of it when done.
function ToolCard({ item, onAnswer, edits, busy = false }) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const ask = item.ask;
  const waiting = ask && !ask.decided;
  const agentCall = isAgentCall(item);
  const steps = item.steps ?? [];
  const stepWaiting = steps.some((st) => st.ask && !st.ask.decided);
  const running = agentCall && !item.result && busy;
  useTick(running);
  const icon = agentCall ? "bi-people" : SHELLS.has(item.name) ? "bi-terminal" : edits.has(item.name) ? "bi-pencil-square"
    : /^mcp__editor__bancos_/.test(item.name) ? "bi-database" : "bi-search";
  const status = item.result ? (item.result.error ? "danger" : "success") : waiting || stepWaiting ? "warning" : "neutral";
  const current = steps.length ? steps[steps.length - 1] : null;
  const doing = item.task?.progress || (current && !current.result ? `${toolName(current.name)} ${summary(current)}`.trim() : "");
  return h("div", { className: `ce-agent-tool${waiting || stepWaiting ? " is-waiting" : ""}${agentCall ? " is-agent" : ""}` },
    h("button", { type: "button", className: "ce-agent-tool-head", onClick: () => setOpen(!open) },
      h("i", { className: `bi ${icon}` }),
      h("span", { className: "ce-agent-tool-name" }, agentCall ? t("agent.subagent") : toolName(item.name)),
      h("span", { className: "ce-agent-tool-sum" }, summary(item)),
      item.auto && h(Badge, { variant: "info" }, t("agent.auto")),
      agentCall && item.task?.background && h(Badge, { variant: "neutral" }, t("agent.background")),
      agentCall && steps.length > 0 && h("span", { className: "ce-agent-steps-count" }, t("agent.steps", { count: steps.length })),
      running ? h(Spinner, { size: "sm" }) : h("span", { className: `ce-agent-dot is-${status}` })),
    running && h("div", { className: "ce-agent-live" },
      h("span", { className: "ce-agent-live-text" }, doing || t("agent.agentStarting")),
      h("span", { className: "ce-agent-live-time" },
        [item.task?.tokens ? t("agent.tokens", { tokens: tokensLabel(item.task.tokens) }) : "", elapsed(item.task?.started ?? item.started)].filter(Boolean).join(" · "))),
    agentCall && (open || stepWaiting) && steps.length > 0 && h("div", { className: "ce-agent-steps" },
      steps.map((st) => h(ToolCard, { key: st.id, item: st, onAnswer, edits, busy }))),
    agentCall && open && item.task?.summary && h("pre", { className: "ce-agent-result" }, item.task.summary),
    (waiting || open) && ask && h(Change, { item }),
    waiting && ask.outside?.length > 0 && h("div", { className: "ce-agent-outside" },
      h("i", { className: "bi bi-exclamation-triangle" }),
      ` ${t("agent.outsideProject", { paths: ask.outside.join(", ") })}`),
    open && !ask && edits.has(item.name) && h(Change, { item }),
    open && item.result && !(agentCall && item.task?.summary) && h("pre", { className: `ce-agent-result${item.result.error ? " is-error" : ""}` }, item.result.text),
    waiting && h("div", { className: "ce-proposal-actions" },
      ask.prefix && h(Button, {
        variant: "outline", title: t("agent.alwaysAllowTitle", { prefix: ask.prefix }),
        onClick: () => onAnswer(ask.id, true, { always: true }),
      }, `${t("agent.alwaysAllow")} `, h("code", null, ask.prefix.split(" ").map((w) => w.split("/").pop()).join(" "))),
      h(Button, { variant: "text", onClick: () => onAnswer(ask.id, false) }, t("agent.deny")),
      edits.has(item.name) && h(Button, { variant: "outline", onClick: () => onAnswer(ask.id, true, { allEdits: true }) },
        t("agent.allowAndEdit")),
      h(Button, { variant: "contained", onClick: () => onAnswer(ask.id, true) },
        SHELLS.has(item.name) ? t("agent.run") : edits.has(item.name) ? t("agent.allowEdit") : t("agent.allow"))),
    ask && ask.decided && h("div", { className: "ce-proposal-decision" },
      ask.decided === "allowed" ? t("agent.allowed") : t("agent.denied")));
}

// On hover, at a message's top corner: copy it (Claude's: its Markdown) — and a prompt of
// the user's back to the box, to change and send again.
function MessageActions({ text, onReuse }) {
  const { t } = useI18n();
  return h("div", { className: "ce-agent-msg-actions" },
    h(CopyButton, { text }),
    onReuse && h(IconButton, { label: t("agent.reuse"), variant: "text", onClick: () => onReuse(text) },
      h("i", { className: "bi bi-arrow-return-left" })));
}

function UserMessage({ item, onReuse }) {
  return h("div", { className: "ce-agent-user ce-agent-msg" },
    h("div", { className: "ce-agent-user-text" }, item.text),
    (item.file || item.images > 0) && h("div", { className: "ce-agent-user-context" },
      item.file && h("span", null, h("i", { className: "bi bi-eye" }), ` ${item.file}`),
      item.images > 0 && h("span", null, h("i", { className: "bi bi-image" }), ` ${item.images}`)),
    item.text && h(MessageActions, { text: item.text, onReuse }));
}

// The line at the bottom while Claude Code works: what it is doing now (thinking, a tool,
// a subagent) and for how long this turn has been going.
function WorkingLine({ agent }) {
  const { t } = useI18n();
  useTick(true);
  const a = agent.activity;
  let text = t("agent.working");
  if (agent.thinking) text = t("agent.thinking", { tokens: tokensLabel(agent.thinking) });
  else if (a && isAgentCall(a)) text = t("agent.agentRunning", { description: summary(a) || t("agent.subagent") });
  else if (a) text = `${toolName(a.name)} ${summary(a)}`.trim() + "…";
  return h("div", { className: "ce-agent-working" },
    h(Spinner, { size: "sm" }),
    h("span", { className: "ce-agent-working-text" }, ` ${text}`),
    agent.since && h("span", { className: "ce-agent-working-time" }, elapsed(agent.since)));
}

export function AgentPanel({ config, onConfig, workspaceOpen, file, selection, files, onOpenFile, onFilesChanged, onInstallSkill, settingsTick = 0, activePlugin = null }) {
  const { t } = useI18n();
  const agent = useAgent({ onFilesChanged, config });
  const [text, setText] = useState("");
  const [settingsOpen, setSettingsOpen] = useState(false);
  // the editor's Settings → Assistants → "Claude Code settings"
  useEffect(() => { if (settingsTick) setSettingsOpen(true); }, [settingsTick]);
  const [past, setPast] = useState(false); // the earlier conversations, in place of this one
  const [picking, setPicking] = useState(false); // the prompts and skills' window
  const [find, setFind] = useState({ open: false, query: "", mine: false, target: null, focus: 0 });
  const input = useRef(null);
  const list = useRef(null);
  const { prompt, dialog } = usePrompt();

  useEffect(() => {
    const el = list.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [agent.items.length, agent.items[agent.items.length - 1]?.text, agent.waiting, agent.busy, past]);
  useEffect(() => { if (agent.waiting) setPast(false); }, [agent.waiting]); // a question is never hidden

  const fill = (value) => {
    setText(value);
    requestAnimationFrame(() => {
      const ta = input.current;
      if (ta) { ta.focus(); ta.setSelectionRange(value.length, value.length); }
    });
  };
  const run = (action) => async () => {
    try { await action(); } catch (e) { agent.setError(e.message); }
  };
  const newPrompt = run(async () => {
    const name = await prompt(t("agent.newPromptName"));
    if (!name) return;
    const made = await post("/api/plugins/claude-code/prompts", { name });
    agent.refreshPrompts();
    onOpenFile(made.path);
  });
  const starters = run(async () => { await post("/api/plugins/claude-code/prompts/starters"); agent.refreshPrompts(); });
  const instructions = run(async () => onOpenFile((await post("/api/plugins/claude-code/instructions")).path));
  const showPast = () => { agent.refreshSessions(); setPast(true); };
  const openFind = (more = {}) => setFind((f) => ({ ...f, ...more, open: true, focus: f.focus + 1 }));
  // hit: a prompt found in the earlier conversations — the search opens at it
  const resume = (session, hit) => {
    setPast(false);
    agent.resume(session);
    if (hit) openFind({ query: hit.query, mine: true, target: hit.text });
  };
  const onKeyDown = (e) => {
    if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && e.key.toLowerCase() === "f") {
      e.preventDefault(); // not the browser's own find
      e.stopPropagation();
      setPast(false);
      openFind();
    }
  };

  const settings = h(AgentSettings, {
    open: settingsOpen, onClose: () => setSettingsOpen(false), config, onSave: onConfig,
    available: agent.available, hosted: agent.hosted, onAccount: agent.recheck, onInstructions: instructions, onNewPrompt: newPrompt,
  });
  const gear = h(IconButton, { label: t("agent.settingsTitle"), variant: "text", onClick: () => setSettingsOpen(true) },
    h("i", { className: "bi bi-gear" }));

  if (agent.available === null) return h("div", { className: "ce-agent" }, h(Spinner, { label: t("agent.looking") }));
  if (!agent.available.claude) {
    return h("div", { className: "ce-agent" },
      h(EmptyState, {
        title: t("agent.notFound"),
        description: t("agent.notFoundHelp"),
        action: h(Button, { variant: "outline", onClick: () => setSettingsOpen(true) }, t("agent.settings")),
      }),
      settings);
  }

  if (agent.available.auth?.loggedIn === false) {
    return h("div", { className: "ce-agent" }, h(SignIn, { hosted: agent.hosted, onDone: () => agent.recheck(), settingsButton: gear }), settings);
  }

  const last = agent.items[agent.items.length - 1];
  const planReady = agent.mode === "plan" && !agent.busy && last && last.type !== "user";
  return h("div", { className: "ce-agent", onKeyDown },
    h("div", { className: "ce-agent-head" },
      h("i", { className: "bi bi-stars" }),
      h("strong", null, "Claude Code"),
      agent.model && h("span", { className: "ce-agent-model", title: t("agent.modelTitle") }, agent.model),
      h("span", { style: { flex: 1 } }),
      h(IconButton, {
        label: t("agent.find"), variant: "text", className: find.open && !past ? "is-active" : "",
        ariaPressed: find.open && !past ? "true" : "false",
        onClick: () => (find.open && !past ? setFind((f) => ({ ...f, open: false })) : (setPast(false), openFind())),
      }, h("i", { className: "bi bi-search" })),
      h(IconButton, {
        label: t("agent.pastSessions"), variant: "text", className: past ? "is-active" : "", ariaPressed: past ? "true" : "false",
        disabled: agent.waiting, onClick: () => (past ? setPast(false) : showPast()), // a question first
      }, h("i", { className: "bi bi-clock-history" })),
      gear,
      h(IconButton, { label: t("agent.newConversation"), variant: "text", onClick: () => { setPast(false); agent.reset(); } },
        h("i", { className: "bi bi-plus-square" }))),
    find.open && !past && h(FindBar, {
      list, items: agent.items, query: find.query, mine: find.mine, target: find.target, focusTick: find.focus,
      onQuery: (query) => setFind((f) => ({ ...f, query })), onMine: (mine) => setFind((f) => ({ ...f, mine })),
      onTarget: () => setFind((f) => ({ ...f, target: null })), onClose: () => setFind((f) => ({ ...f, open: false })),
    }),
    past && h(SessionList, {
      sessions: agent.sessions, onPick: resume, onClose: () => setPast(false),
      searchUrl: "/api/plugins/claude-code/sessions/search", emptyText: t("agent.noSessions"),
    }),
    !past && h("div", { className: "ce-agent-list", ref: list },
      agent.items.length === 0 && h(Prompts, {
        count: agent.prompts.length, onBrowse: () => setPicking(true),
        intro: agent.sessions?.length ? null : t("agent.intro"), // a first conversation: what it does
        recent: h(RecentSessions, { sessions: agent.sessions, onPick: resume, onAll: showPast }),
      }),
      agent.items.map((it, k) => {
        switch (it.type) {
          case "user": return h(UserMessage, { key: k, item: it, onReuse: fill });
          case "assistant": return h("div", { key: k, className: "ce-agent-msg" },
            h("div", { className: "ce-agent-text" }, renderMarkdown(it.text)),
            h(MessageActions, { text: it.text }));
          case "tool": return h(ToolCard, { key: it.id, item: it, onAnswer: agent.answer, edits: EDITS, busy: agent.busy });
          case "plan": return h("div", { key: k, className: "ce-agent-plan ce-agent-msg" },
            h("div", { className: "ce-agent-plan-head" }, h("i", { className: "bi bi-list-check" }), ` ${t("agent.plan")}`),
            h("div", { className: "ce-agent-text" }, renderMarkdown(it.text)),
            h(MessageActions, { text: it.text }));
          case "error": return h(Alert, { key: k, variant: "danger" }, it.text);
          case "note": return h("div", { key: k, className: "ce-agent-note" }, it.text);
          case "log": return h("pre", { key: k, className: "ce-agent-log" }, it.text);
          default: return null;
        }
      }),
      agent.busy && !agent.waiting && h(WorkingLine, { agent })),
    agent.error && h(Alert, { variant: "danger" }, agent.error),
    planReady && h("div", { className: "ce-agent-planbar" },
      h("span", null, h("i", { className: "bi bi-list-check" }), ` ${t("agent.planBar")}`),
      h("div", { className: "ce-agent-planbar-actions" },
        h(Button, { variant: "text", onClick: () => input.current?.focus(), title: t("agent.keepPlanningTitle") }, t("agent.keepPlanning")),
        h(Button, { variant: "outline", onClick: () => agent.approvePlan("ask"), title: t("agent.approveTitle") }, t("agent.approve")),
        h(Button, { variant: "contained", onClick: () => agent.approvePlan("edits"), title: t("agent.approveEditsTitle") }, t("agent.approveEdits")))),
    h(Composer, {
      value: text, onChange: setText, inputRef: input, disabled: !workspaceOpen, busy: agent.busy,
      file, selection, files, prompts: agent.prompts, assistant: "Claude Code", placeholder: t("agent.composerPlaceholder"),
      modes: MODES, models: MODELS, efforts: EFFORTS,
      mode: agent.mode, onMode: (mode) => agent.change({ mode }),
      model: agent.setup.model, onModel: (model) => agent.change({ model }),
      effort: agent.setup.effort, onEffort: (effort) => agent.change({ effort }),
      sendKey: config?.claudeSendKey || "enter", history: agent.history, canAddWord: true,
      onSend: (message) => { setPast(false); agent.send(message); }, onStop: agent.stop, onClear: agent.reset,
    }),
    h(PromptPicker, {
      open: picking, onClose: () => setPicking(false), prompts: agent.prompts, onUse: (p) => fill(`/${p.name} `),
      onOpen: onOpenFile, onNew: newPrompt, onStarters: starters, onInstallSkill, activePlugin,
      none: t("agent.promptsNone"), tip: t("agent.promptsTip"),
    }),
    settings,
    dialog);
}
