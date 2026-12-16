// Spell checking in the visual editor: a ProseMirror plugin that underlines the words
// the dictionary doesn't know (common/spelling.js does the looking up). The scan itself
// is local: words already seen are never asked again.

import { state as pmState, view as pmView } from "./assets/prosemirror/prosemirror.js";
import { WORD, isWrong, lookUp } from "/components/common/spelling.js";

const { Plugin, PluginKey } = pmState;
const { Decoration, DecorationSet } = pmView;

export const spellKey = new PluginKey("spell");

// Every word of the document with its position. Per textblock, so a word with a mark
// inside it (pa**la**vra) stays one word; code, links and footnotes aren't checked.
function collect(doc) {
  const found = [];
  doc.descendants((block, blockPos) => {
    if (!block.isTextblock) return true;
    if (block.type.spec.code) return false;
    let text = "";
    const segments = []; // [start in text, doc position]
    block.forEach((child, offset) => {
      const pos = blockPos + 1 + offset;
      segments.push([text.length, pos]);
      const skip = !child.isText || child.marks.some((m) => m.type.name === "code" || m.type.name === "link");
      text += skip ? " ".repeat(child.isText ? child.text.length : 1) : child.text;
    });
    const toPos = (i) => {
      let k = segments.length - 1;
      while (k > 0 && segments[k][0] > i) k--;
      return segments[k][1] + (i - segments[k][0]);
    };
    for (const m of text.matchAll(WORD)) {
      if (m[0].length < 2) continue;
      found.push({ from: toPos(m.index), to: toPos(m.index + m[0].length - 1) + 1, word: m[0] });
    }
    return false;
  });
  return found;
}

// enabled(): whether to check now. onResult({ wrong: [{from, to, word}] | null }) —
// null when the book's language has no dictionary.
export function spellPlugin({ enabled, onResult }) {
  return new Plugin({
    key: spellKey,
    state: {
      init: () => ({ decos: DecorationSet.empty, wrong: [], refresh: 0 }),
      apply(tr, value) {
        const meta = tr.getMeta(spellKey);
        if (meta?.refresh) return { ...value, refresh: value.refresh + 1 };
        if (meta) return { ...value, ...meta };
        return tr.docChanged ? { ...value, decos: value.decos.map(tr.mapping, tr.doc) } : value;
      },
    },
    props: {
      decorations: (state) => spellKey.getState(state).decos,
    },
    view(view) {
      let timer = null;
      let seq = 0;
      let typing = false; // the word at the cursor is still being typed: not yet
      let alive = true;

      const clear = () => {
        if (spellKey.getState(view.state).wrong.length) {
          view.dispatch(view.state.tr.setMeta(spellKey, { decos: DecorationSet.empty, wrong: [] }));
        }
      };

      const run = async () => {
        const id = ++seq;
        if (!enabled()) { clear(); onResult?.({ wrong: [] }); return; }
        const checked = await lookUp(collect(view.state.doc).map((f) => f.word));
        if (id !== seq || !alive) return; // the text changed meanwhile: a newer run follows
        if (checked === false) { clear(); onResult?.({ wrong: null }); return; }
        if (checked === null) return; // the backend didn't answer: next change tries again
        const { doc, selection } = view.state;
        const head = selection.head;
        const wrong = collect(doc).filter((f) => isWrong(f.word) && !(typing && head >= f.from && head <= f.to));
        const decos = DecorationSet.create(doc, wrong.map((f) => Decoration.inline(
          f.from, f.to, { class: "bk-misspelled" }, { word: f.word })));
        view.dispatch(view.state.tr.setMeta(spellKey, { decos, wrong }).setMeta("addToHistory", false));
        onResult?.({ wrong });
      };
      const schedule = (ms) => { clearTimeout(timer); timer = setTimeout(run, ms); };
      schedule(30);

      return {
        update(v, prev) {
          if (spellKey.getState(v.state).refresh !== spellKey.getState(prev).refresh) schedule(0);
          else if (v.state.doc !== prev.doc) { typing = true; schedule(600); }
          else if (typing && !v.state.selection.eq(prev.selection)) { typing = false; schedule(150); }
        },
        destroy() { clearTimeout(timer); alive = false; },
      };
    },
  });
}

// The misspelled word at a document position, if any.
export function wordAt(state, pos) {
  const deco = spellKey.getState(state)?.decos.find(pos, pos)[0];
  return deco ? { from: deco.from, to: deco.to, word: deco.spec.word } : null;
}
