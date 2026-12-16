// Claude Code's settings in the IDE: the account (sign out), which program, how a
// conversation starts (model, effort, mode), the send key, extra environment, and the
// commands it runs without asking. Claude Code's own settings (~/.claude, the login) stay Claude Code's; the
// workspace's instructions (CLAUDE.md) and prompts are files, opened in the editor.

import { h, useState, useEffect, useI18n } from "/dist/fluxaway.js";
import { Dialog, TextField, Textarea, Select, Button, IconButton, Alert, Spinner } from "/dist/fluxaway-components.js";
import { MODES, MODELS, EFFORTS } from "./useAgent.js";
import { useConfirm } from "/components/common/dialogs.js";

const SETTINGS = "/api/plugins/claude-code/settings"; // settings.py: the plugin's own
const KEYS = ["claudePath", "claudeModel", "claudeEffort", "claudeMode", "claudeSendKey", "claudeEnv", "claudeAllow"];

function pick(config) {
  const form = Object.fromEntries(KEYS.map((k) => [k, config?.[k] ?? ""]));
  return { ...form, claudeMode: form.claudeMode || "ask", claudeSendKey: form.claudeSendKey || "enter", claudeAllow: config?.claudeAllow ?? [] };
}

const options = (list, t) => list.map(([value, label]) => ({ value, label: t(label) }));

// message keys
const MODE_HELP = { ask: "agent.modeAskHelp", edits: "agent.modeEditsHelp", plan: "agent.modePlanHelp" };

const PLANS = { pro: "Pro", max: "Max", team: "Team", enterprise: "Enterprise" };

export function AgentSettings({ open, onClose, config, onSave, available, hosted, onAccount, onInstructions, onNewPrompt }) {
  const { t } = useI18n();
  const [form, setForm] = useState(() => pick(config));
  const [error, setError] = useState(null);
  const [saving, setSaving] = useState(false);

  // Fresh from the server: "Always allow" in the conversation saves there.
  useEffect(() => {
    if (!open) return;
    setForm(pick(config));
    setError(null);
    fetch(SETTINGS).then((r) => r.json()).then((fresh) => { setForm(pick(fresh)); onSave(fresh); }).catch(() => {});
  }, [open]);

  const set = (key) => (e) => setForm((f) => ({ ...f, [key]: e.target.value }));
  const { confirm, dialog } = useConfirm();
  const auth = available?.auth;
  const signOut = async () => {
    if (!await confirm(t(hosted ? "agent.signOutConfirmHosted" : "agent.signOutConfirm"))) return;
    try { await fetch("/api/plugins/claude-code/logout", { method: "POST" }); } finally { onAccount(); onClose(); }
  };
  const found = available?.claude
    ? available.version
      ? t("agent.foundVersion", { path: available.path, version: available.version })
      : t("agent.found", { path: available.path })
    : t("agent.notFoundHint");
  const models = MODELS.some(([v]) => v === form.claudeModel) ? MODELS : [...MODELS, [form.claudeModel, form.claudeModel, form.claudeModel]];

  const save = async () => {
    setSaving(true);
    setError(null);
    try {
      const res = await fetch(SETTINGS, {
        method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(form),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : t("agent.saveFailed"));
      onSave(data);
      onClose();
    } catch (e) {
      setError(e.message);
    } finally {
      setSaving(false);
    }
  };

  return h(Dialog, { open, onClose, title: t("agent.settingsTitle") },
    h("div", { className: "ce-settings ce-agent-settings" },
      available?.claude
        ? h(Alert, { variant: "success" }, available.wsl
          ? t("agent.readyWsl", { version: available.version || "Claude Code", wsl: available.wsl })
          : t("agent.ready", { version: available.version || "Claude Code" }))
        : h(Alert, { variant: "warning" }, t("agent.notFoundSettings")),
      available?.claude && h("div", { className: "ce-agent-account" },
        h("i", { className: `bi ${auth?.loggedIn ? "bi-person-check" : "bi-person-x"}` }),
        h("span", null, auth?.loggedIn
          ? (auth.email ? t("agent.signedInAs", { email: auth.email }) : t("agent.signedInYourAccount"))
            + (PLANS[auth.plan] ? ` · ${t("agent.claudePlan", { plan: PLANS[auth.plan] })}` : "")
          : t("agent.notSignedIn")),
        auth?.loggedIn && h(Button, { variant: "text", onClick: signOut }, t("agent.signOut"))),

      h("h3", { className: "ce-agent-settings-title" }, t("agent.howItStarts")),
      h("div", { className: "ce-settings-model-row" },
        h(Select, {
          label: t("agent.model"), value: form.claudeModel, options: options(models, t), onChange: set("claudeModel"),
          help: t("agent.modelHelp"),
        }),
        h(Select, {
          label: t("agent.effort"), value: form.claudeEffort, options: options(EFFORTS, t), onChange: set("claudeEffort"),
          help: t("agent.effortHelp"),
        })),
      h(Select, {
        label: t("agent.mode"), value: form.claudeMode, onChange: set("claudeMode"),
        options: MODES.map((m) => ({ value: m.key, label: t(m.label) })),
        help: MODE_HELP[form.claudeMode] && t(MODE_HELP[form.claudeMode]),
      }),
      h(Select, {
        label: t("agent.sendWith"), value: form.claudeSendKey, onChange: set("claudeSendKey"),
        options: [{ value: "enter", label: t("agent.sendWithEnter") }, { value: "ctrl-enter", label: t("agent.sendWithCtrlEnter") }],
      }),

      h("h3", { className: "ce-agent-settings-title" }, t("agent.allowedTitle")),
      form.claudeAllow.length
        ? h("div", { className: "ce-agent-allowed" }, form.claudeAllow.map((prefix) => h("div", { key: prefix, className: "ce-agent-allowed-row" },
          h("code", null, `${prefix} …`),
          h(IconButton, {
            label: t("agent.remove"), variant: "text",
            onClick: () => setForm((f) => ({ ...f, claudeAllow: f.claudeAllow.filter((p) => p !== prefix) })),
          }, h("i", { className: "bi bi-x-lg" })))))
        : h("p", { className: "ce-settings-hint" }, t("agent.allowedNone")),

      h("h3", { className: "ce-agent-settings-title" }, t("agent.thisProject")),
      h("p", { className: "ce-settings-hint" }, t("agent.projectFilesHint")),
      h("div", { className: "ce-agent-settings-files" },
        h(Button, { variant: "outline", icon: h("i", { className: "bi bi-journal-text" }), onClick: () => { onClose(); onInstructions(); } },
          t("agent.instructions")),
        h(Button, { variant: "outline", icon: h("i", { className: "bi bi-plus-lg" }), onClick: () => { onClose(); onNewPrompt(); } },
          t("agent.newPrompt"))),

      h("details", { className: "ce-agent-settings-more" },
        h("summary", null, t("agent.advanced")),
        h("div", { className: "ce-agent-settings-more-body" }, h(TextField, {
          label: t("agent.program"), value: form.claudePath, onInput: set("claudePath"),
          placeholder: t("agent.programPlaceholder"), help: found,
        }),
        h(Textarea, {
          label: t("agent.env"), rows: 2, value: form.claudeEnv, onInput: set("claudeEnv"),
          placeholder: t("agent.envPlaceholder"),
          help: t("agent.envHelp"),
        }),
        !hosted && h("p", { className: "ce-settings-hint" }, t("agent.ownSettingsHint")))),

      error && h(Alert, { variant: "danger" }, error),
      h("div", { className: "ce-settings-actions" },
        h(Button, { variant: "text", onClick: onClose }, t("agent.cancel")),
        h(Button, { variant: "contained", onClick: save, disabled: saving }, saving ? h(Spinner, { size: "sm" }) : t("agent.save"))),
      dialog));
}
