// Bancos: databases in the editor. The "Bancos" tab holds the connections and their
// structure; a .sql file gets a results panel under its editor, where Ctrl+Enter runs the
// command under the cursor (or the selection) and Ctrl+Shift+Enter the whole file — and,
// in its editor, autocomplete of tables and columns and "Format" by the options in
// Settings → SQL.

import { h } from "/dist/fluxaway.js";
import { BancosPanel } from "./BancosPanel.js";
import { Results } from "./Results.js";
import { bind, state, api, loadConnections, connection, connectionOf, setConnectionOf, endBeforeClosing, run } from "./state.js";
import { openConnectionDialog } from "./Dialogs.js";
import { BancosSettings } from "./Settings.js";
import { attachCompletion } from "./complete.js";
import { formatSql } from "./format.js";
import { options } from "./options.js";
import { printResult } from "./printing.js";
import ptBR from "./locales/pt-BR.js";
import en from "./locales/en.js";

const isSql = (path) => /\.sql$/i.test(path ?? "");
// The dialect a .sql file is written in: its connection's, else the one in Settings.
const dialectOf = (path) => connection(connectionOf(path))?.kind ?? options().format.dialect;

export function activate(ctx) {
  bind(ctx);
  ctx.addMessages("pt-BR", ptBR);
  ctx.addMessages("en", en);
  // The editor connected to the company's vault, or left it (Settings → Vault): the vault's
  // connections come or go.
  window.addEventListener("ce-vault-changed", () => loadConnections());

  // A connection's query file: .fluxa-code/consultas/<name>.sql, made the first time.
  const queryFile = async (ref) => {
    const { path, created } = await api("/query-file", { ref, hint: ctx.app.t("db.hint") });
    if (created) await ctx.app.refreshTree();
    setConnectionOf(path, ref);
    await ctx.app.openFile(path);
    return path;
  };

  // openFile resolves before the editor shows the file: wait a few frames for it.
  const editorOn = async (path) => {
    for (let i = 0; i < 120; i++) {
      const editor = ctx.app.activeFile?.path === path && ctx.app.editorState();
      if (editor) return editor;
      await new Promise((resolve) => requestAnimationFrame(resolve));
    }
    return null;
  };

  // The connection's query file; with sql (a table's SELECT from the tree's menu), that
  // command at the end with the cursor after it, ready for Ctrl+Enter — or, when the file
  // already has it, the cursor on that one.
  const newQuery = async (ref, sql = null) => {
    try {
      const path = await queryFile(ref);
      const editor = sql && await editorOn(path);
      if (!editor) return;
      const { text } = editor;
      const at = text.lastIndexOf(sql);
      if (at >= 0) {
        ctx.app.editorSelect(at + sql.length);
        return;
      }
      ctx.app.editorSelect(text.length);
      ctx.app.editorInsert(`${text === "" || text.endsWith("\n\n") ? "" : text.endsWith("\n") ? "\n" : "\n\n"}${sql}`);
    } catch (err) {
      ctx.app.toast.error(err.message);
    }
  };

  // "See the data": in the open .sql file if it runs on that connection, else in the
  // connection's own query file.
  const seeData = async (ref, sql) => {
    try {
      const active = ctx.app.activeFile;
      const path = active && isSql(active.path) && connectionOf(active.path) === ref ? active.path : await queryFile(ref);
      await run(path, { sql });
    } catch (err) {
      ctx.app.toast.error(err.message);
    }
  };

  ctx.on("workspaceChanged", () => {
    state.results.clear();
    loadConnections();
  });

  ctx.registerSidebarView({
    id: "bancos",
    icon: "database",
    label: () => ctx.app.t("db.tab"),
    title: () => ctx.app.t("db.tabTitle"),
    render: (app) => h(BancosPanel, { app, onNewQuery: newQuery, onSeeData: seeData }),
  });

  // Format: the selection when there is one, else the whole file.
  ctx.registerFormatter({
    id: "sql",
    match: (file) => isSql(file.path),
    selection: true,
    format: async (text, file, app) => {
      const editor = app.editorState();
      const [from, to] = editor?.text === text && editor.selection ? editor.selection : [0, text.length];
      const whole = from === 0 && to === text.length;
      const result = await formatSql(text.slice(from, to), dialectOf(file.path), options().format);
      if (result.kept) app.toast.warning(app.t("db.fmtKept", { count: result.kept }));
      return text.slice(0, from) + (whole ? result.text : result.text.replace(/\n$/, "")) + text.slice(to);
    },
  });

  ctx.registerCodeEditorExtension({
    id: "autocompletar",
    match: (file) => isSql(file.path),
    attach: (cm, file) => attachCompletion(cm, file.path),
  });

  // The right button in a .sql file: run what Ctrl+Enter runs, or the whole file.
  ctx.registerCodeEditorMenu({
    id: "executar",
    match: (file) => isSql(file.path),
    items: (file, app) => [
      { label: app.t(app.editorState()?.selection ? "db.menuRunSelection" : "db.menuRunStatement"), icon: "play-fill",
        hint: "Ctrl+Enter", onClick: () => run(file.path, "statement") },
      { label: app.t("db.menuRunAll"), icon: "fast-forward-fill", hint: "Ctrl+Shift+Enter", onClick: () => run(file.path, "all") },
    ],
  });

  // File → Print… in a .sql with a result: the result, as a report (the code is the
  // editor's own choice beside it).
  const shown = (path) => {
    const current = state.results.get(path);
    const item = current?.items?.[current.active];
    return item?.columns ? { ref: current.ref, item } : null;
  };
  ctx.registerPrintable({
    id: "resultado",
    label: () => ctx.app.t("db.printResultChoice"),
    match: (file, app, view) => isSql(file.path) && !view.custom && !!shown(file.path),
    print: (file, app) => { const { ref, item } = shown(file.path); return printResult(app, file.path, ref, item); },
  });

  // An editor from before close guards: the file closes as it always did.
  ctx.registerCloseGuard?.({
    id: "transacao",
    beforeClose: (files, app) => {
      const closing = files.map((f) => f.path).filter(isSql);
      return endBeforeClosing(closing, app.openFiles.map((f) => f.path).filter((path) => isSql(path) && !closing.includes(path)));
    },
  });

  ctx.registerSettingsSection({
    id: "sql",
    icon: "database",
    label: () => ctx.app.t("db.settingsSection"),
    render: () => h(BancosSettings),
  });

  ctx.registerEditorPanel({
    id: "resultados",
    height: 280,
    minHeight: 120,
    visible: (file) => isSql(file.path),
    render: (file, app) => h(Results, { key: file.path, file, app }),
  });

  // Ctrl+Enter / Ctrl+Shift+Enter in a .sql file's editor (or its results), before
  // CodeMirror sees them.
  window.addEventListener("keydown", (e) => {
    if (e.key !== "Enter" || !(e.ctrlKey || e.metaKey) || e.altKey) return;
    const file = ctx.app?.activeFile;
    if (!file || !isSql(file.path) || !e.target.closest?.(".ce-editor-cm, .bd-results")) return;
    e.preventDefault();
    e.stopPropagation();
    run(file.path, e.shiftKey ? "all" : "statement");
  }, true);

  const section = () => ctx.app.t("db.section");
  ctx.registerCommand({
    id: "nova-conexao", label: () => ctx.app.t("db.newConnection"), section,
    keywords: ["banco", "database", "oracle", "postgres", "mysql", "mariadb", "sql server", "sqlite", "conexão"],
    run: async (app) => {
      if (await openConnectionDialog({ t: app.t, existing: null, hasWorkspace: state.hasWorkspace })) await loadConnections();
    },
  });
  ctx.registerCommand({
    id: "painel", label: () => ctx.app.t("db.showPanel"), section, keywords: ["banco", "database", "sql"],
    run: (app) => app.showSidebar("bancos"),
  });
  ctx.registerCommand({
    id: "executar", label: () => ctx.app.t("db.runCommand"), section, hint: "Ctrl+Enter", keywords: ["sql", "executar", "run"],
    run: (app) => app.activeFile && isSql(app.activeFile.path) && run(app.activeFile.path, "statement"),
  });
  ctx.registerCommand({
    id: "opcoes", label: () => ctx.app.t("db.optionsCommand"), section,
    keywords: ["formatar", "format", "autocompletar", "autocomplete", "sql", "opções"],
    run: (app) => app.openSettings(`${ctx.id}:sql`),
  });
  ctx.registerCommand({
    id: "executar-tudo", label: () => ctx.app.t("db.runAllCommand"), section, hint: "Ctrl+Shift+Enter", keywords: ["sql", "executar", "script"],
    run: (app) => app.activeFile && isSql(app.activeFile.path) && run(app.activeFile.path, "all"),
  });

  loadConnections();
}
