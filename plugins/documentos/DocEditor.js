// The visual editor: a ProseMirror page with a Word-like toolbar, for any Markdown
// document (and, through the Livro plugin, a book's chapters). The file stays Markdown
// (format.js) — that's what Claude Code reads, edits and diffs; this view parses it on
// open and serializes it back on every change.

import { h, useEffect, useRef, useState, useI18n } from "/dist/fluxaway.js";
import {
  state as pmState, view as pmView, model, transform, commands, history, inputrules, schemaList,
  keymap, dropCursor, gapCursor, tables,
} from "./assets/prosemirror/prosemirror.js";
import { schema, parseMarkdown, serializeMarkdown, markdownSlice, countWords, assetUrl, HIGHLIGHTS, NAME_BREAKS, noteText } from "./format.js";
import { spellPlugin, spellKey, wordAt } from "./spell.js";
import { findKey, findPlugin, findInfo, setSearch, findNext, replaceCurrent, replaceAll, locate } from "./find.js";
import { FindBar } from "./FindBar.js";
import { FontPicker } from "./FontPicker.js";
import { NoteBox } from "./NoteBox.js";
import { spellingEnabled, setSpellingEnabled, setSpellingLanguage } from "/components/common/spelling.js";
import { SpellMenu } from "/components/common/SpellMenu.js";

const { EditorState, NodeSelection, Selection, TextSelection, Plugin } = pmState;
const { EditorView, Decoration, DecorationSet } = pmView;
const { Slice, Fragment } = model;
const { toggleMark, setBlockType, wrapIn, lift, baseKeymap, chainCommands, exitCode } = commands;
const { undo, redo, closeHistory, history: historyPlugin } = history;
const { inputRules, InputRule, wrappingInputRule, textblockTypeInputRule, smartQuotes, ellipsis, emDash, undoInputRule } = inputrules;
const { wrapInList, splitListItem, liftListItem, sinkListItem } = schemaList;
const { tableEditing, goToNextCell, isInTable, selectedRect, addRow, TableMap, TableView } = tables;
const N = schema.nodes;
const M = schema.marks;

// --- commands --------------------------------------------------------------------------

function setAlign(align) {
  return (state, dispatch) => {
    const { from, to } = state.selection;
    let found = false;
    const tr = state.tr;
    state.doc.nodesBetween(from, to, (node, pos) => {
      if (node.type === N.paragraph) {
        found = true;
        tr.setNodeMarkup(pos, null, { ...node.attrs, align: node.attrs.align === align ? null : align });
      }
    });
    if (!found) return false;
    dispatch?.(tr.scrollIntoView());
    return true;
  };
}

function insertBlock(type) {
  return (state, dispatch) => {
    if (dispatch) dispatch(state.tr.replaceSelectionWith(type.create()).scrollIntoView());
    return true;
  };
}

// Another extension's Markdown (app.editorInsert: the Bible's verse). A few words go in the
// line, at the cursor; blocks go after the one the cursor is in — never inside its list, table
// or quote — or in its place when it is an empty line.
function insertMarkdown(text) {
  return (state, dispatch) => {
    const { from, to, $from, $to } = state.selection;
    const tr = closeHistory(state.tr); // one undo takes it back, and nothing else
    const { content } = markdownSlice(text);
    const line = !text.includes("\n") && content.childCount === 1 && content.firstChild.type === N.paragraph;
    if (line && $from.parent.type.spec.code) {
      tr.insertText(text);
    } else if (line && $from.parent.inlineContent) {
      const [before, after] = [text.match(/^\s*/)[0], text.match(/\s*$/)[0]]; // Markdown drops them
      const words = Fragment.from(before ? schema.text(before) : null).append(content.firstChild.content)
        .append(Fragment.from(after ? schema.text(after) : null));
      tr.replaceRange(from, to, new Slice(words, 0, 0));
    } else {
      const empty = $to.depth === 1 && $to.parent.type === N.paragraph && !$to.parent.content.size;
      const at = empty ? $to.before(1) : $to.depth ? $to.after(1) : $to.pos;
      tr.replaceWith(at, empty ? $to.after(1) : at, content);
      tr.setSelection(Selection.near(tr.doc.resolve(at + content.size), -1)); // the next one goes after this
    }
    dispatch?.(tr.scrollIntoView());
    return true;
  };
}

function insertFootnote(state, dispatch) {
  if (!N.footnote.validContent(Fragment.empty) || !state.selection.$from.parent.inlineContent) return false;
  if (dispatch) {
    const pos = state.selection.to;
    const tr = state.tr.insert(pos, N.footnote.create());
    dispatch(tr.setSelection(NodeSelection.create(tr.doc, pos)).scrollIntoView());
  }
  return true;
}

function toggleQuote(state, dispatch) {
  const { $from } = state.selection;
  for (let d = $from.depth; d > 0; d--) {
    if ($from.node(d).type === N.blockquote) return lift(state, dispatch);
  }
  return wrapIn(N.blockquote)(state, dispatch);
}

const hardBreak = chainCommands(exitCode, (state, dispatch) => {
  dispatch?.(state.tr.replaceSelectionWith(N.hard_break.create()).scrollIntoView());
  return true;
});

// --- tables -----------------------------------------------------------------------------

// The cursor at the start of the cell at (row, col) of the table found at tableStart.
function toCell(tr, tableStart, row, col) {
  const table = tr.doc.nodeAt(tableStart - 1);
  const pos = tableStart + TableMap.get(table).positionAt(row, col, table) + 1;
  return tr.setSelection(TextSelection.create(tr.doc, pos)).scrollIntoView();
}

// Tab in the last cell adds a row, as in Word.
function nextCellOrRow(state, dispatch) {
  if (!isInTable(state)) return false;
  if (goToNextCell(1)(state, dispatch)) return true;
  if (dispatch) {
    const rect = selectedRect(state);
    dispatch(toCell(addRow(state.tr, rect, rect.map.height), rect.tableStart, rect.map.height, 0));
  }
  return true;
}

// Enter: the cell below; from the last row, out of the table into the paragraph after it.
// A cell is one line of Markdown, so there is no new line inside it (nor Shift-Enter's).
function cellBelow(state, dispatch) {
  if (!isInTable(state)) return false;
  if (!dispatch) return true;
  const rect = selectedRect(state);
  if (rect.bottom < rect.map.height) {
    dispatch(toCell(state.tr, rect.tableStart, rect.bottom, rect.left));
    return true;
  }
  const after = rect.tableStart - 1 + rect.table.nodeSize;
  const tr = state.tr;
  if (tr.doc.nodeAt(after)?.type !== N.paragraph) tr.insert(after, N.paragraph.create());
  dispatch(tr.setSelection(TextSelection.create(tr.doc, after + 1)).scrollIntoView());
  return true;
}

// Names in a table — a data dictionary's TB_X.COLUNA, VARCHAR2, values in capitals — are
// one long word to the browser. They never get a hyphen (it would read as part of the
// name), but a cell may wrap at NAME_BREAKS (an invisible <wbr>), so a narrow column
// doesn't push the table past the page.
const NAME = /[\p{L}\p{N}]+(?:(?:[_/]|\.(?=\p{L}))[\p{L}\p{N}]+)+|\p{Lu}[\p{Lu}\p{N}]+(?!\p{Ll})/gu;
const wbr = () => document.createElement("wbr");

function tableNames(doc) {
  const decos = [];
  doc.descendants((node, pos, parent) => {
    if (node.isText && parent.type.spec.tableRole?.includes("cell")) {
      for (const m of node.text.matchAll(NAME)) {
        decos.push(Decoration.inline(pos + m.index, pos + m.index + m[0].length, { class: "bk-name" }));
      }
      for (const m of node.text.matchAll(NAME_BREAKS)) {
        decos.push(Decoration.widget(pos + m.index + 1, wbr, { side: -1, ignoreSelection: true, key: "wbr" }));
      }
    }
    return !node.isTextblock || !!node.type.spec.tableRole;
  });
  return DecorationSet.create(doc, decos);
}

const tableNamesPlugin = () => new Plugin({
  state: {
    init: (_config, state) => tableNames(state.doc),
    apply: (tr, set) => (tr.docChanged ? tableNames(tr.doc) : set),
  },
  props: { decorations(state) { return this.getState(state); } },
});

const TABLE_KEYS = {
  Tab: nextCellOrRow,
  "Shift-Tab": (state, dispatch) => isInTable(state) && (goToNextCell(-1)(state, dispatch) || true),
  Enter: cellBelow,
  "Shift-Enter": isInTable,
  "Mod-Enter": isInTable,
};

// --- the highlighter --------------------------------------------------------------------

// The colors in the interface, as message keys: each one's name, the pen's tooltip and
// its menu item's. The ids (amarelo…) are the file format — [trecho]{.amarelo}.
export const HIGHLIGHT_NAMES = { amarelo: "doc.hl.yellow", verde: "doc.hl.green", rosa: "doc.hl.pink", azul: "doc.hl.blue" };
const HIGHLIGHT_PEN = { amarelo: "doc.hl.yellowPen", verde: "doc.hl.greenPen", rosa: "doc.hl.pinkPen", azul: "doc.hl.bluePen" };
const HIGHLIGHT_PICK = { amarelo: "doc.hl.yellowPick", verde: "doc.hl.greenPick", rosa: "doc.hl.pinkPick", azul: "doc.hl.bluePick" };
const WORD_CHAR = /[\p{L}\p{N}'’-]/u;

// The word around a cursor, for highlighting without a selection.
function wordRange($pos) {
  let text = ""; // one character per position of the paragraph
  $pos.parent.forEach((child) => { text += child.isText ? child.text : "\ufffc".repeat(child.nodeSize); });
  let a = $pos.parentOffset;
  let b = a;
  while (a > 0 && WORD_CHAR.test(text[a - 1])) a--;
  while (b < text.length && WORD_CHAR.test(text[b])) b++;
  return a === b ? null : { from: $pos.start() + a, to: $pos.start() + b };
}

// color null: any color.
function allHighlighted(doc, from, to, color) {
  let any = false;
  let all = true;
  doc.nodesBetween(from, to, (node) => {
    if (!node.isText) return;
    any = true;
    if (!node.marks.some((m) => m.type === M.highlight && (color === null || m.attrs.color === color))) all = false;
  });
  return any && all;
}

// The selection (or the word at the cursor) gets `color`; with null — or, toggling,
// when it's all that color already — the mark comes off. A new color keeps the comments.
function highlight(color, { toggle = false } = {}) {
  return (state, dispatch) => {
    let { from, to, empty } = state.selection;
    if (empty) {
      const word = wordRange(state.selection.$from);
      if (!word) return false;
      ({ from, to } = word);
    }
    if (dispatch) {
      const tr = state.tr;
      if (!color || (toggle && allHighlighted(state.doc, from, to, color))) tr.removeMark(from, to, M.highlight);
      else {
        state.doc.nodesBetween(from, to, (node, pos) => {
          if (!node.isInline) return true;
          const note = M.highlight.isInSet(node.marks)?.attrs.note ?? null;
          tr.addMark(Math.max(pos, from), Math.min(pos + node.nodeSize, to), M.highlight.create({ color, note }));
          return false;
        });
      }
      dispatch(tr.scrollIntoView());
    }
    return true;
  };
}

// The highlighted passage at the selection — the whole run of one mark around the cursor,
// or holding all of the selection: { from, to, color, note } — or null.
function passageAt(state) {
  const { from, to, empty, $from, $to } = state.selection;
  const parent = $from.parent;
  if (!parent.inlineContent || !$from.sameParent($to)) return null;
  const mark = M.highlight.isInSet($from.nodeAfter?.marks ?? [])
    ?? (empty ? M.highlight.isInSet($from.nodeBefore?.marks ?? []) : null);
  if (!mark) return null;
  let pos = $from.start();
  let start = null;
  for (let i = 0; i <= parent.childCount; i++) {
    const child = i < parent.childCount ? parent.child(i) : null;
    if (child && mark.isInSet(child.marks)) {
      if (start === null) start = pos;
    } else if (start !== null) {
      if (start <= from && to <= pos) return { from: start, to: pos, color: mark.attrs.color, note: mark.attrs.note };
      start = null;
    }
    if (child) pos += child.nodeSize;
  }
  return null;
}

// Before a comment: the selection (or the word at the cursor) becomes one highlighted
// passage — with the color and the comment it already had in part, or the pen's color.
function markPassage(penColor) {
  return (state, dispatch) => {
    if (passageAt(state)) return true;
    let { from, to, empty, $from, $to } = state.selection;
    if (!$from.parent.inlineContent || !$from.sameParent($to)) return false;
    if (empty) {
      const word = wordRange($from);
      if (!word) return false;
      ({ from, to } = word);
    }
    let had = null;
    state.doc.nodesBetween(from, to, (node) => {
      had ??= M.highlight.isInSet(node.marks) ?? null;
      return !node.isInline;
    });
    const tr = state.tr.addMark(from, to, M.highlight.create({ color: had?.attrs.color ?? penColor, note: had?.attrs.note ?? null }));
    if (!tr.docChanged) return false; // a code block: no marks there
    dispatch?.(tr);
    return true;
  };
}

// The passage at the selection gets the comment `note` ("" or null: none).
function setNote(note) {
  return (state, dispatch) => {
    const passage = passageAt(state);
    if (!passage) return false;
    const text = noteText(note) || null;
    if (text === passage.note) return true;
    dispatch?.(state.tr.addMark(passage.from, passage.to, M.highlight.create({ color: passage.color, note: text })));
    return true;
  };
}

// The selection (or the word at the cursor) in the font `name`; null: back to the text's
// font. With no word at the cursor, it's what comes next that changes.
function setFont(name) {
  return (state, dispatch) => {
    let { from, to, empty } = state.selection;
    if (empty) {
      const word = wordRange(state.selection.$from);
      if (!word) {
        if (dispatch) dispatch(name ? state.tr.addStoredMark(M.font.create({ name })) : state.tr.removeStoredMark(M.font));
        return true;
      }
      ({ from, to } = word);
    }
    if (dispatch) {
      const tr = state.tr.removeMark(from, to, M.font);
      if (name) tr.addMark(from, to, M.font.create({ name }));
      dispatch(tr.scrollIntoView());
    }
    return true;
  };
}

// The font under the selection: its name, "" for the text's own, null for several.
function fontAt(state) {
  const { from, to, empty, $from } = state.selection;
  if (empty) return M.font.isInSet(state.storedMarks ?? $from.marks())?.attrs.name ?? "";
  let name;
  let mixed = false;
  state.doc.nodesBetween(from, to, (node) => {
    if (!node.isText) return;
    const here = M.font.isInSet(node.marks)?.attrs.name ?? "";
    if (name === undefined) name = here;
    else if (name !== here) mixed = true;
  });
  return mixed ? null : name ?? "";
}

// The color under the selection, or null (none, or several).
function highlightAt(state) {
  const { from, to, empty, $from } = state.selection;
  if (empty) return M.highlight.isInSet($from.marks())?.attrs.color ?? null;
  let color;
  let mixed = false;
  state.doc.nodesBetween(from, to, (node) => {
    if (!node.isText) return;
    const here = M.highlight.isInSet(node.marks)?.attrs.color ?? null;
    if (color === undefined) color = here;
    else if (color !== here) mixed = true;
  });
  return mixed ? null : color ?? null;
}

const HL_KEY = "ce-book-highlighter";
const ZOOM_KEY = "ce-doc-zoom"; // the page's zoom, 0.5–2 (Ctrl + mouse wheel)

function storedZoom() {
  try {
    const zoom = Number(localStorage.getItem(ZOOM_KEY));
    return zoom >= 0.5 && zoom <= 2 ? zoom : 1;
  } catch {
    return 1;
  }
}
function storedHighlight() {
  try {
    const color = localStorage.getItem(HL_KEY);
    return HIGHLIGHTS.includes(color) ? color : HIGHLIGHTS[0];
  } catch {
    return HIGHLIGHTS[0];
  }
}

// The next underlined word after the cursor (wrapping around), selected — F7, as in Word.
function nextMisspelled(state, dispatch) {
  const decos = spellKey.getState(state)?.decos;
  const all = decos ? decos.find() : [];
  if (!all.length) return false;
  const from = state.selection.to;
  const next = all.find((d) => d.from >= from) ?? all[0];
  dispatch?.(state.tr.setSelection(TextSelection.create(state.doc, next.from, next.to)).scrollIntoView());
  return true;
}

function buildKeymap(highlighterColor, openNote) {
  return {
    F7: nextMisspelled,
    "Mod-Alt-h": (state, dispatch) => highlight(highlighterColor(), { toggle: true })(state, dispatch),
    "Mod-Alt-m": () => { openNote(); return true; }, // a comment, as in Word
    "Mod-z": undo,
    "Mod-y": redo,
    "Shift-Mod-z": redo,
    Backspace: undoInputRule,
    "Mod-b": toggleMark(M.strong),
    "Mod-i": toggleMark(M.em),
    "Mod-Alt-0": setBlockType(N.paragraph),
    "Mod-Alt-1": setBlockType(N.heading, { level: 1 }),
    "Mod-Alt-2": setBlockType(N.heading, { level: 2 }),
    "Mod-Alt-3": setBlockType(N.heading, { level: 3 }),
    "Mod-e": setAlign("center"),
    "Mod-r": setAlign("right"),
    "Mod-Alt-f": insertFootnote,
    "Mod-Enter": insertBlock(N.page_break),
    "Shift-Enter": hardBreak,
    Enter: splitListItem(N.list_item),
    Tab: (state, dispatch) => { sinkListItem(N.list_item)(state, dispatch); return true; },
    "Shift-Tab": (state, dispatch) => { liftListItem(N.list_item)(state, dispatch); return true; },
  };
}

function buildInputRules() {
  return inputRules({
    rules: [
      ...smartQuotes, ellipsis, emDash,
      new InputRule(/^-\s$/, "— "), // dialogue: a hyphen at the start becomes the dash that opens a line of dialogue
      wrappingInputRule(/^\s*>\s$/, N.blockquote),
      wrappingInputRule(/^(\d+)\.\s$/, N.ordered_list, (m) => ({ order: +m[1] }), (m, node) => node.childCount + node.attrs.order === +m[1]),
      wrappingInputRule(/^\s*\*\s$/, N.bullet_list),
      textblockTypeInputRule(/^(#{1,3})\s$/, N.heading, (m) => ({ level: m[1].length })),
    ],
  });
}

// --- node views ------------------------------------------------------------------------

// A footnote is a superscript number; selecting it opens a small editor for its
// text (the ProseMirror footnote pattern: a nested view on the node's content).
// t: the interface's translator.
class FootnoteView {
  constructor(node, view, getPos, t) {
    this.node = node;
    this.outerView = view;
    this.getPos = getPos;
    this.t = t;
    this.dom = document.createElement("span");
    this.dom.className = "bk-footnote";
    this.dom.title = node.textContent || t("doc.footnote");
    this.innerView = null;
  }

  selectNode() {
    this.dom.classList.add("ProseMirror-selectednode");
    if (!this.innerView) this.open();
  }

  deselectNode() {
    this.dom.classList.remove("ProseMirror-selectednode");
    if (this.innerView) this.close();
  }

  open() {
    const popup = this.dom.appendChild(document.createElement("span"));
    popup.className = "bk-footnote-popup";
    const label = popup.appendChild(document.createElement("span"));
    label.className = "bk-footnote-popup-label";
    label.textContent = this.t("doc.footnoteHint");
    const leave = () => {
      const pos = this.getPos() + this.node.nodeSize;
      const { state } = this.outerView;
      this.outerView.dispatch(state.tr.setSelection(TextSelection.create(state.doc, pos)));
      this.outerView.focus();
      return true;
    };
    this.innerView = new EditorView(popup, {
      state: EditorState.create({
        doc: this.node,
        plugins: [keymap({
          "Mod-z": () => undo(this.outerView.state, this.outerView.dispatch),
          "Mod-y": () => redo(this.outerView.state, this.outerView.dispatch),
          "Mod-b": toggleMark(M.strong),
          "Mod-i": toggleMark(M.em),
          "Shift-Enter": (state, dispatch) => { dispatch(state.tr.replaceSelectionWith(N.hard_break.create())); return true; },
          Enter: leave,
          Escape: leave,
        })],
      }),
      dispatchTransaction: (tr) => this.dispatchInner(tr),
      handleDOMEvents: {
        mousedown: () => {
          // clicking in the popup while the outer editor has focus moves focus in
          if (this.outerView.hasFocus()) this.innerView.focus();
        },
      },
      attributes: { spellcheck: "true" },
    });
    if (!this.node.content.size) setTimeout(() => this.innerView?.focus(), 0);
  }

  close() {
    this.innerView.destroy();
    this.innerView = null;
    this.dom.textContent = "";
  }

  dispatchInner(tr) {
    const { state, transactions } = this.innerView.state.applyTransaction(tr);
    this.innerView.updateState(state);
    if (!tr.getMeta("fromOutside")) {
      const outerTr = this.outerView.state.tr;
      const offsetMap = transform.StepMap.offset(this.getPos() + 1);
      for (const t of transactions) {
        for (const step of t.steps) {
          const mapped = step.map(offsetMap);
          if (mapped) outerTr.step(mapped);
        }
      }
      if (outerTr.docChanged) this.outerView.dispatch(outerTr);
    }
  }

  update(node) {
    if (!node.sameMarkup(this.node)) return false;
    this.node = node;
    this.dom.title = node.textContent || this.t("doc.footnote");
    if (this.innerView) {
      const { state } = this.innerView;
      const start = node.content.findDiffStart(state.doc.content);
      if (start != null) {
        let { a: endA, b: endB } = node.content.findDiffEnd(state.doc.content);
        const overlap = start - Math.min(endA, endB);
        if (overlap > 0) { endA += overlap; endB += overlap; }
        this.innerView.dispatch(state.tr.replace(start, endB, node.slice(start, endA)).setMeta("fromOutside", true));
      }
    }
    return true;
  }

  destroy() {
    if (this.innerView) this.close();
  }

  stopEvent(event) {
    return !!this.innerView && this.innerView.dom.contains(event.target);
  }

  ignoreMutation() {
    return true;
  }
}

function imageView(chapterPath, editCaption, t) {
  return (node, view, getPos) => {
    const dom = document.createElement("img");
    const paint = (n) => {
      dom.src = assetUrl(chapterPath, n.attrs.src);
      dom.alt = n.attrs.alt || "";
      dom.title = n.attrs.alt ? t("doc.imageCaptioned", { caption: n.attrs.alt }) : t("doc.imageNoCaption");
    };
    paint(node);
    dom.className = "bk-image";
    dom.addEventListener("dblclick", async () => {
      const alt = await editCaption(node.attrs.alt || "");
      if (alt === null) return;
      view.dispatch(view.state.tr.setNodeMarkup(getPos(), null, { ...node.attrs, alt }));
    });
    return {
      dom,
      update(next) {
        if (next.type !== node.type) return false;
        node = next;
        paint(next);
        return true;
      },
    };
  };
}

// "capitulos/01.md", "imagens/a.png" → "../imagens/a.png"
function relativeTo(fromFile, target) {
  const from = fromFile.split("/").slice(0, -1);
  const to = target.split("/");
  let i = 0;
  while (i < from.length && i < to.length - 1 && from[i] === to[i]) i++;
  return [...from.slice(i).map(() => ".."), ...to.slice(i)].join("/");
}

// Where a document's pasted images go: imagens/ beside it.
export function imagesBeside(path) {
  const dir = path.split("/").slice(0, -1).join("/");
  return dir ? `${dir}/imagens` : "imagens";
}

async function uploadImage(file, folder, t) {
  const name = encodeURIComponent(file.name || "imagem.png");
  const res = await fetch(`/api/plugins/documentos/asset?name=${name}&folder=${encodeURIComponent(folder)}`, {
    method: "PUT", body: file, headers: { "Content-Type": "application/octet-stream" },
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail ?? t("doc.imageSaveFailed"));
  return data.path;
}

// Images pasted from Word/web point at the clipboard's temp files: drop those.
function dropForeignImages(slice) {
  const clean = (fragment) => {
    const out = [];
    fragment.forEach((node) => {
      if (node.type === N.image && /^(file|blob|data):/i.test(node.attrs.src)) return;
      out.push(node.isLeaf ? node : node.copy(clean(node.content)));
    });
    return Fragment.from(out);
  };
  return new Slice(clean(slice.content), slice.openStart, slice.openEnd);
}

// --- toolbar state ---------------------------------------------------------------------

function markActive(state, type) {
  const { from, $from, to, empty } = state.selection;
  if (empty) return !!type.isInSet(state.storedMarks || $from.marks());
  return state.doc.rangeHasMark(from, to, type);
}

function toolbarState(state) {
  const { $from } = state.selection;
  const parent = $from.parent;
  let block = "p";
  if (parent.type === N.heading) block = `h${parent.attrs.level}`;
  else if (parent.type === N.code_block) block = "code";
  let quote = false;
  let list = null;
  for (let d = $from.depth; d > 0; d--) {
    const t = $from.node(d).type;
    if (t === N.blockquote) quote = true;
    if (!list && (t === N.bullet_list || t === N.ordered_list)) list = t.name;
  }
  const passage = passageAt(state);
  return {
    strong: markActive(state, M.strong),
    em: markActive(state, M.em),
    highlight: highlightAt(state),
    passageFrom: passage?.from ?? null, // the highlighted passage at the cursor, for its comment
    passageTo: passage?.to ?? null,
    passageColor: passage?.color ?? null,
    note: passage?.note ?? null,
    font: fontAt(state),
    block,
    align: parent.type === N.paragraph ? parent.attrs.align : null,
    quote,
    list,
    undo: undo(state),
    redo: redo(state),
  };
}

const sameToolbar = (a, b) => a && b && Object.keys(a).every((k) => a[k] === b[k]);

function words(doc) {
  return countWords(doc.textBetween(0, doc.content.size, " ", " "));
}

// Markdown line of a document position (for Claude Code's "lines X-Y selected").
function lineAt(doc, pos) {
  try {
    const before = serializeMarkdown(doc.cut(0, pos)).replace(/\n\n\[\^\d+\]:[\s\S]*$/, "").trimEnd();
    return before.split("\n").length;
  } catch {
    return 1;
  }
}

// --- the component ---------------------------------------------------------------------

const BLOCKS = [
  ["p", "doc.normalText"],
  ["h1", "doc.heading1"],
  ["h2", "doc.heading2"],
  ["h3", "doc.heading3"],
];

// imageFolder: where pasted images are saved (workspace-relative; default imagens/
// beside the document). lang: the spell checker's language. font: the page's typeface.
// insertRef: where app.editorInsert finds this editor's insert(text) (the editor's plugins.js).
export function DocEditor({
  path, value, onChange, onCursorChange, lang = "pt-BR", font = "Literata", imageFolder = null, prompt, jumpTo, toast, onPrint,
  insertRef = null,
}) {
  const { t, formatNumber, locale } = useI18n();
  const tRef = useRef(t);
  tRef.current = t;
  const tNow = (key, vars) => tRef.current(key, vars); // for the views made once, below
  const rootRef = useRef(null);
  const mountRef = useRef(null);
  const scrollRef = useRef(null);
  const viewRef = useRef(null);
  const emittedRef = useRef(value); // the Markdown this view last produced or loaded
  const baseRef = useRef(null); // the document of the file as loaded (serializeMarkdown keeps its unchanged blocks)
  const propsRef = useRef({});
  propsRef.current = { onChange, onCursorChange, prompt, toast };
  const fileRef = useRef(null);
  const [tb, setTb] = useState(null);
  const [wordCount, setWordCount] = useState(0);
  const [dark, setDark] = useState(() => {
    try { return localStorage.getItem("ce-book-paper") === "dark"; } catch { return false; }
  });
  const [zoom, setZoom] = useState(storedZoom);
  const zoomAnchorRef = useRef(null); // where the reader was, as a fraction of the page's height
  setSpellingLanguage(lang);
  const [spellOn, setSpellOn] = useState(spellingEnabled);
  const spellOnRef = useRef(spellOn);
  spellOnRef.current = spellOn;
  const [spellErrors, setSpellErrors] = useState(null); // count, or null: no dictionary for this language
  const [menu, setMenu] = useState(null); // right-click on an underlined word: {cx, cy, word, from, to}
  const [hlColor, setHlColor] = useState(storedHighlight); // the highlighter's current color
  const hlColorRef = useRef(hlColor);
  hlColorRef.current = hlColor;
  const [hlMenu, setHlMenu] = useState(false);
  const [noteEdit, setNoteEdit] = useState(false); // the comment box is open to write
  const noteRef = useRef(null); // the comment's card, placed under its passage
  const [find, setFind] = useState(null); // the find box, when open: {withReplace, seed, tick}
  const findRef = useRef(find);
  findRef.current = find;
  const [findStatus, setFindStatus] = useState({ total: 0, current: -1, capped: false });

  const nodeViews = () => ({
    footnote: (node, v, getPos) => new FootnoteView(node, v, getPos, tNow),
    image: imageView(path, (alt) => propsRef.current.prompt?.(tNow("doc.imageCaption"), alt) ?? Promise.resolve(null), tNow),
    table: (node) => new TableView(node, 48), // in a .tableWrapper: too wide, it scrolls sideways
  });

  useEffect(() => {
    let cursorTimer = null;
    let wordsTimer = null;
    const reportCursor = (state) => {
      clearTimeout(cursorTimer);
      cursorTimer = setTimeout(() => {
        const cb = propsRef.current.onCursorChange;
        if (!cb) return;
        const { from, to, empty } = state.selection;
        const line = lineAt(state.doc, from);
        const selection = empty ? null : {
          start: line, end: lineAt(state.doc, to), text: state.doc.textBetween(from, to, "\n\n", " ").slice(0, 20000),
        };
        cb({ line, col: 1, selection, words: words(state.doc) });
      }, 200);
    };

    const insertImages = async (view, files, pos = null) => {
      for (const file of files) {
        try {
          const saved = await uploadImage(file, imageFolder ?? imagesBeside(path), tNow);
          const node = N.image.create({ src: relativeTo(path, saved), alt: "" });
          const { state } = view;
          const tr = pos === null ? state.tr.replaceSelectionWith(N.paragraph.create(null, node))
            : state.tr.insert(pos, N.paragraph.create(null, node));
          view.dispatch(tr.scrollIntoView());
        } catch (err) {
          propsRef.current.toast?.error(err.message);
        }
      }
    };
    const imagesOf = (list) => Array.from(list ?? []).filter((f) => f.type.startsWith("image/"));

    if (spellOnRef.current) fetch("/api/spell/warmup", { method: "POST" }).catch(() => {});
    const doc = parseMarkdown(value);
    baseRef.current = doc; // what the file says: the blocks not changed go back as written
    const view = new EditorView(mountRef.current, {
      state: EditorState.create({
        doc,
        plugins: [
          buildInputRules(),
          keymap(TABLE_KEYS),
          keymap(buildKeymap(() => hlColorRef.current, () => openNoteRef.current())),
          keymap(baseKeymap),
          historyPlugin(),
          dropCursor({ color: "#4a7fd6" }),
          gapCursor(),
          spellPlugin({
            enabled: () => spellOnRef.current,
            onResult: ({ wrong }) => setSpellErrors(wrong === null ? null : wrong.length),
          }),
          findPlugin(),
          tableNamesPlugin(),
          tableEditing(), // last: it handles mouse and arrows in tables broadly
        ],
      }),
      nodeViews: nodeViews(),
      // our checker replaces the browser's (Windows rarely has a pt-BR dictionary)
      attributes: () => ({ spellcheck: spellOnRef.current ? "false" : "true", lang, class: "bk-doc" }),
      handleDOMEvents: {
        contextmenu: (v, event) => {
          const at = v.posAtCoords({ left: event.clientX, top: event.clientY });
          const hit = at && wordAt(v.state, at.pos);
          if (!hit) return false; // the usual menu (copy, paste…)
          event.preventDefault();
          setMenu({ cx: event.clientX, cy: event.clientY, ...hit });
          return true;
        },
      },
      clipboardTextParser: (text, _ctx, plain) => (plain ? null : markdownSlice(text)),
      transformPasted: dropForeignImages,
      handlePaste: (v, event) => {
        const files = imagesOf(event.clipboardData?.files);
        if (!files.length) return false;
        insertImages(v, files);
        return true;
      },
      handleDrop: (v, event) => {
        const files = imagesOf(event.dataTransfer?.files);
        if (!files.length) return false;
        const at = v.posAtCoords({ left: event.clientX, top: event.clientY });
        insertImages(v, files, at ? v.state.doc.resolve(at.pos).after(1) : null);
        return true;
      },
      dispatchTransaction(tr) {
        const next = view.state.apply(tr);
        view.updateState(next);
        if (tr.docChanged && !tr.getMeta("external")) {
          const text = serializeMarkdown(next.doc, baseRef.current);
          emittedRef.current = text;
          propsRef.current.onChange?.(text);
          clearTimeout(wordsTimer);
          wordsTimer = setTimeout(() => setWordCount(words(next.doc)), 300);
        }
        const bar = toolbarState(next);
        setTb((prev) => (sameToolbar(prev, bar) ? prev : bar));
        const f = findInfo(next);
        setFindStatus((prev) => (sameToolbar(prev, f) ? prev : f));
        if (tr.docChanged || tr.selectionSet) reportCursor(next);
      },
    });
    viewRef.current = view;
    view.insertImages = (files) => insertImages(view, files);
    if (insertRef) {
      insertRef.current = (text) => {
        insertMarkdown(text)(view.state, view.dispatch);
        view.focus();
        return true;
      };
    }
    setTb(toolbarState(view.state));
    setWordCount(words(doc));
    reportCursor(view.state);
    return () => {
      clearTimeout(cursorTimer);
      clearTimeout(wordsTimer);
      view.destroy();
      viewRef.current = null;
      if (insertRef) insertRef.current = null;
    };
  }, []);

  // Another language: the footnotes and images are drawn again, with their tooltips in it.
  const localeRef = useRef(locale);
  useEffect(() => {
    if (locale === localeRef.current) return;
    localeRef.current = locale;
    viewRef.current?.setProps({ nodeViews: nodeViews() });
  }, [locale]);

  // The file changed on disk (Claude Code edited it) while this tab had no edits.
  useEffect(() => {
    const view = viewRef.current;
    if (!view || value === emittedRef.current) return;
    emittedRef.current = value;
    const doc = parseMarkdown(value);
    baseRef.current = doc;
    const { from } = view.state.selection;
    const tr = view.state.tr.replaceWith(0, view.state.doc.content.size, doc.content).setDocAttribute("header", doc.attrs.header);
    tr.setSelection(TextSelection.near(tr.doc.resolve(Math.min(from, tr.doc.content.size))));
    tr.setMeta("external", true).setMeta("addToHistory", false);
    view.dispatch(tr);
    setWordCount(words(view.state.doc));
  }, [value]);

  // A jump from elsewhere: a highlighted passage (jumpTo.text — selected) or a
  // project-search hit (jumpTo.line — that Markdown line's text, found in the page).
  useEffect(() => {
    const view = viewRef.current;
    if (!view || !jumpTo || jumpTo.path !== path) return;
    // the same words may be in the text before, unmarked: the highlighted ones first
    const passage = jumpTo.text ? locate(view.state.doc, jumpTo.text, (m) => allHighlighted(view.state.doc, m.from, m.to, null)) : null;
    if (passage) {
      const { state } = view;
      view.dispatch(state.tr.setSelection(TextSelection.create(state.doc, passage.from, passage.to)).scrollIntoView());
      view.focus();
      if (jumpTo.note && passageAt(view.state)) setNoteEdit(true); // "comment" in the book's list of marks
      return;
    }
    const line = (value.split("\n")[(jumpTo.line ?? 1) - 1] ?? "")
      .replace(/\[\^\d+\]|\]\{(\.[a-z]+([ \t]+nota="([^"\\]|\\.)*")?|fonte="[^"]*")\}|[[*_`#>\\]|^\s*([-+]|\d+\.)\s+|^:::.*$/g, "").trim().slice(0, 40);
    if (!line) return;
    let found = null;
    view.state.doc.descendants((node, pos) => {
      if (found !== null || !node.isTextblock) return found === null;
      const at = node.textContent.indexOf(line);
      if (at >= 0) found = pos + 1 + at;
      return false;
    });
    if (found !== null) {
      view.dispatch(view.state.tr.setSelection(TextSelection.create(view.state.doc, found)).scrollIntoView());
      view.focus();
    }
  }, [jumpTo?.tick]);

  // --- find & replace ---

  // Scrolls the desk so the current match shows, clear of the find box.
  const revealMatch = () => {
    const el = mountRef.current?.querySelector(".bk-find-current");
    const box = scrollRef.current;
    if (!el || !box) return;
    const r = el.getBoundingClientRect();
    const b = box.getBoundingClientRect();
    if (r.top >= b.top + 96 && r.bottom <= b.bottom - 48) return;
    box.scrollTop += r.top - b.top - b.height / 3;
  };

  const runFind = (cmd) => {
    const view = viewRef.current;
    if (!view) return;
    cmd(view.state, view.dispatch);
    revealMatch();
  };

  // seeded: the selected text becomes the search — unless it's the match we're already on
  const openFind = (withReplace, seeded = true) => {
    const view = viewRef.current;
    if (!view) return;
    const { state } = view;
    const { from, to, empty } = state.selection;
    const text = !seeded || empty || findInfo(state).current >= 0 ? "" : state.doc.textBetween(from, to, "\n", " ");
    const seed = text.length <= 100 && !/\n/.test(text) ? text : "";
    setFind((f) => ({ withReplace: withReplace || !!f?.withReplace, seed, tick: Date.now() }));
  };

  const closeFind = () => {
    setFind(null);
    const view = viewRef.current;
    if (!view) return;
    view.dispatch(view.state.tr.setMeta(findKey, { query: "" }));
    view.focus(); // the last match stays selected
  };

  // Ctrl+F / Ctrl+H / F3 anywhere but another text field (the terminal, the chat…).
  useEffect(() => {
    const onKey = (e) => {
      const mod = e.ctrlKey || e.metaKey;
      const key = e.key.toLowerCase();
      const open = mod && !e.altKey && !e.shiftKey && (key === "f" || key === "h");
      const f3 = e.key === "F3" && !mod && !e.altKey;
      const esc = e.key === "Escape" && findRef.current && !e.defaultPrevented;
      if (!open && !f3 && !esc) return;
      const inside = rootRef.current?.contains(e.target);
      if (esc) {
        if (inside || e.target === document.body) closeFind();
        return;
      }
      if (!inside && e.target instanceof Element && e.target.closest("input, textarea, select, [contenteditable]")) return;
      e.preventDefault();
      if (f3 && findRef.current) runFind(findNext(e.shiftKey ? -1 : 1));
      else openFind(key === "h", !e.target.closest?.(".bk-find"));
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const run = (cmd) => (e) => {
    e.preventDefault();
    const view = viewRef.current;
    if (!view) return;
    cmd(view.state, view.dispatch, view);
    view.focus();
  };

  const btn = (icon, title, cmd, active = false, disabled = false) => h("button", {
    type: "button",
    className: `bk-tool${active ? " is-active" : ""}`,
    title,
    disabled,
    onMouseDown: run(cmd),
  }, h("i", { className: `bi bi-${icon}` }));

  const setBlock = (e) => {
    const view = viewRef.current;
    if (!view) return;
    const v = e.target.value;
    const cmd = v === "p" ? setBlockType(N.paragraph) : setBlockType(N.heading, { level: +v.slice(1) });
    cmd(view.state, view.dispatch);
    view.focus();
  };

  const refreshSpelling = () => {
    const view = viewRef.current;
    if (view) view.dispatch(view.state.tr.setMeta(spellKey, { refresh: true }));
  };

  const toggleSpell = () => {
    const on = !spellOn;
    setSpellingEnabled(on);
    spellOnRef.current = on;
    setSpellOn(on);
    refreshSpelling();
  };

  const replaceWord = (m, suggestion) => {
    const view = viewRef.current;
    if (!view || view.state.doc.textBetween(m.from, m.to) !== m.word) return;
    view.dispatch(view.state.tr.insertText(suggestion, m.from, m.to));
    view.focus();
  };

  // A color from the menu: it becomes the pen's color and marks the selection.
  const pickHighlight = (color) => {
    setHlColor(color);
    hlColorRef.current = color;
    try { localStorage.setItem(HL_KEY, color); } catch { /* private mode */ }
    setHlMenu(false);
    const view = viewRef.current;
    if (!view) return;
    highlight(color)(view.state, view.dispatch);
    view.focus();
  };

  // --- the comment on a highlighted passage ---

  // Ctrl+Alt+M or the toolbar: the passage at the cursor — or the selection, marked with the
  // pen first — gets the box to write its comment.
  const openNote = () => {
    const view = viewRef.current;
    if (!view) return;
    setHlMenu(false);
    if (!markPassage(hlColorRef.current)(view.state, view.dispatch) || !passageAt(view.state)) {
      propsRef.current.toast?.info(tNow("doc.note.pick"));
      return;
    }
    setNoteEdit(true);
  };
  const openNoteRef = useRef(openNote);
  openNoteRef.current = openNote;

  const closeNote = (cmd, refocus = true) => {
    setNoteEdit(false);
    const view = viewRef.current;
    if (!view) return;
    if (cmd) cmd(view.state, view.dispatch);
    if (refocus) view.focus();
  };

  // The card goes under the passage's last line, at its start when it fits on one line;
  // inside the paper and scrolling with the text.
  const placeNote = () => {
    const el = noteRef.current;
    const view = viewRef.current;
    const box = scrollRef.current;
    const passage = view && passageAt(view.state);
    if (!el || !box || !passage) return;
    try {
      const start = view.coordsAtPos(passage.from, 1);
      const end = view.coordsAtPos(passage.to, -1);
      const desk = box.getBoundingClientRect();
      const paper = mountRef.current.getBoundingClientRect();
      const width = el.offsetWidth;
      const x = Math.abs(start.top - end.top) < 4 ? start.left : end.left - 40;
      const left = Math.max(paper.left + 12, Math.min(x - 12, paper.right - width - 12));
      el.style.left = `${left - desk.left + box.scrollLeft}px`;
      el.style.top = `${end.bottom - desk.top + box.scrollTop + 6}px`;
    } catch { /* the view is being replaced */ }
  };
  const placeNoteRef = useRef(placeNote);
  placeNoteRef.current = placeNote;
  useEffect(() => placeNoteRef.current()); // after every render: the cursor or the text moved
  // the passage went away while its box was open (Claude Code changed the file, undo…)
  useEffect(() => {
    if (noteEdit && tb?.passageFrom == null) setNoteEdit(false);
  }, [noteEdit, tb?.passageFrom]);
  useEffect(() => {
    // the window, the zoom, images loading — and the page's font arriving, which moves the lines
    const place = () => placeNoteRef.current();
    const observer = new ResizeObserver(place);
    if (scrollRef.current) observer.observe(scrollRef.current);
    if (mountRef.current) observer.observe(mountRef.current);
    document.fonts?.addEventListener("loadingdone", place);
    return () => {
      observer.disconnect();
      document.fonts?.removeEventListener("loadingdone", place);
    };
  }, []);

  const pickFont = (name) => {
    const view = viewRef.current;
    if (!view) return;
    setFont(name)(view.state, view.dispatch);
    view.focus();
  };

  // The color menu closes on a click elsewhere or Esc.
  useEffect(() => {
    if (!hlMenu) return undefined;
    const close = (e) => {
      if (e.type === "keydown" ? e.key === "Escape" : !e.target.closest?.(".bk-hl-tool")) setHlMenu(false);
    };
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", close);
    return () => {
      document.removeEventListener("mousedown", close);
      document.removeEventListener("keydown", close);
    };
  }, [hlMenu]);

  const toggleDark = () => {
    setDark((d) => {
      try { localStorage.setItem("ce-book-paper", d ? "light" : "dark"); } catch { /* private mode */ }
      return !d;
    });
  };

  const bar = tb ?? {};
  // Zoom, like a word processor's: Ctrl + mouse wheel over the page, in steps of 10%.
  // The page keeps its layout — the text and the paper grow together.
  const changeZoom = (next) => {
    const el = scrollRef.current;
    if (el) zoomAnchorRef.current = (el.scrollTop + el.clientHeight / 2) / el.scrollHeight;
    const zoomed = Math.min(2, Math.max(0.5, Math.round(next * 10) / 10));
    setZoom(zoomed);
    try { localStorage.setItem(ZOOM_KEY, String(zoomed)); } catch { /* private mode */ }
  };
  const zoomRef = useRef(zoom);
  zoomRef.current = zoom;
  const changeZoomRef = useRef(changeZoom);
  changeZoomRef.current = changeZoom;
  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    let acc = 0;
    const onWheel = (e) => {
      if (!e.ctrlKey) return;
      e.preventDefault();
      acc += e.deltaMode === 1 ? e.deltaY * 40 : e.deltaY; // lines → pixels
      if (Math.abs(acc) < 50) return; // a touchpad pinch comes in small steps
      changeZoomRef.current(zoomRef.current + (acc < 0 ? 0.1 : -0.1));
      acc = 0;
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  }, []);
  // the same place stays in the middle of the window
  useEffect(() => {
    const el = scrollRef.current, anchor = zoomAnchorRef.current;
    if (!el || anchor === null) return;
    el.scrollTop = anchor * el.scrollHeight - el.clientHeight / 2;
    zoomAnchorRef.current = null;
  }, [zoom]);

  return h("div", { className: `bk-editor${dark ? " bk-paper-dark" : ""}`, ref: rootRef },
    h("div", { className: "bk-toolbar", role: "toolbar", ariaLabel: t("doc.formatting") },
      h("select", {
        className: "bk-style-select",
        title: t("doc.paragraphStyle"),
        value: BLOCKS.some(([k]) => k === bar.block) ? bar.block : "p",
        onChange: setBlock,
      }, BLOCKS.map(([k, label]) => h("option", { key: k, value: k }, t(label)))),
      h(FontPicker, { current: bar.font === undefined ? "" : bar.font, bodyFont: font, onPick: pickFont }),
      h("span", { className: "bk-sep" }),
      btn("type-bold", t("doc.bold"), toggleMark(M.strong), bar.strong),
      btn("type-italic", t("doc.italic"), toggleMark(M.em), bar.em),
      h("span", { className: "bk-hl-tool" },
        h("button", {
          type: "button",
          className: `bk-tool bk-hl-main${bar.highlight ? " is-active" : ""}`,
          title: t(HIGHLIGHT_PEN[hlColor]),
          onMouseDown: run(highlight(hlColor, { toggle: true })),
        }, h("i", { className: "bi bi-highlighter" }), h("span", { className: `bk-hl-bar bk-hl-${hlColor}` })),
        h("button", {
          type: "button",
          className: `bk-tool bk-hl-more${hlMenu ? " is-active" : ""}`,
          title: t("doc.hl.colors"),
          ariaHaspopup: "menu",
          ariaExpanded: hlMenu ? "true" : "false",
          onMouseDown: (e) => { e.preventDefault(); setHlMenu((open) => !open); },
        }, h("i", { className: "bi bi-chevron-down" })),
        hlMenu && h("div", { className: "bk-hl-menu", role: "menu", key: "menu" },
          HIGHLIGHTS.map((color) => h("button", {
            key: color,
            type: "button",
            role: "menuitemradio",
            ariaChecked: color === hlColor ? "true" : "false",
            className: `bk-hl-pick${color === hlColor ? " is-current" : ""}`,
            title: t(HIGHLIGHT_PICK[color]),
            onMouseDown: (e) => {
              e.preventDefault();
              pickHighlight(color);
            },
          }, h("span", { className: `bk-hl-swatch bk-hl-${color}` }), t(HIGHLIGHT_NAMES[color]))),
          h("button", {
            type: "button",
            role: "menuitem",
            className: "bk-hl-pick",
            title: t("doc.note.add"),
            onMouseDown: (e) => {
              e.preventDefault();
              openNote();
            },
          }, h("i", { className: "bi bi-chat-square-text" }), bar.note ? t("doc.note.editShort") : t("doc.note.addShort")),
          h("button", {
            type: "button",
            role: "menuitem",
            className: "bk-hl-pick",
            title: t("doc.hl.removeTitle"),
            onMouseDown: (e) => {
              e.preventDefault();
              setHlMenu(false);
              run(highlight(null))(e);
            },
          }, h("i", { className: "bi bi-eraser" }), t("doc.hl.remove")),
        ),
      ),
      h("button", {
        type: "button",
        className: `bk-tool${bar.note ? " is-active" : ""}`,
        title: bar.note ? t("doc.note.edit") : t("doc.note.add"),
        onMouseDown: (e) => { e.preventDefault(); openNote(); },
      }, h("i", { className: "bi bi-chat-square-text" })),
      h("span", { className: "bk-sep" }),
      btn("text-center", t("doc.center"), setAlign("center"), bar.align === "center"),
      btn("text-right", t("doc.alignRight"), setAlign("right"), bar.align === "right"),
      h("span", { className: "bk-sep" }),
      btn("quote", t("doc.quote"), toggleQuote, bar.quote),
      btn("list-ul", t("doc.bulletList"), bar.list === "bullet_list" ? liftListItem(N.list_item) : wrapInList(N.bullet_list), bar.list === "bullet_list"),
      btn("list-ol", t("doc.numberedList"), bar.list === "ordered_list" ? liftListItem(N.list_item) : wrapInList(N.ordered_list), bar.list === "ordered_list"),
      h("span", { className: "bk-sep" }),
      btn("asterisk", t("doc.sceneBreak"), insertBlock(N.scene_break)),
      btn("file-break", t("doc.pageBreak"), insertBlock(N.page_break)),
      btn("superscript", t("doc.insertFootnote"), insertFootnote),
      h("button", {
        type: "button", className: "bk-tool", title: t("doc.image"),
        onMouseDown: (e) => { e.preventDefault(); fileRef.current?.click(); },
      }, h("i", { className: "bi bi-image" })),
      h("input", {
        ref: fileRef, type: "file", accept: "image/*", style: "display: none",
        onChange: (e) => {
          const files = Array.from(e.target.files ?? []);
          e.target.value = "";
          if (files.length) viewRef.current?.insertImages(files);
        },
      }),
      h("span", { className: "bk-sep" }),
      btn("arrow-counterclockwise", t("doc.undo"), undo, false, !bar.undo),
      btn("arrow-clockwise", t("doc.redo"), redo, false, !bar.redo),
      h("span", { className: "bk-sep" }),
      h("button", {
        type: "button", className: `bk-tool${find ? " is-active" : ""}`, title: t("doc.findReplace"),
        onMouseDown: (e) => { e.preventDefault(); if (find) closeFind(); else openFind(false); },
      }, h("i", { className: "bi bi-search" })),
      onPrint && h("button", {
        key: "print", type: "button", className: "bk-tool", title: t("doc.print"), onClick: () => onPrint(),
      }, h("i", { className: "bi bi-printer" })),
      h("span", { className: "bk-spacer" }),
      spellOn && spellErrors !== null && h("button", {
        type: "button",
        className: `bk-spell-count${spellErrors ? " has-errors" : ""}`,
        title: spellErrors ? t("doc.nextError") : t("doc.noErrors"),
        onMouseDown: run(nextMisspelled),
      }, spellErrors ? t("doc.errors", { count: spellErrors }) : t("doc.spellingOk")),
      h("span", { className: "bk-words", title: t("doc.wordsTitle") }, t("doc.words", { count: wordCount, n: formatNumber(wordCount) })),
      zoom !== 1 && h("button", {
        type: "button", className: "bk-tool bk-zoom", title: t("doc.zoomReset"), onClick: () => changeZoom(1),
      }, `${formatNumber(Math.round(zoom * 100))}%`),
      h("button", {
        type: "button", className: `bk-tool${spellOn ? " is-active" : ""}`,
        title: spellOn ? t("doc.spellOn") : t("doc.spellOff"),
        onClick: toggleSpell,
      }, h("i", { className: "bi bi-spellcheck" })),
      h("button", {
        type: "button", className: "bk-tool", title: dark ? t("doc.lightPaper") : t("doc.darkPaper"),
        onClick: toggleDark,
      }, h("i", { className: `bi bi-${dark ? "sun" : "moon"}` })),
    ),
    h("div", { className: "bk-body" },
      h("div", { className: "bk-scroll", ref: scrollRef, onMouseDown: (e) => {
        // a click in the gray margin puts the cursor at the end, like a word processor
        if (e.target === e.currentTarget && viewRef.current) {
          e.preventDefault();
          const view = viewRef.current;
          view.dispatch(view.state.tr.setSelection(pmState.Selection.atEnd(view.state.doc)));
          view.focus();
        }
      } },
        h("div", { className: "bk-paper", style: { "--bk-font": `"${font}", Georgia, serif`, "--bk-zoom": zoom }, ref: mountRef }),
        bar.passageFrom != null && (noteEdit || bar.note) && h("div", { className: "bk-note-anchor", ref: noteRef, key: "note" },
          h(NoteBox, {
            key: noteEdit ? `edit-${bar.passageFrom}` : "view",
            note: bar.note ?? "",
            color: bar.passageColor,
            editing: noteEdit,
            onEdit: () => setNoteEdit(true),
            onSave: (text, { refocus }) => closeNote(setNote(text), refocus),
            onRemove: () => closeNote(setNote(null)),
            onCancel: () => closeNote(null),
          })),
      ),
      find && h(FindBar, {
        key: "find",
        info: findStatus,
        withReplace: find.withReplace,
        seed: find.seed,
        tick: find.tick,
        onSearch: (query, options) => runFind(setSearch(query, options)),
        onNext: (dir) => runFind(findNext(dir)),
        onReplace: (text) => runFind(replaceCurrent(text)),
        onReplaceAll: (text) => runFind(replaceAll(text, (n) => toast?.success(
          t("find.replaced", { count: n, n: formatNumber(n) })))),
        onClose: closeFind,
      }),
    ),
    h(SpellMenu, {
      at: menu,
      onPick: (suggestion) => replaceWord(menu, suggestion),
      onDone: refreshSpelling,
      onClose: () => setMenu(null),
      onError: (message) => toast?.error(message),
    }),
  );
}
