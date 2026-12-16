// Claude Code: the user's own Claude Code as an assistant of the right-hand column
// (AgentPanel.js), a .skill opened in the tree going into its skills (skills.js), and its
// section of Settings — which sends to the panel, where its settings live. The settings are
// the backend's (settings.py): read once here; the panel saves them and hands them back.

import { h } from "/dist/fluxaway.js";
import { Button } from "/dist/fluxaway-components.js";
import { AgentPanel } from "./AgentPanel.js";
import { installSkill } from "./skills.js";
import ptBR from "./locales/pt-BR.js";
import en from "./locales/en.js";

export function activate(ctx) {
  ctx.addMessages("pt-BR", ptBR);
  ctx.addMessages("en", en);

  let settings = null; // GET /settings, once it answers
  let settingsTick = 0; // bump → the panel shows its settings
  const saved = (data) => { settings = data; ctx.refresh(); };
  fetch("/api/plugins/claude-code/settings")
    .then((res) => (res.ok ? res.json() : null))
    .then((data) => { if (data) saved(data); })
    .catch(() => {});

  ctx.registerAssistant({
    id: "claude",
    label: "Claude Code",
    render: (app) => h(AgentPanel, {
      // what a conversation starts with, and what the panel follows of the editor's
      config: { ...settings, workspaceRoot: app.workspaceRoot, language: document.documentElement.lang },
      onConfig: saved,
      workspaceOpen: !!app.workspaceRoot,
      settingsTick,
      file: app.activeFile?.path ?? null,
      selection: app.selection,
      files: app.files,
      onOpenFile: app.openFile,
      onFilesChanged: app.reloadFromDisk,
      onInstallSkill: (file) => installSkill({ file }, app),
      activePlugin: app.sidebarPlugin, // its prompts come first
    }),
  });

  ctx.registerFileOpener({
    match: (path) => /\.skill$/i.test(path),
    open: (path, app) => installSkill({ path }, app),
  });

  ctx.registerSettingsSection({
    id: "settings",
    icon: "stars",
    label: "Claude Code",
    render: () => {
      const app = ctx.app;
      const open = () => {
        app.closeSettings();
        app.showAssistant(`${ctx.id}:claude`);
        settingsTick += 1;
        ctx.refresh();
      };
      return h("div", { className: "ce-settings-groups" },
        h("section", { className: "ce-settings-group" },
          h("p", { className: "ce-settings-hint" }, app.t("agent.settingsHint")),
          h("div", null, h(Button, { variant: "tonal", onClick: open }, app.t("agent.settingsOpen")))));
    },
  });
}
