// Find and replace in the visual editor (Ctrl+F / Ctrl+H): a ProseMirror plugin that
// highlights every match of the search. The current match is the selection itself, so
// Esc leaves it selected in the page and typing replaces it — as in Word.

import { state as pmState, view as pmView } from "./assets/prosemirror/prosemirror.js";

const { Plugin, PluginKey, TextSelection } = pmState;
const { Decoration, DecorationSet } = pmView;

export const findKey = new PluginKey("find");

const MAX_MATCHES = 10000;

// The editor turns " ' ... - into typographic characters as you type; the search
// accepts either form, so "Não é uma boia" finds “Não é uma boia”.
const QUOTES = '["“”«»]';
const APOSTROPHES = "['‘’]";
const DASHES = "[-–—]";
const LOOSE = {
  '"': QUOTES, "“": QUOTES, "”": QUOTES, "«": QUOTES, "»": QUOTES,
  "'": APOSTROPHES, "‘": APOSTROPHES, "’": APOSTROPHES,
  "-": DASHES, "–": DASHES, "—": DASHES,
  "…": "(?:…|\\.\\.\\.)",
};

export function searchRegex(query, { caseSensitive = false, wholeWord = false } = {}) {
  if (!query) return null;
  let src = "";
  for (const ch of query.replace(/\.\.\./g, "…")) {
    if (LOOSE[ch]) src += LOOSE[ch];
    else if (/\s/.test(ch)) src += "\\s";
    else src += ch.replace(/[.*+?^${}()|[\]\\/]/g, "\\$&");
  }
  if (wholeWord) src = `(?<![\\p{L}\\p{N}_])(?:${src})(?![\\p{L}\\p{N}_])`;
  return new RegExp(src, caseSensitive ? "gu" : "giu");
}

// Every match in the document. Per textblock, so a match may cross marks
// (pa**la**vra); footnotes and images are one opaque character.
function search(doc, re) {
  const found = [];
  if (!re) return found;
  doc.descendants((block, blockPos) => {
    if (found.length >= MAX_MATCHES) return false;
    if (!block.isTextblock) return true;
    let text = "";
    const segments = []; // [start in text, doc position]
    block.forEach((child, offset) => {
      segments.push([text.length, blockPos + 1 + offset]);
      text += child.isText ? child.text : "￼";
    });
    const toPos = (i) => {
      let k = segments.length - 1;
      while (k > 0 && segments[k][0] > i) k--;
      return segments[k][1] + (i - segments[k][0]);
    };
    for (const m of text.matchAll(re)) {
      found.push({ from: toPos(m.index), to: toPos(m.index + m[0].length - 1) + 1 });
      if (found.length >= MAX_MATCHES) break;
    }
    return false;
  });
  return found;
}

// The first place `text` occurs, as typed (quotes and dashes loose, as in the find box) —
// the first one that passes prefer({ from, to }), if any does.
export function locate(doc, text, prefer = null) {
  const matches = search(doc, searchRegex(text, { caseSensitive: true }));
  return (prefer && matches.find(prefer)) ?? matches[0] ?? null;
}

function build(doc, query, options) {
  const matches = search(doc, searchRegex(query, options));
  const decos = DecorationSet.create(doc, matches.map((m) => Decoration.inline(m.from, m.to, { class: "bk-find-match" })));
  return { query, options, matches, decos };
}

const EMPTY = { query: "", options: {}, matches: [], decos: DecorationSet.empty };

export function findPlugin() {
  return new Plugin({
    key: findKey,
    state: {
      init: () => EMPTY,
      apply(tr, value, _old, next) {
        const meta = tr.getMeta(findKey);
        if (meta) return meta.query ? build(next.doc, meta.query, meta.options) : EMPTY;
        return tr.docChanged && value.query ? build(next.doc, value.query, value.options) : value;
      },
    },
    props: {
      decorations(state) {
        const { decos, matches } = findKey.getState(state);
        const m = matches[currentIndex(state)];
        return m ? decos.add(state.doc, [Decoration.inline(m.from, m.to, { class: "bk-find-current" })]) : decos;
      },
    },
  });
}

// The match the selection is on, or -1.
export function currentIndex(state) {
  const { matches } = findKey.getState(state);
  const { from, to } = state.selection;
  return matches.findIndex((m) => m.from === from && m.to === to);
}

export function findInfo(state) {
  const s = findKey.getState(state);
  return { total: s.matches.length, current: currentIndex(state), capped: s.matches.length >= MAX_MATCHES };
}

const select = (state, m) => state.tr.setSelection(TextSelection.create(state.doc, m.from, m.to));

// A new search (each keystroke in the find box): the first match from where the
// selection starts, so refining the word keeps you in place.
export function setSearch(query, options) {
  return (state, dispatch) => {
    const matches = search(state.doc, searchRegex(query, options));
    const m = matches.find((x) => x.from >= state.selection.from) ?? matches[0];
    const tr = state.tr.setMeta(findKey, { query, options });
    dispatch?.(m ? tr.setSelection(TextSelection.create(tr.doc, m.from, m.to)) : tr);
    return !!m;
  };
}

export function findNext(dir = 1) {
  return (state, dispatch) => {
    const { matches } = findKey.getState(state);
    if (!matches.length) return false;
    const { from, to } = state.selection;
    const m = dir > 0
      ? matches.find((x) => x.from >= to) ?? matches[0]
      : matches.findLast((x) => x.to <= from) ?? matches[matches.length - 1];
    dispatch?.(select(state, m));
    return true;
  };
}

// Replaces the current match (or, with none, goes to the next) and moves on.
export function replaceCurrent(text) {
  return (state, dispatch) => {
    const { query, options, matches } = findKey.getState(state);
    const m = matches[currentIndex(state)];
    if (!m) return findNext(1)(state, dispatch);
    if (!dispatch) return true;
    const tr = text ? state.tr.insertText(text, m.from, m.to) : state.tr.delete(m.from, m.to);
    const after = tr.mapping.map(m.to);
    const left = search(tr.doc, searchRegex(query, options));
    const n = left.find((x) => x.from >= after) ?? left[0];
    if (n) tr.setSelection(TextSelection.create(tr.doc, n.from, n.to));
    dispatch(tr);
    return true;
  };
}

// Every match at once — a single undo step. onCount(n) gets how many.
export function replaceAll(text, onCount) {
  return (state, dispatch) => {
    const { matches } = findKey.getState(state);
    if (!matches.length) return false;
    if (dispatch) {
      const tr = state.tr;
      for (let i = matches.length - 1; i >= 0; i--) {
        const { from, to } = matches[i];
        if (text) tr.insertText(text, from, to);
        else tr.delete(from, to);
      }
      dispatch(tr);
      onCount?.(matches.length);
    }
    return true;
  };
}
