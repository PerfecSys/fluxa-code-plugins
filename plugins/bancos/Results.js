// Under a .sql file: which connection it runs on, the buttons (Ctrl+Enter runs the command
// under the cursor or the selection; Ctrl+Shift+Enter, the whole file), the transaction
// waiting for Commit/Rollback, and the results — a tab per command, rows in a grid that
// loads more as it scrolls, where cells are selected and copied as in a spreadsheet, and
// "CSV" saves the whole result in the project.

import { h, useRef, useState, useEffect, useI18n } from "/dist/fluxaway.js";
import { Button, Spinner } from "/dist/fluxaway-components.js";
import { FitMenu, menuLabel, menuIcon } from "/components/common/FitMenu.js";
import { state, api, connection, connectionOf, setConnectionOf, run, cancel, fetchMore, selectResult, endTransaction, connect, loadConnections } from "./state.js";
import { openConnectionDialog } from "./Dialogs.js";
import { options } from "./options.js";
import { printResult } from "./printing.js";
import { kindLabel } from "./kinds.js";

const NEW = "__nova__";
const ALL = { mode: "all", ar: 0, ac: 0, fr: 0, fc: 0 };

// The cells a selection covers — { r0, r1, c0, c1 } — or null. A selection is an anchor and
// a focus (ar/ac, fr/fc) of cells, rows, columns or all.
function bounds(sel, nrows, ncols) {
  if (!sel || !nrows || !ncols) return null;
  const span = (a, b) => [Math.min(a, b), Math.max(a, b)];
  const [r0, r1] = sel.mode === "cols" || sel.mode === "all" ? [0, nrows - 1] : span(sel.ar, sel.fr);
  const [c0, c1] = sel.mode === "rows" || sel.mode === "all" ? [0, ncols - 1] : span(sel.ac, sel.fc);
  return { r0, r1: Math.min(r1, nrows - 1), c0, c1: Math.min(c1, ncols - 1) };
}

// Cells for the clipboard: lines of tab-separated values — what Excel and Google Sheets
// paste into cells — with the column names first when asked.
function tsv(item, b, headers) {
  const field = (v) => {
    const text = v === null || v === undefined ? "" : String(v);
    return /[\t\r\n"]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
  };
  const lines = headers ? [item.columns.slice(b.c0, b.c1 + 1).map((c) => field(c.name)).join("\t")] : [];
  for (let r = b.r0; r <= b.r1; r++) lines.push(item.rows[r].slice(b.c0, b.c1 + 1).map(field).join("\t"));
  return lines.join("\r\n");
}

// Where a result's CSV goes, by default: beside its .sql (in the project folder when the .sql
// is one of .fluxa-code's, or .code-editor's in an older project), with the result's number when the file gave more than one.
function csvName(path, index, many) {
  const base = (/^\.(fluxa-code|code-editor)\//.test(path) ? path.split("/").pop() : path).replace(/\.sql$/i, "");
  return `${base}${many ? `-${index + 1}` : ""}.csv`;
}

// The whole result into a CSV in the project — the query runs again on the server, so it's
// every row, not just the ones read — then an offer to open it (Excel).
async function exportCsv(app, ref, item, name, formatNumber) {
  const path = await app.prompt(app.t("db.exportAsk"), name);
  if (!path) return;
  const { separator, decimalComma } = options().export;
  const body = { ref, sql: item.query, path, separator, decimalComma };
  let data;
  try {
    data = await api("/export", body);
  } catch (err) {
    if (err.status !== 409) throw err;
    if (!await app.confirm(app.t("db.replaceExisting", { path: err.message }))) return;
    data = await api("/export", { ...body, overwrite: true });
  }
  await app.refreshTree();
  const open = await app.choose(app.t("db.exportReady", { count: data.rows, n: formatNumber(data.rows), path: data.path }),
    [{ value: true, label: app.t("db.openFile") }], app.t("db.exported"));
  if (open) await app.openExternal(data.path);
}

function label(item, i, t) {
  const first = item.sql.replace(/\s+/g, " ").trim().split(" ").slice(0, 3).join(" ");
  return `${i + 1}. ${first.length > 28 ? `${first.slice(0, 28)}…` : first}`;
}

function Grid({ item, path, index, app, onExport, onPrint }) {
  const { t, formatNumber } = useI18n();
  const scrollRef = useRef(null);
  const tableRef = useRef(null);
  const sel = useRef(null);
  const dragging = useRef(false);
  const [menu, setMenu] = useState(null);
  const ncols = item.columns.length;
  const nrows = () => item.rows.length;

  // The selection is painted straight on the cells (classes), not rendered: dragging over a
  // few thousand rows stays smooth. Again after every render — more rows came in.
  const paint = () => {
    const table = tableRef.current;
    if (!table) return;
    for (const el of table.querySelectorAll(".is-sel, .is-focus, .is-sel-head")) el.classList.remove("is-sel", "is-focus", "is-sel-head");
    const b = bounds(sel.current, nrows(), ncols);
    if (!b) return;
    const body = table.tBodies[0];
    for (let r = b.r0; r <= b.r1 && body.rows[r]; r++) {
      body.rows[r].cells[0].classList.add("is-sel-head");
      for (let c = b.c0; c <= b.c1; c++) body.rows[r].cells[c + 1]?.classList.add("is-sel");
    }
    for (let c = b.c0; c <= b.c1; c++) table.tHead.rows[0].cells[c + 1]?.classList.add("is-sel-head");
    if (sel.current.mode === "cells") body.rows[sel.current.fr]?.cells[sel.current.fc + 1]?.classList.add("is-focus");
  };
  const select = (next) => {
    sel.current = next;
    paint();
  };
  useEffect(() => { sel.current = null; }, [item]); // a new result: nothing selected (painted next)
  useEffect(() => paint());
  useEffect(() => {
    const up = () => { dragging.current = false; };
    window.addEventListener("mouseup", up);
    return () => window.removeEventListener("mouseup", up);
  }, []);

  const onScroll = () => {
    const el = scrollRef.current;
    if (el && item.more && !item.loading && el.scrollTop + el.clientHeight > el.scrollHeight - 120) fetchMore(path, index);
  };

  // the cell under the mouse: { head, r, c } — c -1 is the row number, head the column names
  const cellOf = (target) => {
    const cell = target.closest?.("td, th");
    if (!cell || !tableRef.current?.contains(cell)) return null;
    const row = cell.parentElement;
    return { head: row.parentElement.tagName === "THEAD", r: row.sectionRowIndex, c: cell.cellIndex - 1 };
  };

  // Click a cell, drag or Shift+click for a block; a column's name, a row's number, or # for all.
  const onMouseDown = (e) => {
    if (e.button !== 0) return;
    const at = cellOf(e.target);
    if (!at) return;
    e.preventDefault(); // no text selection while dragging
    scrollRef.current?.focus({ preventScroll: true });
    const s = sel.current;
    if (at.head && at.c < 0) select(ALL);
    else if (at.head) select({ mode: "cols", ar: 0, fr: 0, ac: e.shiftKey && s?.mode === "cols" ? s.ac : at.c, fc: at.c });
    else if (at.c < 0) select({ mode: "rows", ac: 0, fc: 0, ar: e.shiftKey && s?.mode === "rows" ? s.ar : at.r, fr: at.r });
    else select(e.shiftKey && s?.mode === "cells" ? { ...s, fr: at.r, fc: at.c } : { mode: "cells", ar: at.r, ac: at.c, fr: at.r, fc: at.c });
    dragging.current = true;
  };
  const onMouseOver = (e) => {
    const s = sel.current;
    const at = dragging.current && s && cellOf(e.target);
    if (!at) return;
    if (s.mode === "cells" && !at.head && at.c >= 0 && (at.r !== s.fr || at.c !== s.fc)) select({ ...s, fr: at.r, fc: at.c });
    else if (s.mode === "rows" && !at.head && at.r !== s.fr) select({ ...s, fr: at.r });
    else if (s.mode === "cols" && at.c >= 0 && at.c !== s.fc) select({ ...s, fc: at.c });
  };

  const copy = async (headers) => {
    const b = bounds(sel.current, nrows(), ncols);
    if (!b) return;
    try {
      await navigator.clipboard.writeText(tsv(item, b, headers));
      const rows = b.r1 - b.r0 + 1;
      app.toast.success(rows === 1 && b.c0 === b.c1 && !headers ? t("db.copied") : t("db.copiedRows", { count: rows, n: formatNumber(rows) }));
    } catch {
      app.toast.error(t("db.copyFailed"));
    }
  };
  const copyCell = async (value) => {
    try {
      await navigator.clipboard.writeText(value === null ? "" : String(value));
      app.toast.success(t("db.copied"));
    } catch { /* no clipboard (http) */ }
  };

  // Ctrl+C, Ctrl+Shift+C (with the names), Ctrl+A; arrows move, Shift+arrows grow the block.
  const onKeyDown = (e) => {
    const key = e.key.toLowerCase();
    if ((e.ctrlKey || e.metaKey) && key === "c") { e.preventDefault(); copy(e.shiftKey); return; }
    if ((e.ctrlKey || e.metaKey) && key === "a") { e.preventDefault(); select(ALL); return; }
    if (e.key === "Escape" && sel.current) { select(null); return; }
    const step = { ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1] }[e.key];
    if (!step || !nrows()) return;
    e.preventDefault();
    const s = sel.current?.mode === "cells" ? sel.current : null;
    const fr = s ? Math.max(0, Math.min(nrows() - 1, s.fr + step[0])) : 0;
    const fc = s ? Math.max(0, Math.min(ncols - 1, s.fc + step[1])) : 0;
    select(e.shiftKey && s ? { ...s, fr, fc } : { mode: "cells", ar: fr, ac: fc, fr, fc });
    tableRef.current?.tBodies[0].rows[fr]?.cells[fc + 1]?.scrollIntoView({ block: "nearest", inline: "nearest" });
  };

  // The right button: on a cell outside the selection, that cell first.
  const onContextMenu = (e) => {
    e.preventDefault();
    const at = cellOf(e.target);
    const b = bounds(sel.current, nrows(), ncols);
    if (at && !at.head && at.c >= 0 && !(b && at.r >= b.r0 && at.r <= b.r1 && at.c >= b.c0 && at.c <= b.c1)) {
      select({ mode: "cells", ar: at.r, ac: at.c, fr: at.r, fc: at.c });
    }
    scrollRef.current?.focus({ preventScroll: true });
    setMenu({ x: e.clientX, y: e.clientY });
  };
  const selected = !!bounds(sel.current, nrows(), ncols);
  const block = bounds(sel.current, nrows(), ncols);
  const several = !!block && (block.r1 > block.r0 || block.c1 > block.c0); // more than one cell: print just it
  const menuItems = [
    { key: "copy", label: menuLabel(t("db.copy"), "Ctrl+C"), icon: menuIcon("copy"), disabled: !selected, onClick: () => copy(false) },
    { key: "copyh", label: menuLabel(t("db.copyWithHeaders"), "Ctrl+Shift+C"), icon: menuIcon("layout-three-columns"), disabled: !selected, onClick: () => copy(true) },
    { key: "d1", divider: true },
    { key: "all", label: menuLabel(t("db.selectAll"), "Ctrl+A"), icon: menuIcon("grid-3x3"), onClick: () => select(ALL) },
    { key: "d2", divider: true },
    ...(onPrint ? [{ key: "print", label: menuLabel(t(several ? "db.printSelection" : "db.printResult")), icon: menuIcon("printer"),
      onClick: () => onPrint(several ? block : null) }] : []),
    ...(onExport ? [{ key: "csv", label: menuLabel(t("db.exportCsv")), icon: menuIcon("filetype-csv"), onClick: onExport }] : []),
  ];

  return h("div", {
    className: "bd-grid-wrap", ref: scrollRef, tabIndex: 0, onScroll, onKeyDown, onContextMenu,
    ariaLabel: t("db.gridLabel"),
  },
    h("table", { className: "bd-grid", ref: tableRef, onMouseDown, onMouseOver },
      h("thead", null, h("tr", null,
        h("th", { className: "bd-rownum", title: t("db.selectAll") }, "#"),
        item.columns.map((c, i) => h("th", { key: i, title: c.type || "", className: c.numeric ? "bd-num" : "" }, c.name)))),
      h("tbody", null, item.rows.map((row, r) => h("tr", { key: r },
        h("td", { className: "bd-rownum" }, formatNumber(r + 1)),
        row.map((v, c) => h("td", {
          key: c,
          className: `${item.columns[c]?.numeric ? "bd-num" : ""}${v === null ? " bd-null" : ""}`,
          title: v === null ? "NULL" : String(v).length > 40 ? String(v) : undefined,
          onDblClick: () => copyCell(v),
        }, v === null ? "NULL" : typeof v === "boolean" ? (v ? "true" : "false") : String(v)))))),
    ),
    item.loading && h("p", { className: "bd-grid-more", key: "loading" }, h(Spinner, { size: "sm" })),
    h(FitMenu, { key: "menu", at: menu, items: menuItems, onClose: () => setMenu(null), ariaLabel: t("db.gridLabel") }),
  );
}

// What the command printed — Oracle's DBMS_OUTPUT, SQL Server's PRINT — under the outcome;
// above a grid, folded.
function Output({ lines, app, folded, kind }) {
  const { t, formatNumber } = useI18n();
  const copy = () => navigator.clipboard.writeText(lines.join("\n"))
    .then(() => app.toast.success(t("db.outputCopied")), () => app.toast.error(t("db.copyFailed")));
  const label = t(kind === "mssql" ? "db.outputPrint" : "db.output", { count: lines.length, n: formatNumber(lines.length) });
  const head = h("span", { className: "bd-output-label" }, h("i", { className: "bi bi-terminal" }), ` ${label}`);
  const text = h("pre", { key: "pre", className: "bd-output-text" }, lines.join("\n"));
  if (folded) {
    return h("details", { className: "bd-output is-folded" },
      h("summary", null, h("i", { className: "bi bi-chevron-right bd-output-caret" }), head), text);
  }
  return h("div", { className: "bd-output" },
    h("div", { className: "bd-output-head" }, head,
      h(Button, { variant: "text", title: t("db.outputCopyTitle"), onClick: copy }, h("i", { className: "bi bi-copy" }), ` ${t("db.copy")}`)),
    text);
}

function Outcome({ item, path, index, app, own, onExport, onPrint, kind }) {
  const { t, formatNumber } = useI18n();
  const output = item.output?.length ? item.output : null;
  if (item.columns) {
    const grid = h(Grid, { key: "grid", item, path, index, app, onExport, onPrint });
    return output ? [h(Output, { key: "out", lines: output, app, kind, folded: true }), grid] : grid;
  }
  let main;
  if (item.error) {
    main = h("div", { className: "bd-outcome is-error" },
      h("i", { className: "bi bi-x-circle" }),
      h("div", { className: "bd-outcome-text" },
        h("pre", { className: "bd-error-text" }, item.error),
        !own && h(Button, { key: "go", variant: "text", onClick: () => app.editorSelect(item.start, item.end) }, t("db.goToCommand"))));
  } else {
    const text = item.rowcount === null || item.rowcount === undefined || item.kind === "ddl"
      ? t("db.done")
      : t("db.rowsChanged", { count: item.rowcount, n: formatNumber(item.rowcount) });
    main = h("div", { className: "bd-outcome is-ok" }, h("i", { className: "bi bi-check-circle" }), h("span", null, text));
  }
  return output ? h("div", { className: "bd-outcome-wrap" }, main, h(Output, { lines: output, app, kind })) : main;
}

export function Results({ file, app }) {
  const { t, formatNumber } = useI18n();
  const ref = connectionOf(file.path);
  const conn = connection(ref);
  const current = state.results.get(file.path);
  const items = current?.items ?? [];
  const active = items[current?.active ?? -1] ?? null;
  const running = !!current?.running;
  const [exporting, setExporting] = useState(false);
  const onExport = active?.query ? async () => {
    setExporting(true);
    try {
      await exportCsv(app, current.ref, active, csvName(file.path, current.active, items.length > 1), formatNumber);
    } catch (err) {
      app.toast.error(err.message);
    }
    setExporting(false);
  } : null;
  const onPrint = active?.columns ? (block) => printResult(app, file.path, current.ref, active, block)
    .catch((err) => app.toast.error(err.message)) : null;

  const pick = async (e) => {
    const value = e.target.value;
    if (value === NEW) {
      e.target.value = ref ?? "";
      const saved = await openConnectionDialog({ t: app.t, existing: null, hasWorkspace: state.hasWorkspace });
      if (saved?.ref) {
        await loadConnections();
        setConnectionOf(file.path, saved.ref);
      }
      return;
    }
    setConnectionOf(file.path, value || null);
    if (value) connect(value).catch((err) => app.toast.error(err.message));
  };
  const tx = (commit) => endTransaction(ref, commit).catch((err) => app.toast.error(err.message));

  return h("div", { className: "bd-results" },
    h("div", { className: "bd-bar" },
      h("select", { className: "bd-conn-select", value: ref ?? "", onChange: pick, title: t("db.fileConnection") },
        h("option", { value: "" }, t("db.chooseConnection")),
        state.connections.map((c) => h("option", { key: c.ref, value: c.ref }, `${c.name} — ${kindLabel(c.kind)}`)),
        h("option", { value: NEW }, t("db.newConnectionOption"))),
      h(Button, {
        variant: "contained", className: "bd-run", disabled: running || !ref, title: t("db.runTitle"),
        onClick: () => run(file.path, "statement"),
      }, h("i", { className: "bi bi-play-fill" }), ` ${t("db.run")}`),
      h(Button, {
        variant: "text", disabled: running || !ref, title: t("db.runAllTitle"), onClick: () => run(file.path, "all"),
      }, h("i", { className: "bi bi-fast-forward-fill" }), ` ${t("db.runAll")}`),
      running && h(Button, { key: "stop", variant: "text", className: "bd-stop", title: t("db.stopTitle"), onClick: () => cancel(file.path) },
        h("i", { className: "bi bi-stop-fill" }), ` ${t("db.stop")}`),
      h("span", { className: "bd-gap" }),
      conn?.dirty && h("span", { key: "tx", className: "bd-tx" },
        h("i", { className: "bi bi-exclamation-diamond" }), h("span", { className: "bd-tx-text", title: t("db.pending") }, t("db.pending")),
        h(Button, { variant: "text", onClick: () => tx(false) }, t("db.rollback")),
        h(Button, { variant: "tonal", onClick: () => tx(true) }, t("db.commit"))),
      conn?.connected && !conn.dirty && h("span", { key: "who", className: "bd-who", title: conn.version },
        h("span", { className: "bd-dot is-on" }), ` ${conn.user}`),
    ),
    items.length > 1 && h("div", { className: "bd-tabs", role: "tablist", key: "tabs" },
      items.map((item, i) => h("button", {
        key: i, type: "button", role: "tab", ariaSelected: i === current.active ? "true" : "false",
        className: `bd-tab${i === current.active ? " is-active" : ""}${item.error ? " is-error" : ""}`,
        title: item.sql, onClick: () => selectResult(file.path, i),
        onDblClick: () => !current.own && app.editorSelect(item.start, item.end),
      }, h("i", { className: `bi bi-${item.error ? "x-circle" : item.columns ? "table" : "check2"}` }), ` ${label(item, i, t)}`))),
    h("div", { className: "bd-out" },
      running && !active && h("p", { className: "bd-hint", key: "running" }, h(Spinner, { size: "sm" }), ` ${t("db.running")}`),
      current?.error && h("div", { className: "bd-outcome is-error", key: "err" },
        h("i", { className: "bi bi-exclamation-triangle" }), h("pre", { className: "bd-error-text" }, current.error)),
      !active && !running && !current?.error && h("p", { className: "bd-hint", key: "hint" },
        ref ? t("db.hint") : t("db.hintNoConnection")),
      active && h(Outcome, { key: `${current.active}`, item: active, path: file.path, index: current.active, app, own: current.own, onExport, onPrint, kind: conn?.kind }),
    ),
    active?.columns && h("div", { className: "bd-foot", key: "foot" },
      h("span", null, t("db.rows", { count: active.rows.length, n: formatNumber(active.rows.length) }), active.more ? "+" : ""),
      h("span", null, `${formatNumber(active.ms)} ms`),
      active.more && h(Button, { key: "more", variant: "text", disabled: active.loading, onClick: () => fetchMore(file.path, current.active) }, t("db.loadMore")),
      h("span", { className: "bd-gap" }),
      onPrint && h(Button, { key: "print", variant: "text", title: t("db.printTitle"), onClick: () => onPrint(null) },
        h("i", { className: "bi bi-printer" }), ` ${t("db.print")}`),
      onExport && h(Button, { key: "csv", variant: "text", title: t("db.exportTitle"), disabled: exporting, onClick: onExport },
        exporting ? h(Spinner, { size: "sm" }) : h("i", { className: "bi bi-filetype-csv" }), ` ${t("db.export")}`)),
  );
}
