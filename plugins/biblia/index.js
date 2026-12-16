// Bíblia: the Bible in open translations, the Hebrew/Greek interlinear with Strong's, cross
// references and study notes — a sidebar tab to find a place (BiblePanel), a column beside the
// editor to read it (BibleReader), commands to insert a verse and to start a study, and the
// tools and the method Claude Code gets (backend.py agent_tools, claude/).

import { h } from "/dist/fluxaway.js";
import { BiblePanel } from "./BiblePanel.js";
import { BibleReader } from "./BibleReader.js";
import { bible, api, insertVerse, verseMarkdown } from "./state.js";
import ptBR from "./locales/pt-BR.js";
import en from "./locales/en.js";

export function activate(ctx) {
  ctx.addMessages("pt-BR", ptBR);
  ctx.addMessages("en", en);

  const close = () => { bible.set({ open: false }); ctx.refresh(); };
  bible.subscribe(() => ctx.refresh()); // the column opens and closes with the state

  ctx.registerSidebarView({
    id: "biblia",
    icon: "book",
    label: () => ctx.app.t("bib.tab"),
    title: () => ctx.app.t("bib.title"),
    render: (app) => h(BiblePanel, { app }),
  });

  ctx.registerSidePanel({
    id: "biblia",
    width: 620,
    minWidth: 360,
    maxWidth: 1200,
    visible: () => bible.get().open,
    render: (app) => h(BibleReader, { app, onClose: close }),
  });

  const goTo = async (app) => {
    const ref = await app.prompt(app.t("bib.cmdGotoPrompt"));
    if (!ref) return;
    try {
      const passage = await api("/passage", { ref, version: bible.get().version });
      bible.goTo({ book: passage.book, chapter: passage.chapter, verse: passage.verse });
    } catch (err) {
      app.toast.error(err.status === 400 ? app.t("bib.badRef") : err.message);
    }
  };

  ctx.registerCommand({
    id: "open", label: () => ctx.app.t("bib.cmdOpen"), section: () => ctx.app.t("bib.section"),
    keywords: ["bíblia", "bible", "escritura", "scripture"],
    run: (app) => { app.showSidebar("biblia"); bible.set({ open: true }); },
  });
  ctx.registerCommand({
    id: "goto", label: () => ctx.app.t("bib.cmdGoto"), section: () => ctx.app.t("bib.section"),
    keywords: ["bíblia", "bible", "versículo", "verse", "capítulo", "chapter"],
    run: goTo,
  });
  ctx.registerCommand({
    id: "insert", label: () => ctx.app.t("bib.cmdInsert"), section: () => ctx.app.t("bib.section"),
    keywords: ["bíblia", "bible", "versículo", "verse", "citar", "quote"],
    run: async (app) => {
      const ref = await app.prompt(app.t("bib.cmdGotoPrompt"));
      if (!ref) return;
      try {
        const passage = await api("/passage", { ref, version: bible.get().version });
        await insertVerse(app, verseMarkdown(passage.reference, passage.version.toUpperCase(), passage.verses));
      } catch (err) {
        app.toast.error(err.status === 400 ? app.t("bib.badRef") : err.message);
      }
    },
  });
  ctx.registerCommand({
    id: "study", label: () => ctx.app.t("bib.cmdStudy"), section: () => ctx.app.t("bib.section"),
    keywords: ["bíblia", "bible", "estudo", "study", "devocional", "devotional"],
    run: async (app) => {
      if (!app.workspaceRoot) { app.toast.error(app.t("bib.needFolder")); return; }
      const title = await app.prompt(app.t("bib.studyTitlePrompt"));
      if (!title) return;
      const ref = await app.prompt(app.t("bib.studyRefPrompt"));
      try {
        const res = await fetch("/api/plugins/biblia/study", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ title, ref: ref ?? "", lang: document.documentElement.lang || "pt-BR" }),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(data.detail ?? app.t("bib.failed"));
        app.setView(data.path, "custom"); // the visual editor
        await app.refreshTree();
        await app.openFile(data.path);
        app.toast.success(app.t("bib.studyCreated", { path: data.path }));
      } catch (err) {
        app.toast.error(err.message);
      }
    },
  });
}
