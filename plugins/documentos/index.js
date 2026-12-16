// Documentos: Markdown as a page (the visual editor, with spelling and Ctrl+F), and Word
// documents in and out. Any .md switches to "Visual" in its header; a .docx clicked in
// the file tree becomes a new .md beside it (the .docx itself never changes); "Word"
// writes the document back as a .docx beside it.

import { h } from "/dist/fluxaway.js";
import { DocEditor } from "./DocEditor.js";
import { schema, parseMarkdown, serializeMarkdown } from "./format.js";
import { printDocument } from "./printing.js";
import ptBR from "./locales/pt-BR.js";
import en from "./locales/en.js";

const API = "/api/plugins/documentos";
const enc = encodeURIComponent;
const isMarkdown = (path) => /\.(md|markdown)$/i.test(path);
const folderOf = (path) => path.split("/").slice(0, -1).join("/");
const nameOf = (path) => path.split("/").pop();

async function call(app, url, options = {}) {
  const res = await fetch(url, options);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err = new Error(data.detail ?? app.t("doc.failed"));
    err.status = res.status;
    throw err;
  }
  return data;
}

// A .docx → a new .md (beside it, or in `folder`), opened in the visual editor.
// from: { source: workspace path } or { file: a File picked from the computer }.
async function importDocx(app, { source = null, file = null, folder = "" }) {
  const query = source ? `source=${enc(source)}` : `filename=${enc(file.name)}&folder=${enc(folder)}`;
  const result = await call(app, `${API}/import-docx?${query}`, {
    method: "POST",
    headers: { "Content-Type": "application/octet-stream" },
    body: source ? null : file,
  });
  let content;
  try {
    content = serializeMarkdown(schema.nodeFromJSON(result.doc));
  } catch {
    throw new Error(app.t("doc.convertFailed"));
  }
  await call(app, `/api/fs/file?path=${enc(result.path)}`, {
    method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ content }),
  });
  app.setView(result.path, "custom"); // opens as a page, not as Markdown
  await app.refreshTree();
  await app.openFile(result.path);
  app.toast.success(app.t("doc.imported", { name: source ? nameOf(source) : file.name, path: result.path }));
}

function pickDocx(app) {
  const input = document.createElement("input");
  input.type = "file";
  input.accept = ".docx,application/vnd.openxmlformats-officedocument.wordprocessingml.document";
  input.onchange = () => {
    const file = input.files?.[0];
    if (!file) return;
    const folder = app.activeFile ? folderOf(app.activeFile.path) : "";
    importDocx(app, { file, folder }).catch((err) => app.toast.error(err.message));
  };
  input.click();
}

async function exportDocx(file, app) {
  const body = { path: file.path, doc: parseMarkdown(file.content).toJSON() };
  const post = (extra) => call(app, `${API}/export-docx`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ...body, ...extra }),
  });
  let data;
  try {
    data = await post({});
  } catch (err) {
    if (err.status !== 409) throw err;
    if (!await app.confirm(app.t("doc.replaceExisting", { path: err.message }))) return;
    data = await post({ overwrite: true });
  }
  await app.refreshTree();
  const open = await app.choose(app.t("doc.exportReady", { path: data.path }),
    [{ value: true, label: app.t("doc.openInWord") }], app.t("doc.exported"));
  if (open) await app.openExternal(data.path);
}

export function activate(ctx) {
  ctx.addMessages("pt-BR", ptBR);
  ctx.addMessages("en", en);

  ctx.registerEditor({
    id: "documento",
    label: () => ctx.app.t("doc.visual"),
    sourceLabel: "Markdown",
    title: () => ctx.app.t("doc.visualTitle"),
    match: (file) => (isMarkdown(file.path) ? 1 : 0),
    render: (props, app) => h(DocEditor, {
      ...props,
      lang: document.documentElement.lang || "pt-BR", // a plain document is in the interface's language (a book says its own)
      onPrint: () => Promise.resolve().then(() => printDocument(app, props.path)).catch((err) => app.toast.error(err.message)),
    }),
  });

  ctx.registerFileOpener({
    match: (path) => /\.docx$/i.test(path),
    open: async (path, app) => {
      const how = await app.choose(
        app.t("doc.docxQuestion", { name: nameOf(path) }),
        [{ value: "word", label: app.t("doc.openInWord") }, { value: "edit", label: app.t("doc.editHere") }],
        app.t("doc.wordDocument"));
      try {
        if (how === "edit") await importDocx(app, { source: path });
        else if (how === "word") await app.openExternal(path);
      } catch (err) {
        app.toast.error(err.message);
      }
    },
  });

  // File → Print… with the visual editor on screen: the page as it looks.
  ctx.registerPrintable({
    id: "documento",
    label: () => ctx.app.t("doc.printChoice"),
    match: (file, app, view) => view.custom === `${ctx.id}:documento`,
    print: (file, app) => printDocument(app, file.path),
  });

  ctx.registerHeaderAction({
    id: "word",
    label: "Word",
    icon: "file-earmark-word",
    title: () => ctx.app.t("doc.exportTitle"),
    visible: (file) => isMarkdown(file.path) && file.view === "custom",
    run: (file, app) => exportDocx(file, app).catch((err) => app.toast.error(err.message)),
  });

  ctx.registerCommand({
    id: "import-docx",
    label: () => ctx.app.t("doc.importCommand"),
    section: () => ctx.app.t("doc.section"),
    keywords: ["word", "docx", "abrir", "importar"],
    run: (app) => pickDocx(app),
  });

  ctx.registerCommand({
    id: "export-docx",
    label: () => ctx.app.t("doc.exportCommand"),
    section: () => ctx.app.t("doc.section"),
    keywords: ["word", "docx", "exportar", "salvar como"],
    run: (app) => {
      const file = app.activeFile;
      if (!file || !isMarkdown(file.path)) { app.toast.error(app.t("doc.exportNeedsMarkdown")); return; }
      exportDocx(file, app).catch((err) => app.toast.error(err.message));
    },
  });
}
