// The reading column: a chapter in the chosen translation (and a parallel one beside it), set
// for reading ease; a verse opens to its original with every word (a word opens Strong's entry),
// its cross references, the study notes and the questions; a verse copies as Markdown or goes
// into the open document.

import { h, useState, useEffect, useRef, useI18n } from "/dist/fluxaway.js";
import { Spinner } from "/dist/fluxaway-components.js";
import { bible, status, api, insertVerse, verseMarkdown } from "./state.js";

function useBible() {
  const [state, setState] = useState(bible.get());
  useEffect(() => bible.subscribe(setState), []);
  return state;
}

// Strong's entry, in a box under the words
function StrongBox({ id, onClose, onOpenRef }) {
  const { t } = useI18n();
  const [entry, setEntry] = useState(null);
  const [error, setError] = useState(null);
  useEffect(() => {
    setEntry(null);
    api("/strongs", { id }).then(setEntry).catch((err) => setError(err.message));
  }, [id]);
  return h("div", { className: "bb-strong" },
    h("div", { className: "bb-strong-head" },
      h("span", null, t("bib.strong"), " · ", id),
      h("button", { type: "button", className: "bb-tool", title: t("bib.closeStrong"), onClick: onClose }, h("i", { className: "bi bi-x-lg" }))),
    error && h("div", { className: "bb-error" }, error),
    !entry && !error && h("div", { className: "bb-muted" }, t("bib.loading")),
    entry && h("div", { className: "bb-strong-body" },
      h("div", { className: "bb-strong-lemma" }, h("span", { className: "bb-orig" }, entry.lemma), " ",
        h("span", { className: "bb-translit" }, entry.translit, entry.pron ? ` · ${entry.pron}` : "")),
      entry.derivation && h("p", null, h("b", null, t("bib.derivation"), ": "), entry.derivation),
      h("p", null, h("b", null, t("bib.definition"), ": "), entry.definition),
      entry.kjv_def && h("p", null, h("b", null, t("bib.kjv"), ": "), entry.kjv_def),
      h("p", { className: "bb-muted" }, t("bib.occurrences", { count: entry.count }),
        entry.glosses?.length ? ` · ${t("bib.glosses")}: ${entry.glosses.join(", ")}` : ""),
      h("div", { className: "bb-occ" }, entry.occurrences.map((o) => h("button", {
        key: `${o.book}${o.chapter}${o.verse}`, type: "button", className: "bb-link", title: t("bib.openRef"),
        onClick: () => onOpenRef(o),
      }, o.reference))),
    ),
  );
}

function Interlinear({ book, chapter, verse, onOpenRef }) {
  const { t } = useI18n();
  const [data, setData] = useState(null);
  const [strong, setStrong] = useState(null);
  useEffect(() => { api("/words", { book, chapter, verse }).then(setData).catch(() => setData({ words: [] })); }, [book, chapter, verse]);
  if (!data) return h("div", { className: "bb-muted" }, t("bib.loading"));
  if (!data.words.length) return h("div", { className: "bb-muted" }, t("bib.noWords"));
  const rtl = data.words[0].lang === "Heb" || data.words[0].lang === "Ara";
  return h("div", null,
    h("div", { className: `bb-words${rtl ? " is-rtl" : ""}`, dir: rtl ? "rtl" : "ltr" },
      data.words.map((w) => h("button", {
        key: w.pos, type: "button", className: `bb-word${strong === w.strong ? " is-active" : ""}`,
        title: `${w.strong} · ${w.parsing_long || w.parsing}${w.definition ? `\n${w.definition}` : ""}`,
        onClick: () => setStrong(w.strong && strong !== w.strong ? w.strong : null),
      },
        h("span", { className: "bb-orig", dir: rtl ? "rtl" : "ltr" }, w.orig),
        h("span", { className: "bb-translit", dir: "ltr" }, w.translit),
        h("span", { className: "bb-gloss", dir: "ltr" }, w.gloss || "–"),
        h("span", { className: "bb-parsing", dir: "ltr" }, w.parsing),
      ))),
    strong && h(StrongBox, { id: strong, onClose: () => setStrong(null), onOpenRef }),
  );
}

function Xrefs({ book, chapter, verse, version, onOpenRef }) {
  const { t } = useI18n();
  const [data, setData] = useState(null);
  useEffect(() => { api("/xrefs", { book, chapter, verse, version }).then(setData).catch(() => setData({ xrefs: [] })); }, [book, chapter, verse, version]);
  if (!data) return h("div", { className: "bb-muted" }, t("bib.loading"));
  if (!data.xrefs.length) return h("div", { className: "bb-muted" }, t("bib.noXrefs"));
  return h("div", { className: "bb-xrefs" }, data.xrefs.map((x) => h("div", { key: x.reference, className: "bb-xref" },
    h("button", { type: "button", className: "bb-link", title: t("bib.openRef"), onClick: () => onOpenRef(x) }, x.reference),
    " ", h("span", null, x.text))));
}

function Notes({ book, chapter, verse, questions }) {
  const { t } = useI18n();
  const [data, setData] = useState(null);
  useEffect(() => { api("/notes", { book, chapter, verse }).then(setData).catch(() => setData({ notes: [], questions: [] })); }, [book, chapter, verse]);
  if (!data) return h("div", { className: "bb-muted" }, t("bib.loading"));
  const items = questions ? data.questions : data.notes.filter((n) => n.verse !== 0);
  if (!items.length) return h("div", { className: "bb-muted" }, t("bib.noNotes"));
  return h("div", { className: "bb-notes" },
    !questions && data.fallback && h("div", { className: "bb-muted" }, t("bib.notesFallback")),
    items.map((n, i) => h("div", { key: i, className: "bb-note" },
      questions
        ? [h("div", { key: "q", className: "bb-note-quote" }, n.question), h("div", { key: "a" }, n.answer)]
        : [n.quote && h("div", { key: "q", className: "bb-note-quote" }, n.quote), h("div", { key: "n", className: "bb-note-text" }, n.note)],
    )),
  );
}

export function BibleReader({ app, onClose }) {
  const { t } = useI18n();
  const state = useBible();
  const [info, setInfo] = useState(null);
  const [data, setData] = useState(null); // GET /chapter
  const [error, setError] = useState(null);
  const [openVerse, setOpenVerse] = useState(null); // the verse whose details show
  const [tab, setTab] = useState("interlinear");
  const bodyRef = useRef(null);
  const lang = document.documentElement.lang || "pt-BR";

  useEffect(() => { status().then(setInfo).catch((err) => setError(err.message)); }, []);
  const versions = info?.versions ?? [];
  const version = state.version || info?.defaultVersion || "";

  useEffect(() => {
    if (!info?.ready) return;
    let cancelled = false;
    setError(null);
    api("/chapter", { book: state.book, chapter: state.chapter, version, parallel: state.parallel })
      .then((d) => { if (!cancelled) { setData(d); setOpenVerse(null); } })
      .catch((err) => { if (!cancelled) setError(err.message); });
    return () => { cancelled = true; };
  }, [info?.ready, state.book, state.chapter, version, state.parallel]);

  // the verse asked for (a search hit, a reference) scrolls into view and opens
  useEffect(() => {
    if (!data || !state.verse) return;
    setOpenVerse(state.verse);
    const id = setTimeout(() => bodyRef.current?.querySelector(`[data-verse="${state.verse}"]`)?.scrollIntoView({ block: "center" }), 80);
    return () => clearTimeout(id);
  }, [data, state.verse]);

  const abbrOf = (id) => versions.find((v) => v.id === id)?.abbr ?? id;
  const move = (delta) => {
    if (!data) return;
    const books = info.books;
    let index = books.findIndex((b) => b.id === state.book);
    let chapter = state.chapter + delta;
    if (chapter < 1) { if (index === 0) return; index -= 1; chapter = books[index].chapters; }
    else if (chapter > data.chapters) { if (index === books.length - 1) return; index += 1; chapter = 1; }
    bible.set({ book: books[index].id, chapter, verse: null });
    bodyRef.current?.scrollTo(0, 0);
  };
  const openRef = (ref) => bible.goTo({ book: ref.book, chapter: ref.chapter, verse: ref.verse });
  const verseText = (n) => data.verses.find((v) => v.verse === n);
  const copy = async (n) => {
    const v = verseText(n);
    if (!v) return;
    const md = verseMarkdown(`${data.name} ${data.chapter}:${n}`, abbrOf(version), [v]);
    try { await navigator.clipboard.writeText(md); app.toast.success(t("bib.copied")); } catch { app.toast.error(t("bib.failed")); }
  };
  const insert = async (n) => {
    const v = verseText(n);
    if (!v) return;
    const md = verseMarkdown(`${data.name} ${data.chapter}:${n}`, abbrOf(version), [v]);
    await insertVerse(app, md);
  };

  const parallelVerses = data?.parallelVerses ? Object.fromEntries(data.parallelVerses.map((v) => [v.verse, v.text])) : null;
  const tabs = [["interlinear", t("bib.interlinear")], ["xrefs", t("bib.xrefs")], ["notes", t("bib.notes")], ["questions", t("bib.questions")]];

  return h("div", { className: "bb-reader", style: { "--bb-size": `${state.size || 18}px` } },
    h("div", { className: "bb-bar" },
      h("button", { type: "button", className: "bb-tool", title: t("bib.prev"), onClick: () => move(-1) }, h("i", { className: "bi bi-chevron-left" })),
      h("span", { className: "bb-bar-title" }, data?.reference ?? "…"),
      h("button", { type: "button", className: "bb-tool", title: t("bib.next"), onClick: () => move(1) }, h("i", { className: "bi bi-chevron-right" })),
      h("div", { className: "bb-bar-tools" },
        h("select", { className: "bb-select", title: t("bib.version"), value: version, onChange: (e) => bible.set({ version: e.target.value }) },
          versions.map((v) => h("option", { key: v.id, value: v.id }, v.abbr))),
        h("select", { className: "bb-select", title: t("bib.parallel"), value: state.parallel || "", onChange: (e) => bible.set({ parallel: e.target.value }) },
          h("option", { value: "" }, t("bib.noParallel")),
          versions.filter((v) => v.id !== version).map((v) => h("option", { key: v.id, value: v.id }, v.abbr))),
        h("button", { type: "button", className: "bb-tool", title: t("bib.smaller"), onClick: () => bible.set({ size: Math.max(13, (state.size || 18) - 1) }) }, h("i", { className: "bi bi-dash-lg" })),
        h("button", { type: "button", className: "bb-tool", title: t("bib.larger"), onClick: () => bible.set({ size: Math.min(32, (state.size || 18) + 1) }) }, h("i", { className: "bi bi-plus-lg" })),
        h("button", { type: "button", className: "bb-tool", title: t("bib.close"), onClick: onClose }, h("i", { className: "bi bi-x-lg" })),
      ),
    ),
    error && h("div", { className: "bb-error" }, error),
    h("div", { ref: bodyRef, className: "bb-text" },
      !data && !error && h("div", { className: "bb-preparing" }, h(Spinner, { size: "sm" }), " ", t("bib.loading")),
      data && h("h2", { className: "bb-chapter-title" }, data.reference),
      data && data.verses.map((v) => h("div", {
        key: v.verse, className: `bb-verse${openVerse === v.verse ? " is-open" : ""}${state.verse === v.verse ? " is-target" : ""}`,
        "data-verse": v.verse,
      },
        h("div", { className: `bb-verse-row${parallelVerses ? " is-parallel" : ""}`, title: t("bib.verseTitle"),
          onClick: () => setOpenVerse(openVerse === v.verse ? null : v.verse) },
          h("span", { className: "bb-num" }, v.verse),
          h("span", { className: "bb-verse-text", lang: versions.find((x) => x.id === version)?.lang }, v.text),
          parallelVerses && h("span", { className: "bb-verse-text bb-parallel", lang: versions.find((x) => x.id === state.parallel)?.lang }, parallelVerses[v.verse] ?? ""),
        ),
        openVerse === v.verse && h("div", { className: "bb-details" },
          h("div", { className: "bb-tabs" },
            tabs.map(([key, label]) => h("button", { key, type: "button", className: `bb-tab${tab === key ? " is-active" : ""}`, onClick: () => setTab(key) }, label)),
            h("span", { className: "bb-tabs-spacer" }),
            h("button", { type: "button", className: "bb-tool", title: t("bib.copy"), onClick: () => copy(v.verse) }, h("i", { className: "bi bi-copy" })),
            h("button", { type: "button", className: "bb-tool", title: t("bib.insert"), onClick: () => insert(v.verse) }, h("i", { className: "bi bi-box-arrow-in-left" })),
          ),
          tab === "interlinear" && h(Interlinear, { key: "i", book: state.book, chapter: state.chapter, verse: v.verse, onOpenRef: openRef }),
          tab === "xrefs" && h(Xrefs, { key: "x", book: state.book, chapter: state.chapter, verse: v.verse, version, onOpenRef: openRef }),
          tab === "notes" && h(Notes, { key: "n", book: state.book, chapter: state.chapter, verse: v.verse, questions: false }),
          tab === "questions" && h(Notes, { key: "q", book: state.book, chapter: state.chapter, verse: v.verse, questions: true }),
        ),
      )),
      data && h("div", { className: "bb-attribution" },
        versions.filter((v) => v.id === version || v.id === state.parallel).map((v) => h("div", { key: v.id }, v.attribution))),
    ),
  );
}
