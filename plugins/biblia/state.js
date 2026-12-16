// Where the reader is (book, chapter, the verse to highlight, the translations) — shared by the
// sidebar tab, the reading column and the commands, and remembered between sessions.

const KEY = "ce-biblia";
const API = "/api/plugins/biblia";

const listeners = new Set();
let state = load();

function load() {
  const base = { open: false, book: "JHN", chapter: 1, verse: null, version: "", parallel: "", size: 18 };
  try {
    const saved = JSON.parse(localStorage.getItem(KEY) ?? "{}");
    return { ...base, ...(saved && typeof saved === "object" ? saved : {}) };
  } catch {
    return base;
  }
}

export const bible = {
  get: () => state,
  set(changes) {
    state = { ...state, ...changes };
    try { localStorage.setItem(KEY, JSON.stringify(state)); } catch { /* private window */ }
    for (const fn of listeners) fn(state);
  },
  subscribe(fn) {
    listeners.add(fn);
    return () => listeners.delete(fn);
  },
  // go to a place and open the column
  goTo({ book, chapter, verse = null }) {
    bible.set({ open: true, book, chapter, verse });
  },
};

let statusPromise = null;
// GET /status, shared: the versions, the books and whether the database is ready.
export function status(force = false) {
  if (!statusPromise || force) {
    statusPromise = fetch(`${API}/status?lang=${encodeURIComponent(document.documentElement.lang || "pt-BR")}`)
      .then((r) => r.json())
      .then((data) => {
        if (!data.ready) statusPromise = null; // ask again next time
        return data;
      })
      .catch((err) => { statusPromise = null; throw err; });
  }
  return statusPromise;
}

export async function api(path, params = {}) {
  const query = new URLSearchParams({ lang: document.documentElement.lang || "pt-BR" });
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null && v !== "") query.set(k, v);
  const res = await fetch(`${API}${path}?${query}`);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err = new Error(data.detail ?? `HTTP ${res.status}`);
    err.status = res.status;
    throw err;
  }
  return data;
}

// "16 Porque Deus amou… — João 3:16 (ULB)" as Markdown, for the clipboard and the document
export function verseMarkdown(reference, abbr, verses) {
  const lines = verses.map((v) => `> ${v.verse} ${v.text}`);
  return `${lines.join("\n")}\n>\n> — ${reference} (${abbr})\n`;
}

// The verse into the document on screen, where its cursor is; with none, to the clipboard.
export async function insertVerse(app, markdown) {
  if (app.editorInsert(`\n${markdown}\n`)) { app.toast.success(app.t("bib.inserted")); return; }
  try {
    await navigator.clipboard.writeText(markdown);
    app.toast.info(app.t("bib.insertCopied"));
  } catch {
    app.toast.error(app.t("bib.insertFailed"));
  }
}
