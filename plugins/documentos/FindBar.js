// The find (and replace) box of the visual editor — Ctrl+F / Ctrl+H. It floats over
// the desk, top right, like the browser's; the searching itself is find.js.

import { h, useEffect, useRef, useState, useI18n } from "/dist/fluxaway.js";

// Shared by every chapter: Ctrl+F in the next one starts from the same word.
const last = { query: "", replacement: "", caseSensitive: false, wholeWord: false };

function status({ total, current, capped }, query, t, formatNumber) {
  if (!query) return "";
  if (!total) return t("find.noResults");
  const n = `${formatNumber(total)}${capped ? "+" : ""}`;
  if (current >= 0) return t("find.position", { current: formatNumber(current + 1), total: n });
  return t("find.results", { count: total, n });
}

// seed: the text selected when Ctrl+F was pressed (searched instead of the last word);
// tick: changes on every Ctrl+F, to refocus the box.
export function FindBar({ info, withReplace, seed, tick, onSearch, onNext, onReplace, onReplaceAll, onClose }) {
  const { t, formatNumber } = useI18n();
  const [query, setQuery] = useState(() => seed || last.query);
  const [replacement, setReplacement] = useState(last.replacement);
  const [caseSensitive, setCaseSensitive] = useState(last.caseSensitive);
  const [wholeWord, setWholeWord] = useState(last.wholeWord);
  const [showReplace, setShowReplace] = useState(withReplace);
  const queryRef = useRef(null);
  const replaceRef = useRef(null);

  useEffect(() => {
    if (seed) setQuery(seed);
    if (withReplace) setShowReplace(true);
    const target = withReplace && (seed || queryRef.current?.value) ? replaceRef : queryRef;
    setTimeout(() => { target.current?.focus(); target.current?.select(); }, 0);
  }, [tick]);

  useEffect(() => {
    Object.assign(last, { query, caseSensitive, wholeWord });
    onSearch(query, { caseSensitive, wholeWord });
  }, [query, caseSensitive, wholeWord]);

  const keys = (onEnter) => (e) => {
    if (e.key === "Enter") { e.preventDefault(); onEnter(e); }
    else if (e.key === "Escape") { e.preventDefault(); onClose(); }
  };

  const tool = (icon, title, onPress, { active = false, disabled = false, label = null } = {}) => h("button", {
    type: "button",
    className: `bk-tool${active ? " is-active" : ""}`,
    title,
    disabled,
    tabIndex: -1, // the keyboard has Enter / Shift+Enter / Esc; Tab goes find → replace
    ariaPressed: active ? "true" : undefined,
    onMouseDown: (e) => e.preventDefault(), // keep the focus in the box
    onClick: onPress,
  }, icon ? h("i", { className: `bi bi-${icon}` }) : label);

  const text = status(info, query, t, formatNumber);
  return h("div", { className: "bk-find", role: "search", ariaLabel: t("find.label") },
    tool(showReplace ? "chevron-down" : "chevron-right", showReplace ? t("find.hideReplace") : t("find.showReplace"),
      () => setShowReplace((v) => !v)),
    h("div", { className: "bk-find-rows" },
      h("div", { className: "bk-find-row" },
        h("input", {
          ref: queryRef,
          className: "bk-find-input",
          type: "text",
          placeholder: t("find.label"),
          value: query,
          spellcheck: false,
          onInput: (e) => setQuery(e.target.value),
          onKeyDown: keys((e) => onNext(e.shiftKey ? -1 : 1)),
        }),
        tool(null, t("find.matchCase"), () => setCaseSensitive((v) => !v), { active: caseSensitive, label: "Aa" }),
        tool(null, t("find.wholeWord"), () => setWholeWord((v) => !v), { active: wholeWord, label: h("u", null, "ab") }),
        h("span", { className: `bk-find-count${query && !info.total ? " is-empty" : ""}`, ariaLive: "polite" }, text),
        tool("chevron-up", t("find.previous"), () => onNext(-1), { disabled: !info.total }),
        tool("chevron-down", t("find.next"), () => onNext(1), { disabled: !info.total }),
        tool("x-lg", t("find.close"), onClose),
      ),
      showReplace && h("div", { className: "bk-find-row", key: "replace" },
        h("input", {
          ref: replaceRef,
          className: "bk-find-input",
          type: "text",
          placeholder: t("find.replaceWith"),
          value: replacement,
          spellcheck: false,
          onInput: (e) => { setReplacement(e.target.value); last.replacement = e.target.value; },
          onKeyDown: keys(() => onReplace(replacement)),
        }),
        h("button", {
          type: "button", className: "bk-find-action", disabled: !info.total,
          title: t("find.replaceTitle"),
          onClick: () => onReplace(replacement),
        }, t("find.replace")),
        h("button", {
          type: "button", className: "bk-find-action", disabled: !info.total,
          title: t("find.replaceAllTitle"),
          onClick: () => { onReplaceAll(replacement); replaceRef.current?.focus(); }, // the button goes disabled
        }, t("find.replaceAll")),
      ),
    ),
  );
}
