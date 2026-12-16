// LM Studio: a conversation with the model loaded in LM Studio, as one of the assistants of the
// right-hand column (ChatPanel.js), and its section of Settings (Settings.js). The settings are
// the backend's (settings.py): read once here, and every change goes back through it.

import { h } from "/dist/fluxaway.js";
import { ChatPanel } from "./ChatPanel.js";
import { Settings } from "./Settings.js";
import ptBR from "./locales/pt-BR.js";
import en from "./locales/en.js";

const API = "/api/plugins/lm-studio";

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
    if (!res.ok) throw new Error(data.detail ?? ctx.app.t("lm.saveFailed"));
    settings = data;
    ctx.refresh();
    return data;
  };

  ctx.registerAssistant({
    id: "chat",
    label: "LM Studio",
    render: (app) => h(ChatPanel, {
      model: settings?.model ?? "",
      activeFile: app.activeFile,
      workspaceOpen: !!app.workspaceRoot,
      onFilesChanged: app.refreshTree,
    }),
  });

  ctx.registerSettingsSection({
    id: "settings",
    icon: "cpu",
    label: "LM Studio",
    render: () => h(Settings, { settings, save }),
  });
}
