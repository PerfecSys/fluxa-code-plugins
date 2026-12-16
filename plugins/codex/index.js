// Codex: the user's own Codex as an assistant of the right-hand column (CodexPanel.js) — with its
// prompts and skills, a .skill installed into them (skills.js) — and its section of Settings
// (Settings.js). The settings are the backend's (settings.py): read once here, and every change
// goes back through it.

import { h } from "/dist/fluxaway.js";
import { CodexPanel } from "./CodexPanel.js";
import { Settings } from "./Settings.js";
import { installSkill } from "./skills.js";
import ptBR from "./locales/pt-BR.js";
import en from "./locales/en.js";

const API = "/api/plugins/codex";

export function activate(ctx) {
  ctx.addMessages("pt-BR", ptBR);
  ctx.addMessages("en", en);

  let settings = null; // GET /settings, once it answers
  fetch(`${API}/settings`)
    .then((res) => (res.ok ? res.json() : null))
    .then((data) => { if (data) { settings = data; ctx.refresh(); } })
    .catch(() => {});
  const save = async (changes) => {
    const res = await fetch(`${API}/settings`, {
      method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(changes),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail ?? ctx.app.t("codex.saveFailed"));
    settings = data;
    ctx.refresh();
    return data;
  };

  ctx.registerAssistant({
    id: "codex",
    label: "Codex",
    render: (app) => h(CodexPanel, {
      // what a conversation starts with, and what the panel follows of the editor's
      config: { ...settings, workspaceRoot: app.workspaceRoot },
      workspaceOpen: !!app.workspaceRoot,
      file: app.activeFile?.path ?? null,
      selection: app.selection,
      files: app.files,
      onFilesChanged: app.reloadFromDisk,
      onOpenFile: app.openFile,
      onInstallSkill: (file) => installSkill({ file }, app),
      activePlugin: app.sidebarPlugin, // its prompts come first
      onSettings: () => app.openSettings(`${ctx.id}:settings`),
    }),
  });

  ctx.registerSettingsSection({
    id: "settings",
    icon: "code-slash",
    label: "Codex",
    render: () => h(Settings, { settings, save }),
  });
}
