// The toolbar's font list, as in a word processor: it shows the font under the cursor (the
// text's own, a passage's, or "—" for several) and opens a menu with the fonts the editor
// carries — embedded in the book's PDF — and the ones installed on this computer, each
// written in itself. Typing filters the list; Enter takes the first.

import { h, useEffect, useRef, useState, useI18n } from "/dist/fluxaway.js";
import { BUNDLED_FONTS } from "./fonts.js";
import { fontStack } from "./format.js";

let installed = null; // the system's fonts, asked once: GET /api/plugins/documentos/fonts

function loadInstalled() {
  installed ??= fetch("/api/plugins/documentos/fonts")
    .then((r) => (r.ok ? r.json() : { system: [] }))
    .then((d) => d.system ?? [])
    .catch(() => {
      installed = null; // ask again next time
      return [];
    });
  return installed;
}

export function FontPicker({ current, bodyFont, onPick }) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [system, setSystem] = useState(null); // null: still asking
  const rootRef = useRef(null);
  const inputRef = useRef(null);

  // Opening: the list (once), the search box focused; a click elsewhere or Esc closes.
  useEffect(() => {
    if (!open) return undefined;
    let alive = true;
    setQuery("");
    loadInstalled().then((list) => { if (alive) setSystem(list); });
    const focus = setTimeout(() => inputRef.current?.focus(), 0);
    const close = (e) => {
      if (e.type === "keydown" ? e.key === "Escape" : !rootRef.current?.contains(e.target)) setOpen(false);
    };
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", close);
    return () => {
      alive = false;
      clearTimeout(focus);
      document.removeEventListener("mousedown", close);
      document.removeEventListener("keydown", close);
    };
  }, [open]);

  const pick = (name) => {
    setOpen(false);
    onPick(name);
  };

  const q = query.trim().toLowerCase();
  const matches = (name) => !q || name.toLowerCase().includes(q);
  const bundled = BUNDLED_FONTS.filter(matches);
  const others = (system ?? []).filter((name) => matches(name) && !BUNDLED_FONTS.includes(name));
  const shown = current === null ? "—" : current || bodyFont;

  const item = (name, label = name) => h("button", {
    key: name ?? "",
    type: "button",
    role: "menuitemradio",
    ariaChecked: (name ?? "") === current ? "true" : "false",
    className: `bk-font-pick${(name ?? "") === current ? " is-current" : ""}`,
    style: { fontFamily: fontStack(name ?? bodyFont) },
    onMouseDown: (e) => {
      e.preventDefault();
      pick(name);
    },
  }, label);

  return h("span", { className: "bk-font-tool", ref: rootRef },
    h("button", {
      type: "button",
      className: `bk-font-button${open ? " is-active" : ""}`,
      title: t("doc.font.title"),
      ariaHaspopup: "menu",
      ariaExpanded: open ? "true" : "false",
      onMouseDown: (e) => {
        e.preventDefault();
        setOpen((o) => !o);
      },
    },
      h("span", { className: "bk-font-name", style: { fontFamily: fontStack(current || bodyFont) } }, shown),
      h("i", { className: "bi bi-chevron-down" })),
    open && h("div", { className: "bk-font-menu", role: "menu", key: "menu" },
      h("input", {
        ref: inputRef,
        className: "bk-font-search",
        type: "search",
        placeholder: t("doc.font.search"),
        value: query,
        onInput: (e) => setQuery(e.target.value),
        onKeyDown: (e) => {
          if (e.key !== "Enter") return;
          e.preventDefault();
          const first = bundled[0] ?? others[0];
          if (first) pick(first);
        },
      }),
      h("div", { className: "bk-font-list" },
        !q && item(null, t("doc.font.body", { name: bodyFont })),
        bundled.length > 0 && h("div", { className: "bk-font-group", key: "g-bundled" }, t("doc.font.bundled")),
        bundled.map((name) => item(name)),
        h("div", { className: "bk-font-group", key: "g-system" }, t("doc.font.system")),
        system === null
          ? h("div", { className: "bk-font-note", key: "loading" }, t("doc.font.loading"))
          : others.map((name) => item(name)),
        system !== null && q && bundled.length === 0 && others.length === 0
          && h("div", { className: "bk-font-note", key: "none" }, t("doc.font.none")),
      ),
    ),
  );
}
