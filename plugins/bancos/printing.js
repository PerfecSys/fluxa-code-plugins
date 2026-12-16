// A query's result on paper: the file, connection and time on top, the query, then the rows
// read so far (or just the selected block) as a table whose header repeats on every page. A
// table wider than five columns goes on a landscape page.

import { connection } from "./state.js";

const locale = () => document.documentElement.lang || undefined; // the interface's language
const esc = (text) => String(text ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

const css = (landscape) => `
@page { size: A4 ${landscape ? "landscape" : "portrait"}; margin: 10mm; }
* { -webkit-print-color-adjust: exact; print-color-adjust: exact; }
body { margin: 0; color: #111; font: 9pt/1.35 system-ui, sans-serif; }
.pr-head { display: flex; justify-content: space-between; gap: 2em; padding-bottom: 4pt; border-bottom: 1px solid #999; }
.pr-head b { word-break: break-all; }
.pr-head span { color: #444; white-space: nowrap; }
.pr-sql { margin: 6pt 0 8pt; padding: 5pt 7pt; border-left: 3px solid #bbb; background: #f4f4f4; white-space: pre-wrap;
  overflow-wrap: anywhere; font: 8pt/1.4 "JetBrains Mono", "Cascadia Mono", Consolas, monospace; }
table { width: 100%; border-collapse: collapse; font: 7.5pt/1.3 "JetBrains Mono", "Cascadia Mono", Consolas, monospace; }
th, td { padding: 2pt 4pt; border: 0.5pt solid #bbb; text-align: left; vertical-align: top; overflow-wrap: anywhere; }
th { background: #e8e8e8; font-family: system-ui, sans-serif; font-weight: 600; overflow-wrap: normal; }
tr { break-inside: avoid; }
.pr-n { color: #777; text-align: right; }
.pr-num { text-align: right; }
.pr-null { color: #888; font-style: italic; }
.pr-foot { margin-top: 6pt; color: #444; }
`;

// item: a result ({ query, columns, rows, more }); b: { r0, r1, c0, c1 } — a block of it, or
// null for all of it.
export function printResult(app, path, ref, item, b = null) {
  const t = app.t;
  const block = b ?? { r0: 0, r1: item.rows.length - 1, c0: 0, c1: item.columns.length - 1 };
  const columns = item.columns.slice(block.c0, block.c1 + 1);
  const rows = item.rows.slice(block.r0, block.r1 + 1);
  const cell = (v, c) => (v === null
    ? `<td class="pr-null">NULL</td>`
    : `<td${c.numeric ? ' class="pr-num"' : ""}>${esc(typeof v === "boolean" ? String(v) : v)}</td>`);
  const count = rows.length.toLocaleString(locale());
  const body = `<header class="pr-head"><b>${esc(path)}</b>`
    + `<span>${esc(connection(ref)?.name ?? "")} — ${esc(new Date().toLocaleString(locale()))}</span></header>`
    + `<pre class="pr-sql">${esc(item.query ?? item.sql)}</pre>`
    + `<table><thead><tr><th class="pr-n">#</th>${columns.map((c) => `<th>${esc(c.name).replace(/_/g, "_<wbr>")}</th>`).join("")}</tr></thead><tbody>`
    + rows.map((row, i) => `<tr><td class="pr-n">${block.r0 + i + 1}</td>${row.slice(block.c0, block.c1 + 1).map((v, j) => cell(v, columns[j])).join("")}</tr>`).join("")
    + `</tbody></table><p class="pr-foot">${esc(t(b ? "db.printedBlock" : item.more ? "db.printedLoaded" : "db.printedAll", { count: rows.length, n: count }))}</p>`;
  return app.print.page({ title: path, body, css: css(columns.length > 5) });
}
