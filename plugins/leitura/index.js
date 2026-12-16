// Leitura: a reading mode for dyslexia. Any .md gets a "Reading" button in its header that opens
// a column beside the editor with the document set for reading ease — font, spacing, short
// lines, a glare-free background, a ruler, syllables in colours — and read aloud with the word
// being said highlighted (Reader.js). The preferences are the reader's, for every document.

import { h } from "/dist/fluxaway.js";
import { Reader } from "./Reader.js";
import ptBR from "./locales/pt-BR.js";
import en from "./locales/en.js";

const OPEN_KEY = "ce-leitura-open";
const isMarkdown = (path) => /\.(md|markdown)$/i.test(path ?? "");

export function activate(ctx) {
  ctx.addMessages("pt-BR", ptBR);
  ctx.addMessages("en", en);

  let open = localStorage.getItem(OPEN_KEY) === "1";
  const toggle = () => {
    open = !open;
    try { localStorage.setItem(OPEN_KEY, open ? "1" : "0"); } catch { /* private window */ }
    ctx.refresh();
  };
  const needsDocument = (app) => {
    if (app.activeFile && isMarkdown(app.activeFile.path)) return false;
    app.toast.error(app.t("rd.needsMarkdown"));
    return true;
  };

  ctx.registerHeaderAction({
    id: "leitura",
    label: () => ctx.app.t("rd.action"),
    icon: "universal-access",
    title: () => ctx.app.t("rd.actionTitle"),
    visible: (file) => isMarkdown(file.path),
    active: () => open,
    run: toggle,
  });

  ctx.registerSidePanel({
    id: "leitura",
    width: 640,
    minWidth: 360,
    maxWidth: 1200,
    visible: (app) => open && !!app.activeFile && isMarkdown(app.activeFile.path),
    render: (app) => h(Reader, {
      key: app.activeFile.path,
      path: app.activeFile.path,
      content: app.activeFile.content,
      lang: document.documentElement.lang || "pt-BR",
      onClose: toggle,
      toast: app.toast,
    }),
  });

  ctx.registerCommand({
    id: "toggle",
    label: () => ctx.app.t("rd.command"),
    section: () => ctx.app.t("rd.section"),
    keywords: ["dislexia", "dyslexia", "leitura", "reading", "ler", "voz", "sílabas"],
    run: (app) => { if (!needsDocument(app)) toggle(); },
  });
}
