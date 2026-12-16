// The sidebar tab: a box that takes a reference or words to search, the translation, the
// books (Old and New Testament), the chapters of a book, and the search results. Choosing a
// chapter or a result opens the reading column (BibleReader) there.

import { h, useState, useEffect, useRef, useI18n } from "/dist/fluxaway.js";
import { EmptyState, Spinner } from "/dist/fluxaway-components.js";
import { bible, status, api } from "./state.js";

function useBible() {
  const [state, setState] = useState(bible.get());
  useEffect(() => bible.subscribe(setState), []);
  return state;
}

export function BiblePanel({ app }) {
  const { t } = useI18n();
  const state = useBible();
  const [info, setInfo] = useState(null); // GET /status
  const [error, setError] = useState(null);
  const [query, setQuery] = useState("");
  const [book, setBook] = useState(null); // the book whose chapters show
  const [results, setResults] = useState(null); // { version, hits, more, total }
  const [busy, setBusy] = useState(false);
  const [testament, setTestament] = useState({ OT: true, NT: true });
  const timer = useRef(null);
  const lang = document.documentElement.lang || "pt-BR";

  // the database: ready, or being unpacked (ask again until it is)
  useEffect(() => {
    let cancelled = false;
    const ask = async () => {
      try {
        const data = await status(true);
        if (cancelled) return;
        setInfo(data);
        setError(data.error);
        if (data.ready && !state.version) bible.set({ version: data.defaultVersion });
        if (!data.ready && !data.error) timer.current = setTimeout(ask, 1500);
      } catch (err) {
        if (!cancelled) setError(err.message);
      }
    };
    ask();
    return () => { cancelled = true; clearTimeout(timer.current); };
  }, []);

  const versions = info?.versions ?? [];
  const version = state.version || info?.defaultVersion || "";
  const books = info?.books ?? [];

  const go = async () => {
    const text = query.trim();
    if (!text) return;
    setBusy(true);
    setError(null);
    try {
      let passage = null;
      // a reference has a chapter number; words to search usually don't
      if (/^[1-3]?\s*[A-Za-zÀ-ÿ.]+\s+\d/.test(text)) {
        try { passage = await api("/passage", { ref: text, version }); } catch (err) { if (err.status !== 400) throw err; }
      }
      if (passage) {
        setResults(null);
        bible.goTo({ book: passage.book, chapter: passage.chapter, verse: passage.verse });
        return;
      }
      const found = await api("/search", { q: text, version });
      setResults({ ...found, query: text });
      setBook(null);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const abbrOf = (id) => versions.find((v) => v.id === id)?.abbr ?? id;
  const bookName = (b) => (lang.startsWith("pt") ? b.name_pt : b.name_en);

  let body;
  if (error && !info?.ready) {
    body = h(EmptyState, { title: t("bib.title"), description: error });
  } else if (!info?.ready) {
    body = h("div", { className: "bb-preparing" }, h(Spinner, { size: "sm" }), " ", t("bib.preparing"));
  } else if (results) {
    body = h("div", { className: "bb-results" },
      h("div", { className: "bb-group-title" }, t("bib.results", { count: results.total, version: abbrOf(results.version) })),
      results.hits.length === 0 && h("p", { className: "bb-muted" }, t("bib.noHits")),
      results.hits.map((hit) => h("button", {
        key: `${hit.book}-${hit.chapter}-${hit.verse}`, type: "button", className: "bb-hit",
        onClick: () => bible.goTo({ book: hit.book, chapter: hit.chapter, verse: hit.verse }),
      },
        h("span", { className: "bb-hit-ref" }, hit.reference),
        h("span", { className: "bb-hit-text" }, ...hit.snippet.split(/\[\[|\]\]/).map((part, i) => (i % 2 ? h("mark", { key: i }, part) : part))),
      )),
      results.more && h("p", { className: "bb-muted" }, t("bib.more")),
    );
  } else if (book) {
    const info = books.find((b) => b.id === book);
    body = h("div", { className: "bb-chapters" },
      h("button", { type: "button", className: "bb-back", onClick: () => setBook(null) },
        h("i", { className: "bi bi-arrow-left" }), " ", t("bib.back")),
      h("div", { className: "bb-group-title" }, t("bib.chapters", { book: bookName(info) })),
      h("div", { className: "bb-grid" },
        Array.from({ length: info.chapters }, (_, i) => i + 1).map((n) => h("button", {
          key: n, type: "button",
          className: `bb-chapter${state.book === book && state.chapter === n ? " is-current" : ""}`,
          onClick: () => bible.goTo({ book, chapter: n }),
        }, String(n)))),
    );
  } else {
    body = h("div", { className: "bb-books" },
      [["OT", t("bib.ot")], ["NT", t("bib.nt")]].map(([key, label]) => h("div", { key, className: "bb-group" },
        h("button", { type: "button", className: "bb-group-toggle", ariaExpanded: testament[key] ? "true" : "false",
          onClick: () => setTestament({ ...testament, [key]: !testament[key] }) },
          h("i", { className: `bi bi-chevron-${testament[key] ? "down" : "right"}` }), label),
        testament[key] && h("div", { className: "bb-book-list" },
          books.filter((b) => b.testament === key).map((b) => h("button", {
            key: b.id, type: "button", className: `bb-book${state.book === b.id ? " is-current" : ""}`,
            onClick: () => setBook(b.id),
          }, bookName(b))),
        ),
      )),
    );
  }

  return h("div", { className: "bb" },
    h("div", { className: "bb-head" },
      h("i", { className: "bi bi-book" }),
      h("span", { className: "bb-head-title" }, t("bib.title")),
      info?.ready && h("select", {
        className: "bb-version", title: t("bib.version"), value: version,
        onChange: (e) => bible.set({ version: e.target.value }),
      }, versions.map((v) => h("option", { key: v.id, value: v.id }, `${v.abbr} · ${v.lang}`))),
    ),
    info?.ready && h("div", { className: "bb-search" },
      h("input", {
        className: "bb-input", type: "text", value: query, placeholder: t("bib.goPlaceholder"), spellcheck: "false",
        onInput: (e) => setQuery(e.target.value),
        onKeyDown: (e) => { if (e.key === "Enter") { e.preventDefault(); go(); } if (e.key === "Escape") { setQuery(""); setResults(null); } },
      }),
      h("button", { type: "button", className: "bb-go", title: t("bib.go"), disabled: busy, onClick: go },
        busy ? h(Spinner, { size: "sm" }) : h("i", { className: "bi bi-arrow-right" })),
    ),
    error && info?.ready && h("div", { className: "bb-error" }, error),
    h("div", { className: "bb-body" }, body),
    info?.ready && h("div", { className: "bb-foot", title: t("bib.sourcesTitle") },
      h("i", { className: "bi bi-unlock" }), " ", t("bib.sources"), ": ", versions.map((v) => v.abbr).join(", "), " · ", (info.sources ?? []).length + " +"),
  );
}
