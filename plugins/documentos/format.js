// The book format: what a chapter can contain (the ProseMirror schema) and the
// Markdown it is saved as. One parser and one serializer, shared by the visual
// editor, the print page (PDF) and the .docx export — the backend gets the
// parsed documents as JSON, so every path reads Markdown the same way.
//
// The Markdown dialect (also documented for Claude Code in the book's CLAUDE.md):
//   # Title             chapter title (## and ### for sections)
//   *italic* **bold**
//   * * *               scene break
//   \newpage            page break
//   text[^1] … [^1]: note       footnotes (definitions at the end of the file)
//   ::: centro / ::: direita … :::   centered / right-aligned paragraphs
//   ![caption](../imagens/x.png)    image (path relative to the chapter file)
//   [passage]{.amarelo}              highlighter (amarelo, verde, rosa, azul): the
//                                    author's marks for review — never printed
//   [passage]{.amarelo nota="…"}     a highlighted passage with the author's comment
//                                    (one line; \" \\ \[ \] inside are escaped)
//   [passage]{fonte="Caveat"}        a passage in another font (a letter, a character's
//                                    handwriting) — printed
//   > quote, - lists, 1. lists, a line ending in \  (line break)
//   | a | b |  / |---|:---:| / | 1 | 2 |      tables (GFM: the first row is the header; a
//                                    cell holds one line of text — \| for a pipe)
//   - [ ] to do / - [x] done         task lists: the page shows the brackets as text
//   --- … --- on the first lines     the file's header (YAML, for other programs): kept as it
//                                    is written, not shown on the page

import {
  model, markdown, markdownit, markdownitFootnote, markdownitContainer, tables,
} from "./assets/prosemirror/prosemirror.js";

const { Schema, Fragment, Slice } = model;
const { MarkdownParser, MarkdownSerializer } = markdown;
const { tableNodes, TableMap } = tables;

const CELL_ALIGNS = ["left", "center", "right"];

export const ALIGN_NAMES = { center: "centro", right: "direita" };

// Names in a table cell (TB_X.COLUNA, a/b, chave=valor) are one long word to the browser:
// where one may wrap — after _ / = and a . before a letter (the editor and the book's PDF).
export const NAME_BREAKS = /[_/=]|\.(?=\p{L})/gu;

// The highlighter's colors, as written in the Markdown: [trecho]{.amarelo}, and with a
// comment: [trecho]{.amarelo nota="rever o nome"}.
export const HIGHLIGHTS = ["amarelo", "verde", "rosa", "azul"];
const HIGHLIGHT_END = new RegExp(`^\\{\\.(${HIGHLIGHTS.join("|")})(?:[ \\t]+nota="((?:[^"\\\\\\n]|\\\\.)*)")?\\}`);
// A passage's font: [trecho]{fonte="Gloria Hallelujah"} — any name without quotes or braces.
const FONT_END = /^\{fonte="([^"{}\n]+)"\}/;

// A comment as written inside nota="…": one line, its quotes, backslashes and brackets
// escaped (the brackets so a passage's [ ] never get counted in one).
export function noteText(note) {
  return String(note ?? "").replace(/\s+/g, " ").trim();
}
const escapeNote = (note) => noteText(note).replace(/[\\"[\]]/g, "\\$&");
const unescapeNote = (text) => text.replace(/\\(.)/g, "$1");

// markdown-it: [text]{.color} and [text]{fonte="Name"} — Pandoc-style spans; only the
// highlighter's classes and the font. Built like markdown-it's own link rule, so the text
// inside is parsed as usual (and a span inside a span too).
function spans(md) {
  md.inline.ruler.before("link", "spans", (state, silent) => {
    const start = state.pos;
    if (state.src.charCodeAt(start) !== 0x5b /* [ */ || state.src.charCodeAt(start + 1) === 0x5e /* ^ */) return false;
    const labelEnd = state.md.helpers.parseLinkLabel(state, start, false);
    if (labelEnd < 0) return false;
    const after = state.src.slice(labelEnd + 1);
    const color = HIGHLIGHT_END.exec(after);
    const font = color ? null : FONT_END.exec(after);
    if (!color && !font) return false;
    if (!silent) {
      const [type, tag, attr, value] = color ? ["highlight", "mark", "color", color[1]] : ["font", "span", "name", font[1].trim()];
      const max = state.posMax;
      const open = state.push(`${type}_open`, tag, 1);
      open.attrSet(attr, value);
      if (color?.[2]) open.attrSet("note", unescapeNote(color[2]));
      state.pos = start + 1;
      state.posMax = labelEnd;
      state.md.inline.tokenize(state);
      state.posMax = max;
      state.push(`${type}_close`, tag, -1);
    }
    state.pos = labelEnd + 1 + (color ?? font)[0].length;
    return true;
  });
}

// The CSS font stack of a passage's font: the font, then the page's own (--bk-font).
export function fontStack(name) {
  return `"${String(name).replace(/["\\]/g, "")}", var(--bk-font, serif)`;
}

export const schema = new Schema({
  nodes: {
    doc: { content: "block+", attrs: { header: { default: "" } } }, // the file's lines before the text
    paragraph: {
      content: "inline*",
      group: "block",
      attrs: { align: { default: null } },
      parseDOM: [{
        tag: "p",
        getAttrs: (dom) => ({ align: ["center", "right"].includes(dom.style.textAlign) ? dom.style.textAlign : null }),
      }],
      toDOM: (node) => ["p", node.attrs.align ? { style: `text-align: ${node.attrs.align}` } : {}, 0],
    },
    heading: {
      attrs: { level: { default: 1 } },
      content: "inline*",
      group: "block",
      defining: true,
      parseDOM: [1, 2, 3, 4, 5, 6].map((level) => ({ tag: `h${level}`, attrs: { level: Math.min(level, 3) } })),
      toDOM: (node) => [`h${node.attrs.level}`, 0],
    },
    blockquote: {
      content: "block+",
      group: "block",
      defining: true,
      parseDOM: [{ tag: "blockquote" }],
      toDOM: () => ["blockquote", 0],
    },
    code_block: {
      content: "text*",
      marks: "",
      group: "block",
      code: true,
      defining: true,
      attrs: { params: { default: "" } },
      parseDOM: [{ tag: "pre", preserveWhitespace: "full" }],
      toDOM: () => ["pre", ["code", 0]],
    },
    bullet_list: {
      content: "list_item+",
      group: "block",
      attrs: { tight: { default: true } },
      parseDOM: [{ tag: "ul" }],
      toDOM: () => ["ul", 0],
    },
    ordered_list: {
      content: "list_item+",
      group: "block",
      attrs: { order: { default: 1 }, tight: { default: true } },
      parseDOM: [{ tag: "ol", getAttrs: (dom) => ({ order: dom.hasAttribute("start") ? +dom.getAttribute("start") : 1 }) }],
      toDOM: (node) => ["ol", node.attrs.order === 1 ? {} : { start: node.attrs.order }, 0],
    },
    list_item: {
      content: "paragraph block*",
      defining: true,
      parseDOM: [{ tag: "li" }],
      toDOM: () => ["li", 0],
    },
    scene_break: {
      group: "block",
      parseDOM: [{ tag: "hr" }],
      toDOM: () => ["hr"],
    },
    page_break: {
      group: "block",
      parseDOM: [{ tag: "div.bk-page-break" }],
      toDOM: () => ["div", { class: "bk-page-break" }],
    },
    // table, table_row, table_header, table_cell — a cell holds inline content, as in
    // Markdown; align is its column's (the delimiter row's :---:).
    ...tableNodes({
      tableGroup: "block",
      cellContent: "inline*",
      cellAttributes: {
        align: {
          default: null,
          getFromDOM: (dom) => (CELL_ALIGNS.includes(dom.style.textAlign) ? dom.style.textAlign : null),
          setDOMAttr: (value, attrs) => { if (value) attrs.style = `${attrs.style ?? ""}text-align: ${value};`; },
        },
      },
    }),
    text: { group: "inline" },
    image: {
      inline: true,
      group: "inline",
      draggable: true,
      attrs: { src: {}, alt: { default: "" }, title: { default: null } },
      parseDOM: [{
        tag: "img[src]",
        getAttrs: (dom) => ({
          src: dom.getAttribute("data-src") || dom.getAttribute("src"),
          alt: dom.getAttribute("alt") || "",
          title: dom.getAttribute("title"),
        }),
      }],
      toDOM: (node) => ["img", { src: node.attrs.src, "data-src": node.attrs.src, alt: node.attrs.alt, title: node.attrs.title }],
    },
    hard_break: {
      inline: true,
      group: "inline",
      selectable: false,
      parseDOM: [{ tag: "br" }],
      toDOM: () => ["br"],
    },
    // A footnote lives where it is referenced; its text is the node's content.
    footnote: {
      inline: true,
      group: "inline",
      atom: true,
      content: "(text | hard_break)*",
      parseDOM: [{ tag: "span.bk-footnote" }],
      toDOM: () => ["span", { class: "bk-footnote" }, 0],
    },
  },
  marks: {
    // A highlighter pen: one color at a time; typing after it doesn't extend it.
    // First, so it wraps the other marks: [one **two** three]{.verde}. note: the author's
    // comment on the passage (null: none) — two passages with different ones stay two.
    highlight: {
      attrs: { color: { default: "amarelo" }, note: { default: null } },
      inclusive: false,
      parseDOM: [{
        tag: "mark",
        getAttrs: (dom) => ({
          color: HIGHLIGHTS.includes(dom.dataset.cor) ? dom.dataset.cor : "amarelo",
          note: noteText(dom.dataset.nota) || null,
        }),
      }],
      toDOM: (mark) => ["mark", {
        class: `bk-hl bk-hl-${mark.attrs.color}${mark.attrs.note ? " has-note" : ""}`,
        "data-cor": mark.attrs.color,
        "data-nota": mark.attrs.note,
        title: mark.attrs.note,
      }, 0],
    },
    // A passage in another font: one at a time; typing at its end goes on in it, as in a
    // word processor. Only its own spans are read back — pasted pages set font-family on
    // everything.
    font: {
      attrs: { name: {} },
      parseDOM: [{ tag: "span[data-fonte]", getAttrs: (dom) => (dom.dataset.fonte ? { name: dom.dataset.fonte } : false) }],
      toDOM: (mark) => ["span", { class: "bk-font", "data-fonte": mark.attrs.name, style: `font-family: ${fontStack(mark.attrs.name)}` }, 0],
    },
    em: {
      parseDOM: [{ tag: "i" }, { tag: "em" }, { style: "font-style=italic" }, { style: "font-style=normal", clearMark: (m) => m.type.name === "em" }],
      toDOM: () => ["em", 0],
    },
    strong: {
      parseDOM: [
        { tag: "strong" },
        // Google Docs wraps everything in <b style="font-weight: normal">.
        { tag: "b", getAttrs: (node) => node.style.fontWeight !== "normal" && null },
        { style: "font-weight=400", clearMark: (m) => m.type.name === "strong" },
        { style: "font-weight", getAttrs: (value) => /^(bold(er)?|[5-9]\d{2,})$/.test(value) && null },
      ],
      toDOM: () => ["strong", 0],
    },
    link: {
      attrs: { href: {}, title: { default: null } },
      inclusive: false,
      parseDOM: [{ tag: "a[href]", getAttrs: (dom) => ({ href: dom.getAttribute("href"), title: dom.getAttribute("title") }) }],
      toDOM: (node) => ["a", { href: node.attrs.href, title: node.attrs.title }, 0],
    },
    code: {
      parseDOM: [{ tag: "code" }],
      toDOM: () => ["code", 0],
    },
  },
});

// --- Markdown → document --------------------------------------------------------------

const md = markdownit("commonmark", { html: false })
  .enable("table")
  .use(spans)
  .use(markdownitFootnote)
  .use(markdownitContainer, "centro")
  .use(markdownitContainer, "direita");

let alignStack = [];   // ::: centro / ::: direita currently open
let footnotes = null;  // footnote id → inline tokens of its text (per parse)
let sourceBlocks = null; // a file's parse: where each of its blocks is in the text (parseMarkdown)

// markdown-it's footnote plugin moves the definitions to a block at the end;
// pull them out (the reference handler inlines them) and turn `\newpage`
// paragraphs into page breaks.
const tokenizer = {
  parse(src, env) {
    const tokens = md.parse(src, env);
    const PageBreak = tokens[0]?.constructor;
    footnotes = new Map();
    const out = [];
    for (let i = 0; i < tokens.length; i++) {
      const t = tokens[i];
      // a block of the file's own (not one inside a list or a quote): where it is in the text
      if (sourceBlocks && t.level === 0 && t.nesting >= 0 && t.map && t.type !== "footnote_block_open") {
        const mark = new PageBreak("source_mark", "", 0);
        mark.meta = { start: t.map[0], end: t.map[1] };
        out.push(mark);
      }
      if (t.type === "footnote_block_open") {
        let id = null;
        for (i++; i < tokens.length && tokens[i].type !== "footnote_block_close"; i++) {
          const u = tokens[i];
          if (u.type === "footnote_open") { id = u.meta.id; footnotes.set(id, []); }
          else if (u.type === "inline" && id !== null) footnotes.get(id).push(u);
        }
        continue;
      }
      if (t.type === "paragraph_open" && tokens[i + 1]?.type === "inline"
          && tokens[i + 1].content.trim() === "\\newpage" && tokens[i + 2]?.type === "paragraph_close") {
        out.push(new PageBreak("page_break", "", 0));
        i += 2;
        continue;
      }
      out.push(t);
    }
    return out;
  },
};

// markdown-it writes a column's alignment as style="text-align:center" on each cell.
function cellAlign(tok) {
  const align = /text-align:\s*(\w+)/.exec(tok.attrGet("style") ?? "")?.[1];
  return { align: CELL_ALIGNS.includes(align) ? align : null };
}

function listIsTight(tokens, i) {
  while (++i < tokens.length) if (tokens[i].type !== "list_item_open") return tokens[i].hidden;
  return false;
}

export const parser = new MarkdownParser(schema, tokenizer, {
  blockquote: { block: "blockquote" },
  paragraph: { block: "paragraph", getAttrs: () => ({ align: alignStack[alignStack.length - 1] ?? null }) },
  list_item: { block: "list_item" },
  bullet_list: { block: "bullet_list", getAttrs: (_, tokens, i) => ({ tight: listIsTight(tokens, i) }) },
  ordered_list: {
    block: "ordered_list",
    getAttrs: (tok, tokens, i) => ({ order: +tok.attrGet("start") || 1, tight: listIsTight(tokens, i) }),
  },
  heading: { block: "heading", getAttrs: (tok) => ({ level: Math.min(3, +tok.tag.slice(1)) }) },
  code_block: { block: "code_block", noCloseToken: true },
  fence: { block: "code_block", getAttrs: (tok) => ({ params: tok.info || "" }), noCloseToken: true },
  hr: { node: "scene_break" },
  page_break: { node: "page_break" },
  image: {
    node: "image",
    getAttrs: (tok) => ({
      src: tok.attrGet("src"),
      title: tok.attrGet("title") || null,
      alt: (tok.children ?? []).map((c) => c.content).join(""),
    }),
  },
  table: { block: "table" },
  thead: { ignore: true },
  tbody: { ignore: true },
  tr: { block: "table_row" },
  th: { block: "table_header", getAttrs: cellAlign },
  td: { block: "table_cell", getAttrs: cellAlign },
  hardbreak: { node: "hard_break" },
  em: { mark: "em" },
  strong: { mark: "strong" },
  link: { mark: "link", getAttrs: (tok) => ({ href: tok.attrGet("href"), title: tok.attrGet("title") || null }) },
  code_inline: { mark: "code", noCloseToken: true },
  highlight: { mark: "highlight", getAttrs: (tok) => ({ color: tok.attrGet("color"), note: noteText(tok.attrGet("note")) || null }) },
  font: { mark: "font", getAttrs: (tok) => ({ name: tok.attrGet("name") }) },
});

for (const [name, align] of [["centro", "center"], ["direita", "right"]]) {
  parser.tokenHandlers[`container_${name}_open`] = () => alignStack.push(align);
  parser.tokenHandlers[`container_${name}_close`] = () => alignStack.pop();
}
// the block that starts here: from which of the document's nodes, and its lines in the text
parser.tokenHandlers.source_mark = (state, tok) => {
  sourceBlocks?.push({ at: state.stack[0].content.length, start: tok.meta.start, end: tok.meta.end });
};
parser.tokenHandlers.footnote_ref = (state, tok) => {
  state.openNode(schema.nodes.footnote, null);
  (footnotes?.get(tok.meta.id) ?? []).forEach((inline, k) => {
    if (k) state.addNode(schema.nodes.hard_break);
    state.parseTokens(inline.children.filter((c) => c.type !== "footnote_anchor"));
  });
  state.closeNode();
};

function parseText(text) {
  alignStack = [];
  try {
    return parser.parse(text);
  } finally {
    alignStack = [];
    footnotes = null;
  }
}

// A file's header: YAML between --- lines, from its first line. Two scene breaks may open a
// text just the same, so what is between them has to be "key: value" lines from the first,
// with their lists, comments and indented lines. → [header, text], the header with the blank
// lines after it, as it is written ("" when there is none).
const HEADER_KEY = /^("[^"]*"|'[^']*'|[^\s"'#:[\]{}-][^:]*):(\s|$)/;
const HEADER_REST = /^(\s|#|-\s|[\]}]|-?$)/;

function splitHeader(text) {
  const lines = text.split("\n");
  let end = /^\uFEFF?---\s*$/.test(lines[0]) ? lines.findIndex((line, i) => i && /^(---|\.\.\.)\s*$/.test(line)) : -1;
  if (end < 0) return ["", text];
  const inside = lines.slice(1, end);
  if (inside.length && !HEADER_KEY.test(inside.find((line) => !line.startsWith("#")) ?? "")) return ["", text];
  if (!inside.every((line) => HEADER_KEY.test(line) || HEADER_REST.test(line))) return ["", text];
  while (lines[end + 1]?.trim() === "") end++;
  const rest = lines.slice(end + 1);
  return [lines.slice(0, end + 1).join("\n") + (rest.length ? "\n" : ""), rest.join("\n")];
}

// A file's document → its text and where each block of it is (serializeMarkdown keeps what
// wasn't changed as it was written).
const SOURCES = new WeakMap();

// A whole file; a piece of text (a paste) goes through parseText, where --- is a scene break.
export function parseMarkdown(file) {
  const [header, text] = splitHeader(file ?? "");
  sourceBlocks = [];
  let doc, blocks;
  try {
    doc = parseText(text);
    blocks = sourceBlocks;
  } finally {
    sourceBlocks = null;
  }
  doc = header ? schema.nodes.doc.create({ header }, doc.content) : doc;
  SOURCES.set(doc, { file: file ?? "", text, blocks });
  return doc;
}

// --- document → Markdown --------------------------------------------------------------

let noteNumbers = null; // footnote node → its number in the file being serialized

const nodes = {
  blockquote(state, node) {
    state.wrapBlock("> ", null, node, () => state.renderContent(node));
  },
  code_block(state, node) {
    const backticks = node.textContent.match(/`{3,}/gm);
    const fence = backticks ? `${backticks.sort().slice(-1)[0]}\`` : "```";
    state.write(`${fence}${node.attrs.params || ""}\n`);
    state.text(node.textContent, false);
    state.write("\n");
    state.write(fence);
    state.closeBlock(node);
  },
  heading(state, node) {
    state.write(`${state.repeat("#", node.attrs.level)} `);
    state.renderInline(node, false);
    state.closeBlock(node);
  },
  scene_break(state, node) {
    state.write("* * *");
    state.closeBlock(node);
  },
  page_break(state, node) {
    state.write("\\newpage");
    state.closeBlock(node);
  },
  bullet_list(state, node) {
    state.renderList(node, "  ", () => "- ");
  },
  ordered_list(state, node) {
    const start = node.attrs.order || 1;
    const maxW = String(start + node.childCount - 1).length;
    const space = state.repeat(" ", maxW + 2);
    state.renderList(node, space, (i) => {
      const n = String(start + i);
      return `${state.repeat(" ", maxW - n.length)}${n}. `;
    });
  },
  list_item(state, node) {
    state.renderContent(node);
  },
  // Consecutive paragraphs with the same alignment share one ::: block.
  paragraph(state, node, parent, index) {
    const align = node.attrs.align;
    const same = (other) => other && other.type === node.type && other.attrs.align === align;
    if (align && !same(index > 0 ? parent.child(index - 1) : null)) {
      state.write(`::: ${ALIGN_NAMES[align]}`);
      state.ensureNewLine();
    }
    state.mayBeTask = !align && index === 0 && parent.type === schema.nodes.list_item;
    state.renderInline(node);
    state.mayBeTask = false;
    if (align && !same(index + 1 < parent.childCount ? parent.child(index + 1) : null)) {
      state.ensureNewLine();
      state.write(":::");
    }
    state.closeBlock(node);
  },
  image(state, node) {
    const title = node.attrs.title ? ` "${node.attrs.title.replace(/"/g, '\\"')}"` : "";
    state.write(`![${state.esc(node.attrs.alt || "")}](${node.attrs.src.replace(/[()\s]/g, "\\$&")}${title})`);
  },
  hard_break(state, node, parent, index) {
    for (let i = index + 1; i < parent.childCount; i++) {
      if (parent.child(i).type !== node.type) {
        state.write("\\\n");
        return;
      }
    }
  },
  // "~" means nothing in this dialect (no strikethrough), so it stays as written — but
  // escaped where "~~~" starts a line (a paragraph, a list item, a quote, the line after
  // a hard break): that would open a code fence. The line after a hard break is a start
  // too for "- ", "#", "1. " — the serializer only knows the block's first node.
  // The [ ] or [x] that begins a list item is a task's: escaped, it would stop being one.
  text(state, node, parent, index) {
    const escape = !state.inAutolink;
    let text = node.text;
    const box = state.mayBeTask && index === 0 && !node.marks.length
      && (parent.childCount === 1 ? /^\[[ xX]\](?=\s|$)/ : /^\[[ xX]\](?=\s)/).exec(text)?.[0];
    if (box) {
      state.text(box, false);
      text = text.slice(box.length);
    }
    state.atBlockStart ||= state.atBlank();
    for (const piece of text.split(/(~+)/)) {
      if (!piece) continue;
      const fence = piece[0] === "~" && piece.length >= 3 && state.atBlockStart;
      state.text(piece, escape && (piece[0] !== "~" || fence));
      state.atBlockStart = false;
    }
  },
  footnote(state, node) {
    state.write(`[^${noteNumbers?.get(node) ?? "?"}]`);
  },
  // GFM, compact, as people (and Claude) write it: | a | b | over |---|:---:|. The first
  // row is the header; a merged cell (pasted from a web page) leaves the rest of its
  // span empty — Markdown has no merging.
  table(state, node) {
    const map = TableMap.get(node);
    const seen = new Set();
    const rows = [];
    for (let r = 0; r < map.height; r++) {
      const row = [];
      for (let c = 0; c < map.width; c++) {
        const pos = map.map[r * map.width + c];
        const cell = node.nodeAt(pos);
        row.push(seen.has(pos) || !cell?.type.spec.tableRole?.includes("cell") ? "" : cellMarkdown(cell));
        seen.add(pos);
      }
      rows.push(row);
    }
    const aligns = Array.from({ length: map.width }, (_, c) => node.nodeAt(map.map[c])?.attrs.align);
    const line = (cells) => `|${cells.map((cell) => (cell ? ` ${cell} ` : " ")).join("|")}|`;
    const rule = aligns.map((a) => `${a === "left" || a === "center" ? ":" : ""}---${a === "right" || a === "center" ? ":" : ""}`);
    [line(rows[0] ?? []), `|${rule.join("|")}|`, ...rows.slice(1).map(line)].forEach((text, i) => {
      if (i) state.ensureNewLine();
      state.write(text);
    });
    state.closeBlock(node);
  },
};

// A cell's text as Markdown on one line: a line break becomes a space and a pipe is
// escaped (\| — markdown-it takes the backslash off before reading the cell, so code
// spans keep theirs too). The leading "x" keeps a "-" or "1." at the start from being
// escaped as if it began a line.
function cellMarkdown(cell) {
  if (!cell) return "";
  const inline = [schema.text("x")];
  cell.forEach((child) => inline.push(child.type === schema.nodes.hard_break ? schema.text(" ") : child));
  const text = serializer.serialize(schema.nodes.doc.create(null, schema.nodes.paragraph.create(null, inline)));
  return text.slice(1).replace(/\s*\n\s*/g, " ").replace(/\|/g, "\\|").trim();
}

const marks = {
  em: { open: "*", close: "*", mixable: true, expelEnclosingWhitespace: true },
  strong: { open: "**", close: "**", mixable: true, expelEnclosingWhitespace: true },
  link: {
    open: "[",
    close: (state, mark) => `](${mark.attrs.href.replace(/[()"]/g, "\\$&")}${mark.attrs.title ? ` "${mark.attrs.title.replace(/"/g, '\\"')}"` : ""})`,
    mixable: true,
  },
  code: {
    open: (_s, _m, parent, index) => backticksFor(parent.child(index), -1),
    close: (_s, _m, parent, index) => backticksFor(parent.child(index - 1), 1),
    escape: false,
  },
  highlight: {
    open: "[",
    close: (_state, mark) => `]{.${mark.attrs.color}${noteText(mark.attrs.note) ? ` nota="${escapeNote(mark.attrs.note)}"` : ""}}`,
    mixable: true,
    expelEnclosingWhitespace: true,
  },
  font: {
    open: "[",
    close: (_state, mark) => `]{fonte="${mark.attrs.name}"}`,
    mixable: true,
    expelEnclosingWhitespace: true,
  },
};

function backticksFor(node, side) {
  const ticks = /`+/g;
  let m;
  let len = 0;
  if (node.isText) while ((m = ticks.exec(node.text))) len = Math.max(len, m[0].length);
  let result = len > 0 && side > 0 ? " `" : "`";
  for (let i = 0; i < len; i++) result += "`";
  if (len > 0 && side < 0) result += " ";
  return result;
}

export const serializer = new MarkdownSerializer(nodes, marks);

// `doc` as Markdown. With `base` — the document parseMarkdown made of the file — what the
// person didn't change goes back as it was written: a list with * stays with *, a paragraph
// broken in lines stays broken, a reference link stays a reference; only the blocks changed are
// written anew. (A change that touches a footnote writes the whole file: the notes are
// numbered again together.)
export function serializeMarkdown(doc, base = null) {
  const kept = base && keepingSource(doc, base);
  return kept ?? serializeWhole(doc);
}

function hasFootnote(nodes) {
  return nodes.some((node) => {
    let found = node.type === schema.nodes.footnote;
    if (!found) node.descendants((n) => { if (n.type === schema.nodes.footnote) found = true; return !found; });
    return found;
  });
}

function keepingSource(doc, base) {
  const source = SOURCES.get(base);
  if (!source || doc.attrs.header !== base.attrs.header) return null;
  const was = [], now = [];
  base.content.forEach((node) => was.push(node));
  doc.content.forEach((node) => now.push(node));
  const { blocks } = source;
  if (!blocks.length || blocks[0].at !== 0) return was.length || now.length ? null : source.file;
  // the base's nodes that are still there, in order: ProseMirror keeps the very node objects a
  // change didn't touch (an equal one is taken too, after the last match)
  const where = new Map();
  was.forEach((node, i) => where.set(node, [...(where.get(node) ?? []), i]));
  const matched = new Map(); // base index → new index
  let last = -1;
  now.forEach((node, j) => {
    const i = (where.get(node) ?? []).find((k) => k > last)
      ?? (last + 1 < was.length && was[last + 1].eq(node) ? last + 1 : undefined);
    if (i !== undefined) { matched.set(i, j); last = i; }
  });
  // a block of the file is kept when all its nodes are, side by side and in order
  const ends = blocks.map((b, k) => (k + 1 < blocks.length ? blocks[k + 1].at : was.length));
  const intact = blocks.map((b, k) => {
    if (ends[k] <= b.at) return false;
    const first = matched.get(b.at);
    if (first === undefined) return false;
    for (let i = b.at; i < ends[k]; i++) if (matched.get(i) !== first + (i - b.at)) return false;
    return true;
  });
  const keptAt = new Map(); // new index of a kept block's first node → the block
  blocks.forEach((b, k) => { if (intact[k]) keptAt.set(matched.get(b.at), k); });
  const changed = was.filter((_, i) => !blocks.some((b, k) => intact[k] && i >= b.at && i < ends[k]));
  const written = now.filter((_, j) => ![...keptAt].some(([at, k]) => j >= at && j < at + ends[k] - blocks[k].at));
  if (hasFootnote(changed) || hasFootnote(written)) return null;
  if (!changed.length && !written.length) return source.file; // undone back to the file: as it was

  const lines = source.text.split("\n");
  // what is between blocks and isn't one (reference definitions, notes' text), as written
  const gap = (from, to) => lines.slice(from, to).join("\n").replace(/^(\s*\n)+/, "").replace(/\s+$/, "");
  const parts = [];
  const lead = gap(0, blocks[0].start);
  if (lead) parts.push(lead);
  const after = (k) => gap(blocks[k].end, k + 1 < blocks.length ? blocks[k + 1].start : lines.length);
  let run = []; // new nodes, written anew
  const flush = () => {
    if (run.length) parts.push(serializer.serialize(schema.nodes.doc.create(null, run), { tightLists: false }).trim());
    run = [];
  };
  for (let j = 0; j < now.length;) {
    const k = keptAt.get(j);
    if (k === undefined) { run.push(now[j]); j++; continue; }
    flush();
    // the kept block, and the ones right after it in the file that are kept next to it too, as
    // written — with the lines between them
    let to = k;
    while (to + 1 < blocks.length && intact[to + 1] && keptAt.get(j + ends[to] - blocks[k].at) === to + 1) to++;
    parts.push(lines.slice(blocks[k].start, blocks[to].end).join("\n").replace(/\s+$/, ""), after(to));
    j += ends[to] - blocks[k].at;
  }
  flush();
  // what was after a block that changed or went (a reference link's definition, a note's): at the
  // end, so that what still points at it finds it
  parts.push(...blocks.map((_, k) => (intact[k] ? "" : after(k))));
  const text = parts.filter(Boolean).join("\n\n");
  const { header } = doc.attrs;
  return `${header}${header && !header.endsWith("\n") ? "\n" : ""}${text || !header ? `${text}\n` : ""}`;
}

function serializeWhole(doc) {
  const notes = [];
  noteNumbers = new Map();
  doc.descendants((node) => {
    if (node.type === schema.nodes.footnote && !noteNumbers.has(node)) {
      notes.push(node);
      noteNumbers.set(node, notes.length);
    }
  });
  try {
    let out = serializer.serialize(doc, { tightLists: false });
    if (notes.length) {
      const defs = notes.map((note, i) => {
        const text = serializer.serialize(schema.nodes.doc.create(null, schema.nodes.paragraph.create(null, note.content)));
        return `[^${i + 1}]: ${text.trim()}`;
      });
      out = `${out.trimEnd()}\n\n${defs.join("\n\n")}`;
    }
    const { header } = doc.attrs;
    const text = out.trimEnd();
    return `${header}${header && !header.endsWith("\n") ? "\n" : ""}${text || !header ? `${text}\n` : ""}`;
  } finally {
    noteNumbers = null;
  }
}

// Markdown pasted as plain text (Claude's answers, a .md file) arrives formatted.
export function markdownSlice(text) {
  const doc = parseText(text);
  return new Slice(Fragment.from(doc.content), 1, 1);
}

// --- small helpers shared by the editor and the book panel ----------------------------

export { countWords, markdownWords } from "/components/common/words.js";

// "capitulos/03-x.md" + "../imagens/a.png" → "imagens/a.png" (workspace-relative).
export function resolveRelative(fromFile, src) {
  if (/^([a-z]+:|\/)/i.test(src)) return null;
  const parts = fromFile.split("/").slice(0, -1);
  for (const part of src.split("/")) {
    if (part === "..") parts.pop();
    else if (part && part !== ".") parts.push(part);
  }
  return parts.join("/");
}

export function assetUrl(fromFile, src) {
  if (/^(https?:|data:)/i.test(src)) return src;
  const path = resolveRelative(fromFile, src);
  return path === null ? src : `/api/plugins/documentos/asset?path=${encodeURIComponent(path)}`;
}
