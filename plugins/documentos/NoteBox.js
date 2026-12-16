// The comment on a highlighted passage ([trecho]{.amarelo nota="…"}): a card under the
// passage while the cursor is in it, and the box to write it (Ctrl+Alt+M). In the app's
// colors, like the find box — it's about the text, not part of it. DocEditor places it.

import { h, useEffect, useRef, useState, useI18n } from "/dist/fluxaway.js";

// note: the passage's comment ("" when it has none); color: the passage's pen.
// editing: the box is open to write — DocEditor remounts it (key) between the two modes.
// onSave(text, { refocus }): refocus false when the box closed because the focus left it.
export function NoteBox({ note, color, editing, onEdit, onSave, onRemove, onCancel }) {
  const { t } = useI18n();
  const [draft, setDraft] = useState(note);
  const fieldRef = useRef(null);
  const doneRef = useRef(false); // saved or cancelled: the blur that follows changes nothing

  useEffect(() => {
    if (!editing) return;
    const focus = () => {
      const el = fieldRef.current;
      if (!el) return;
      el.focus();
      el.setSelectionRange(el.value.length, el.value.length);
    };
    focus();
    setTimeout(focus, 0); // in case the box wasn't in the page yet
  }, []);

  const finish = (save, refocus = true) => {
    if (doneRef.current) return;
    doneRef.current = true;
    if (save) onSave(draft, { refocus });
    else onCancel();
  };

  const keep = (e) => e.preventDefault(); // a click on the box's buttons keeps the focus in it

  if (!editing) {
    return h("div", { className: `bk-note is-${color}`, role: "note" },
      h("button", { type: "button", className: "bk-note-text", title: t("doc.note.edit"), onClick: onEdit },
        h("i", { className: "bi bi-chat-square-text" }),
        h("span", null, note)));
  }

  return h("div", { className: `bk-note is-${color} is-editing` },
    h("div", { className: "bk-note-head" },
      h("i", { className: "bi bi-chat-square-text" }),
      h("span", null, t("doc.note.title"))),
    h("textarea", {
      ref: fieldRef,
      className: "bk-note-field",
      rows: 3,
      value: draft,
      placeholder: t("doc.note.placeholder"),
      ariaLabel: t("doc.note.title"),
      onInput: (e) => setDraft(e.target.value),
      onKeyDown: (e) => {
        if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); finish(true); }
        else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); finish(false); }
      },
      // clicking elsewhere keeps what was written; switching windows doesn't close it
      onBlur: () => { if (document.hasFocus()) finish(true, false); },
    }),
    h("div", { className: "bk-note-actions" },
      note && h("button", {
        key: "remove", type: "button", className: "bk-note-button is-danger", title: t("doc.note.removeTitle"),
        onMouseDown: keep,
        onClick: () => { doneRef.current = true; onRemove(); },
      }, h("i", { className: "bi bi-trash" }), t("doc.note.remove")),
      h("span", { key: "gap", className: "bk-note-gap" }),
      h("button", {
        key: "cancel", type: "button", className: "bk-note-button", title: t("doc.note.cancelTitle"),
        onMouseDown: keep, onClick: () => finish(false),
      }, t("doc.note.cancel")),
      h("button", {
        key: "save", type: "button", className: "bk-note-button is-primary", title: t("doc.note.saveTitle"),
        onMouseDown: keep, onClick: () => finish(true),
      }, t("doc.note.save")),
    ),
  );
}
