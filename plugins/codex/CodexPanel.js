// The Codex panel: the user's own Codex in the workspace, as in VS Code. The user writes; Codex
// reads, plans, changes files and runs commands — and whatever its sandbox doesn't allow by
// itself waits here for the user's answer, with the diff or the command in front. The plan
// mode's questions are answered here too, and its plan comes with the buttons to approve it.
// An empty conversation lists the prompts and skills (/name). Earlier conversations of the folder
// come back from the clock in the header; the magnifier (Ctrl+F) finds in this one. The look is
// every assistant's (components/assistant/panel.css).

import { h, useState, useRef, useEffect, useI18n } from "/dist/fluxaway.js";
import { Button, IconButton, Badge, Alert, Spinner, EmptyState } from "/dist/fluxaway-components.js";
import { useCodex, post, login, API, MODES, EFFORTS } from "./useCodex.js";
import { Composer } from "/components/assistant/Composer.js";
import { SessionList, RecentSessions } from "/components/assistant/Sessions.js";
import { Prompts, PromptPicker } from "/components/assistant/Prompts.js";
import { FindBar } from "/components/assistant/Find.js";
import { CopyButton } from "/components/assistant/copy.js";
import { renderMarkdown } from "/components/assistant/markdown.js";
import { DiffView } from "/components/assistant/DiffView.js";
import { usePrompt } from "/components/common/dialogs.js";

// A render a second while `active`, for the elapsed time on screen.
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

const ICONS = { command: "bi-terminal", edit: "bi-pencil-square", mcp: "bi-plug", search: "bi-globe", permissions: "bi-key" };

function summary(item, t) {
  switch (item.kind) {
    case "command": return item.command;
    case "edit": return (item.changes ?? []).length === 1 ? item.changes[0].path : t("codex.editFiles", { count: (item.changes ?? []).length });
    case "mcp": {
      const sql = (item.input?.sql || "").replace(/\s+/g, " ").trim();
      if (item.via) return item.input?.file_path ?? item.input?.pattern ?? ""; // a file read, a search: on the person's machine
      return [item.input?.conexao, sql.length > 90 ? `${sql.slice(0, 90)}…` : sql].filter(Boolean).join(" — ");
    }
    case "search": return item.query;
    case "permissions": return item.ask?.reason ?? "";
    default: return "";
  }
}

// A unified diff as Codex gives it, when the text before isn't at hand (an earlier conversation).
function PatchView({ diff }) {
  return h("div", { className: "ce-diff" }, diff.replace(/\n$/, "").split("\n").map((line, i) => {
    const kind = line.startsWith("@@") ? "skip" : line[0] === "+" ? "add" : line[0] === "-" ? "del" : "ctx";
    if (kind === "skip") return h("div", { key: i, className: "ce-diff-skip" }, line);
    return h("div", { key: i, className: `ce-diff-line ce-diff-${kind}` },
      h("span", { className: "ce-diff-sign" }, kind === "add" ? "+" : kind === "del" ? "−" : " "),
      h("span", { className: "ce-diff-text" }, line.slice(1)));
  }));
}

function Changes({ changes }) {
  const { t } = useI18n();
  return h("div", null, (changes ?? []).map((c, k) => h("div", { key: k },
    (changes.length > 1 || c.kind !== "update") && h("div", { className: "ce-agent-note" },
      h("code", null, c.path), c.kind === "add" ? ` — ${t("codex.newFile")}` : c.kind === "delete" ? ` — ${t("codex.deletedFile")}` : ""),
    c.after !== undefined
      ? h(DiffView, { oldContent: c.kind === "add" ? null : c.before, newContent: c.after })
      : h(PatchView, { diff: c.diff }))));
}

function Detail({ item }) {
  switch (item.kind) {
    case "command": return h("pre", { className: "ce-proposal-content" }, `$ ${item.command}`);
    case "edit": return h(Changes, { changes: item.changes });
    case "mcp":
      if (item.input?.sql) return h("pre", { className: "ce-proposal-content" }, `-- ${item.input.conexao ?? ""}\n${item.input.sql}`);
      return h("pre", { className: "ce-proposal-content" }, JSON.stringify(item.input ?? {}, null, 2));
    case "permissions": return h("pre", { className: "ce-proposal-content" }, JSON.stringify(item.ask?.permissions ?? {}, null, 2));
    default: return null;
  }
}

// What Codex did, or wants to do: a command, a change to files, a tool, a search — and, when it
// waits for the user, the buttons.
function ToolCard({ item, onAnswer }) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const ask = item.ask;
  const waiting = ask && !ask.decided;
  const result = item.result;
  const declined = result?.status === "declined";
  const status = result ? (result.error ? "danger" : "success") : waiting ? "warning" : "neutral";
  const name = item.kind === "mcp" ? item.tool : t(`codex.${item.kind}`);
  return h("div", { className: `ce-agent-tool${waiting ? " is-waiting" : ""}` },
    h("button", { type: "button", className: "ce-agent-tool-head", onClick: () => setOpen(!open) },
      h("i", { className: `bi ${ICONS[item.kind] ?? "bi-gear"}` }),
      h("span", { className: "ce-agent-tool-name" }, name),
      h("span", { className: "ce-agent-tool-sum" }, summary(item, t)),
      item.auto && h(Badge, { variant: "info" }, t("codex.auto")),
      declined && h(Badge, { variant: "neutral" }, t("codex.declined")),
      result?.exit != null && result.exit !== 0 && h(Badge, { variant: "danger" }, t("codex.exitCode", { code: result.exit })),
      h("span", { className: `ce-agent-dot is-${status}` })),
    waiting && ask.reason && item.kind !== "permissions" && h("div", { className: "ce-agent-note" }, ask.reason),
    waiting && ask.outside?.length > 0 && h(Alert, { variant: "warning" }, t("codex.outside", { paths: ask.outside.join(", ") })),
    (waiting || open) && h(Detail, { item }),
    open && result?.text && h("pre", { className: `ce-agent-result${result.error ? " is-error" : ""}` }, result.text),
    waiting && h("div", { className: "ce-proposal-actions" },
      // on the person's machine, with Codex on the company's server: that machine keeps the list
      ask.prefix && h(Button, {
        variant: "outline", title: t("codex.alwaysAllowTitle", { prefix: ask.prefix }),
        onClick: () => onAnswer(ask.id, true, { always: true }),
      }, `${t("codex.alwaysAllow")} `, h("code", null, ask.prefix.split(" ").map((w) => w.split("/").pop()).join(" "))),
      h(Button, { variant: "text", onClick: () => onAnswer(ask.id, false) }, t("codex.deny")),
      item.kind === "edit" && h(Button, {
        variant: "outline", title: t("codex.allowAndEditTitle"), onClick: () => onAnswer(ask.id, true, { allEdits: true }),
      }, t("codex.allowAndEdit")),
      item.kind === "command" && !ask.via && h(Button, {
        variant: "outline", title: t("codex.allowSessionTitle"), onClick: () => onAnswer(ask.id, true, { session: true }),
      }, t("codex.allowSession")),
      h(Button, { variant: "contained", onClick: () => onAnswer(ask.id, true) },
        item.kind === "command" ? t("codex.run") : item.kind === "edit" ? t("codex.allowEdit") : t("codex.allow"))),
    ask && ask.decided && h("div", { className: "ce-proposal-decision" },
      ask.decided === "allowed" ? t("codex.allowed") : t("codex.denied")));
}

// The plan mode's questions: an option for each (or the user's own words), then the answer.
function QuestionCard({ item, onReply }) {
  const { t } = useI18n();
  const [picked, setPicked] = useState({}); // question id → the label picked
  const [other, setOther] = useState({}); // question id → what the user wrote
  const done = item.answered !== null;
  const answer = (q) => (other[q.id]?.trim() ? other[q.id].trim() : picked[q.id]);
  const ready = item.questions.every((q) => answer(q));
  return h("div", { className: `ce-agent-tool${done ? "" : " is-waiting"}` },
    h("div", { className: "ce-agent-plan-head" }, h("i", { className: "bi bi-question-circle" }), ` ${t("codex.questionTitle")}`),
    item.questions.map((q) => h("div", { key: q.id, className: "ce-codex-question" },
      h("strong", null, q.header), h("p", null, q.question),
      done
        ? h("p", { className: "ce-agent-note" }, (item.answered[q.id] ?? []).join(", "))
        : h("div", { className: "ce-codex-options" },
          (q.options ?? []).map((o) => h("button", {
            key: o.label, type: "button", title: o.description,
            className: `ce-codex-option${picked[q.id] === o.label && !other[q.id]?.trim() ? " is-active" : ""}`,
            onClick: () => setPicked({ ...picked, [q.id]: o.label }),
          }, h("span", null, o.label), o.description && h("small", null, o.description))),
          h("input", {
            className: "ce-search-input", type: q.isSecret ? "password" : "text", placeholder: t("codex.questionOther"),
            value: other[q.id] ?? "", onInput: (e) => setOther({ ...other, [q.id]: e.target.value }),
          })))),
    !done && h("div", { className: "ce-proposal-actions" },
      h(Button, {
        variant: "contained", disabled: !ready,
        onClick: () => onReply(item.id, Object.fromEntries(item.questions.map((q) => [q.id, [answer(q)]]))),
      }, t("codex.questionSend"))),
    done && h("div", { className: "ce-proposal-decision" }, t("codex.answered")));
}

function TodoCard({ item }) {
  const { t } = useI18n();
  const icon = { completed: "bi-check-circle-fill", inProgress: "bi-arrow-right-circle", pending: "bi-circle" };
  return h("div", { className: "ce-agent-plan ce-codex-todo" },
    h("div", { className: "ce-agent-plan-head" }, h("i", { className: "bi bi-card-checklist" }), ` ${t("codex.todo")}`),
    item.explanation && h("p", { className: "ce-agent-note" }, item.explanation),
    h("ul", null, item.steps.map((s, k) => h("li", { key: k, className: `is-${s.status}` },
      h("i", { className: `bi ${icon[s.status] ?? "bi-circle"}` }), ` ${s.step}`))));
}

// On hover, at a message's top corner: copy it — and a prompt of the user's back to the box.
function MessageActions({ text, onReuse }) {
  const { t } = useI18n();
  return h("div", { className: "ce-agent-msg-actions" },
    h(CopyButton, { text }),
    onReuse && h(IconButton, { label: t("codex.reuse"), variant: "text", onClick: () => onReuse(text) },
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

function Reasoning({ text }) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  return h("div", { className: "ce-codex-reasoning" },
    h("button", { type: "button", onClick: () => setOpen(!open) },
      h("i", { className: `bi ${open ? "bi-chevron-down" : "bi-chevron-right"}` }), ` ${t("codex.reasoning")}`),
    open && h("div", { className: "ce-agent-text" }, renderMarkdown(text)));
}

// The line at the bottom while Codex works: what it is doing now, and for how long.
function WorkingLine({ codex }) {
  const { t } = useI18n();
  useTick(true);
  const a = codex.activity;
  const text = codex.thinking ? t("codex.thinking")
    : a ? `${a.kind === "mcp" ? a.tool : t(`codex.${a.kind}`)} ${summary(a, t)}`.trim() + "…" : t("codex.working");
  return h("div", { className: "ce-agent-working" },
    h(Spinner, { size: "sm" }),
    h("span", { className: "ce-agent-working-text" }, ` ${text}`),
    codex.since && h("span", { className: "ce-agent-working-time" }, elapsed(codex.since)));
}

// Codex on the company's server: the person signs in on their own browser, with a one-time code.
export function SignInCode({ waiting }) {
  const { t } = useI18n();
  const [before, after] = t("codex.signInOpened").split("{link}"); // the link goes in the sentence
  const [first, rest] = t("codex.signInNotAllowed").split("{link}");
  const link = (href, text) => h("a", { href, target: "_blank", rel: "noopener noreferrer" }, text);
  return h("div", { className: "ce-codex-signin" },
    h("ol", null,
      h("li", null, before, link(waiting.url, t("codex.signInOpenAgain")), after),
      h("li", null, t("codex.signInTypeCode"),
        h("div", { className: "ce-codex-code" }, h("code", null, waiting.code), h(CopyButton, { text: waiting.code })))),
    h("p", { className: "ce-agent-note" }, t("codex.signInCodeYours")),
    h("p", { className: "ce-agent-note" }, first, link("https://chatgpt.com/settings/security", t("codex.signInSecurity")), rest));
}

function SignIn({ hosted, onDone, settingsButton }) {
  const { t } = useI18n();
  const [waiting, setWaiting] = useState(false);
  const [error, setError] = useState(null);
  const signIn = async () => {
    setError(null);
    try {
      const state = await login(setWaiting);
      if (state.ok) onDone(); else if (state.done) setError(t("codex.signInFailed", { error: state.error ?? "" }));
    } catch (e) { setError(e.message); }
  };
  return h("div", { className: "ce-agent-empty" },
    h(EmptyState, {
      title: t("codex.signInTitle"), description: t(hosted ? "codex.signInHelpHosted" : "codex.signInHelp"),
      action: waiting ? h("div", null, h(Spinner, { label: t("codex.signingIn") }),
        waiting.code && h(Button, { variant: "text", onClick: () => post(`${API}/login/cancel`).catch(() => {}) }, t("codex.signInCancel")))
        : h("div", null, h(Button, { variant: "contained", onClick: signIn }, t("codex.signIn")), settingsButton),
    }),
    waiting?.code && h(SignInCode, { waiting }),
    error && h(Alert, { variant: "danger" }, error));
}

export function CodexPanel({
  config, workspaceOpen, file, selection, files, onFilesChanged, onSettings, onOpenFile, onInstallSkill, activePlugin = null,
}) {
  const { t } = useI18n();
  const codex = useCodex({ onFilesChanged, config });
  const [text, setText] = useState("");
  const [past, setPast] = useState(false); // the earlier conversations, in place of this one
  const [picking, setPicking] = useState(false); // the prompts and skills' window
  const [find, setFind] = useState({ open: false, query: "", mine: false, target: null, focus: 0 });
  const input = useRef(null);
  const list = useRef(null);
  const { prompt, dialog } = usePrompt();

  useEffect(() => {
    const el = list.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [codex.items.length, codex.items[codex.items.length - 1]?.text, codex.waiting, codex.busy, past]);
  useEffect(() => { if (codex.waiting) setPast(false); }, [codex.waiting]); // a question is never hidden

  const fill = (value) => {
    setText(value);
    requestAnimationFrame(() => {
      const ta = input.current;
      if (ta) { ta.focus(); ta.setSelectionRange(value.length, value.length); }
    });
  };
  const run = (action) => async () => {
    try { await action(); } catch (e) { codex.setError(e.message); }
  };
  const newPrompt = run(async () => {
    const name = await prompt(t("codex.newPromptName"));
    if (!name) return;
    const made = await post(`${API}/prompts`, { name });
    codex.refreshPrompts();
    onOpenFile(made.path);
  });
  const starters = run(async () => { await post(`${API}/prompts/starters`); codex.refreshPrompts(); });
  const showPast = () => { codex.refreshSessions(); setPast(true); };
  const openFind = (more = {}) => setFind((f) => ({ ...f, ...more, open: true, focus: f.focus + 1 }));
  const resume = (session, hit) => {
    setPast(false);
    codex.resume(session);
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
  const gear = h(IconButton, { label: t("codex.settingsTitle"), variant: "text", onClick: onSettings }, h("i", { className: "bi bi-gear" }));

  if (codex.available === null) return h("div", { className: "ce-agent" }, h(Spinner, { label: t("codex.looking") }));
  if (codex.available.notOffered) {
    return h("div", { className: "ce-agent" },
      h(EmptyState, { title: t("codex.notOffered"), description: t("codex.notOfferedHelp") }));
  }
  if (!codex.available.codex) {
    return h("div", { className: "ce-agent" },
      h(EmptyState, {
        title: t("codex.notFound"), description: t("codex.notFoundHelp"),
        action: h(Button, { variant: "outline", onClick: onSettings }, t("codex.settings")),
      }));
  }
  if (codex.available.error) return h("div", { className: "ce-agent" }, h(Alert, { variant: "danger" }, codex.available.error));
  if (codex.available.auth?.loggedIn === false) {
    return h("div", { className: "ce-agent" }, h(SignIn, { hosted: codex.available.hosted, onDone: () => codex.recheck(), settingsButton: gear }));
  }

  const models = [["", "codex.modelDefault", "codex.model"], ...codex.models.map((m) => [m.id, m.name, m.name])];
  const last = codex.items[codex.items.length - 1];
  const planReady = codex.mode === "plan" && !codex.busy && last && last.type === "plan";
  return h("div", { className: "ce-agent", onKeyDown },
    h("div", { className: "ce-agent-head" },
      h("i", { className: "bi bi-code-slash" }),
      h("strong", null, "Codex"),
      codex.model && h("span", { className: "ce-agent-model", title: t("codex.modelTitle") }, codex.model),
      h("span", { style: { flex: 1 } }),
      h(IconButton, {
        label: t("codex.find"), variant: "text", className: find.open && !past ? "is-active" : "",
        ariaPressed: find.open && !past ? "true" : "false",
        onClick: () => (find.open && !past ? setFind((f) => ({ ...f, open: false })) : (setPast(false), openFind())),
      }, h("i", { className: "bi bi-search" })),
      h(IconButton, {
        label: t("codex.pastSessions"), variant: "text", className: past ? "is-active" : "", ariaPressed: past ? "true" : "false",
        disabled: codex.waiting, onClick: () => (past ? setPast(false) : showPast()), // a question first
      }, h("i", { className: "bi bi-clock-history" })),
      gear,
      h(IconButton, { label: t("codex.newConversation"), variant: "text", onClick: () => { setPast(false); codex.reset(); } },
        h("i", { className: "bi bi-plus-square" }))),
    find.open && !past && h(FindBar, {
      list, items: codex.items, query: find.query, mine: find.mine, target: find.target, focusTick: find.focus,
      onQuery: (query) => setFind((f) => ({ ...f, query })), onMine: (mine) => setFind((f) => ({ ...f, mine })),
      onTarget: () => setFind((f) => ({ ...f, target: null })), onClose: () => setFind((f) => ({ ...f, open: false })),
    }),
    past && h(SessionList, {
      sessions: codex.sessions, onPick: resume, onClose: () => setPast(false),
      searchUrl: `${API}/sessions/search`, emptyText: t("codex.noSessions"),
    }),
    !past && h("div", { className: "ce-agent-list", ref: list },
      codex.items.length === 0 && h(Prompts, {
        count: codex.prompts.length, onBrowse: () => setPicking(true),
        intro: codex.sessions?.length ? null : t("codex.intro"), // a first conversation: what it does
        recent: h(RecentSessions, { sessions: codex.sessions, onPick: resume, onAll: showPast }),
      }),
      codex.items.map((it, k) => {
        switch (it.type) {
          case "user": return h(UserMessage, { key: k, item: it, onReuse: fill });
          case "assistant": return h("div", { key: k, className: "ce-agent-msg" },
            h("div", { className: "ce-agent-text" }, renderMarkdown(it.text)),
            h(MessageActions, { text: it.text }));
          case "reasoning": return h(Reasoning, { key: k, text: it.text });
          case "tool": return h(ToolCard, { key: it.id, item: it, onAnswer: codex.answer });
          case "question": return h(QuestionCard, { key: it.id, item: it, onReply: codex.reply });
          case "todo": return h(TodoCard, { key: k, item: it });
          case "plan": return h("div", { key: k, className: "ce-agent-plan ce-agent-msg" },
            h("div", { className: "ce-agent-plan-head" }, h("i", { className: "bi bi-list-check" }), ` ${t("codex.plan")}`),
            h("div", { className: "ce-agent-text" }, renderMarkdown(it.text)),
            h(MessageActions, { text: it.text }));
          case "error": return h(Alert, { key: k, variant: "danger" }, it.text);
          case "note": return h("div", { key: k, className: "ce-agent-note" }, it.text);
          case "log": return h("pre", { key: k, className: "ce-agent-log" }, it.text);
          default: return null;
        }
      }),
      codex.busy && !codex.waiting && h(WorkingLine, { codex })),
    codex.error && h(Alert, { variant: "danger" }, codex.error),
    planReady && h("div", { className: "ce-agent-planbar" },
      h("span", null, h("i", { className: "bi bi-list-check" }), ` ${t("codex.planBar")}`),
      h("div", { className: "ce-agent-planbar-actions" },
        h(Button, { variant: "text", onClick: () => input.current?.focus(), title: t("codex.keepPlanningTitle") }, t("codex.keepPlanning")),
        h(Button, { variant: "outline", onClick: () => codex.approvePlan("ask"), title: t("codex.approveTitle") }, t("codex.approve")),
        h(Button, { variant: "contained", onClick: () => codex.approvePlan("edits"), title: t("codex.approveEditsTitle") }, t("codex.approveEdits")))),
    h(Composer, {
      value: text, onChange: setText, inputRef: input, disabled: !workspaceOpen, busy: codex.busy,
      file, selection, files, prompts: codex.prompts, assistant: "Codex", placeholder: t("codex.composerPlaceholder"),
      modes: MODES, models, efforts: EFFORTS,
      mode: codex.mode, onMode: (mode) => codex.change({ mode }),
      model: codex.setup.model, onModel: (model) => codex.change({ model }),
      effort: codex.setup.effort, onEffort: (effort) => codex.change({ effort }),
      sendKey: config?.codexSendKey || "enter", history: codex.history, canAddWord: true,
      onSend: (message) => { setPast(false); codex.send(message); }, onStop: codex.stop, onClear: codex.reset,
    }),
    h(PromptPicker, {
      open: picking, onClose: () => setPicking(false), prompts: codex.prompts, onUse: (p) => fill(`/${p.name} `),
      onOpen: onOpenFile, onNew: newPrompt, onStarters: starters, onInstallSkill, activePlugin,
      none: t("codex.promptsNone"), tip: t("codex.promptsTip"),
    }),
    dialog);
}
