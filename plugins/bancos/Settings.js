// Settings → SQL: how "Format" writes SQL (with an example that follows every
// change), how the autocomplete behaves, and how a result's CSV is written.

import { h, useState, useEffect, useRef, useI18n } from "/dist/fluxaway.js";
import { Select, Switch, TextField, Button } from "/dist/fluxaway-components.js";
import { options, setOptions, resetFormat } from "./options.js";
import { formatSql } from "./format.js";
import { KINDS } from "./kinds.js";

// The example, in each dialect: a query with a join, CASE, AND/OR in parentheses, an
// aggregate and the dialect's own words; and a change.
const SAMPLE = {
  oracle: "select c.id, c.nome, count(p.id) pedidos, sum(p.valor) total, case when c.ativo = 'S' then 'sim' else 'não' end ativo "
    + "from loja.clientes c left join loja.pedidos p on p.cliente_id = c.id and p.criado_em >= add_months(trunc(sysdate), -12) "
    + "where c.uf in ('SP', 'RJ') and (c.email is not null or c.telefone is not null) group by c.id, c.nome, c.ativo "
    + "having sum(p.valor) > 1000 order by total desc fetch first 10 rows only;\n"
    + "update loja.clientes set ativo = 'N', atualizado_em = systimestamp where id = :id;\n"
    + "begin\nfor r in (select id from loja.clientes where ativo = 'N') loop\nif r.id > 100 then\n"
    + "dbms_output.put_line('cliente ' || r.id);\nend if;\nend loop;\nend;\n/\n",
  postgres: "select c.id, c.nome, count(p.id) pedidos, sum(p.valor) total, case when c.ativo then 'sim' else 'não' end ativo "
    + "from loja.clientes c left join loja.pedidos p on p.cliente_id = c.id and p.criado_em >= now() - interval '12 months' "
    + "where c.uf in ('SP', 'RJ') and (c.email is not null or c.telefone is not null) group by c.id, c.nome, c.ativo "
    + "having sum(p.valor) > 1000 order by total desc limit 10;\n"
    + "update loja.clientes set ativo = false, atualizado_em = now() where id = $1;\n",
  mysql: "select c.id, c.nome, count(p.id) pedidos, sum(p.valor) total, case when c.ativo = 1 then 'sim' else 'não' end ativo "
    + "from loja.clientes c left join loja.pedidos p on p.cliente_id = c.id and p.criado_em >= now() - interval 12 month "
    + "where c.uf in ('SP', 'RJ') and (c.email is not null or c.telefone is not null) group by c.id, c.nome, c.ativo "
    + "having sum(p.valor) > 1000 order by total desc limit 10;\n"
    + "update loja.clientes set ativo = 0, atualizado_em = now() where id = ?;\n",
  mssql: "select top 10 c.id, c.nome, count(p.id) pedidos, sum(p.valor) total, case when c.ativo = 1 then 'sim' else 'não' end ativo "
    + "from dbo.clientes c left join dbo.pedidos p on p.cliente_id = c.id and p.criado_em >= dateadd(month, -12, getdate()) "
    + "where c.uf in ('SP', 'RJ') and (c.email is not null or c.telefone is not null) group by c.id, c.nome, c.ativo "
    + "having sum(p.valor) > 1000 order by total desc;\n"
    + "update dbo.clientes set ativo = 0, atualizado_em = sysdatetime() where id = @id;\n",
  sqlite: "select c.id, c.nome, count(p.id) pedidos, sum(p.valor) total, case when c.ativo = 1 then 'sim' else 'não' end ativo "
    + "from clientes c left join pedidos p on p.cliente_id = c.id and p.criado_em >= date('now', '-12 months') "
    + "where c.uf in ('SP', 'RJ') and (c.email is not null or c.telefone is not null) group by c.id, c.nome, c.ativo "
    + "having sum(p.valor) > 1000 order by total desc limit 10;\n"
    + "update clientes set ativo = 0, atualizado_em = datetime('now') where id = ?;\n",
};

// The same example with the names in English, for the English interface ("else 'não'" there
// read as a mistake).
const IN_ENGLISH = [["loja", "shop"], ["clientes", "customers"], ["pedidos", "orders"], ["cliente_id", "customer_id"],
  ["nome", "name"], ["valor", "amount"], ["ativo", "active"], ["criado_em", "created_at"], ["atualizado_em", "updated_at"],
  ["uf", "state"], ["telefone", "phone"], ["'sim'", "'yes'"], ["'não'", "'no'"], ["'cliente '", "'customer '"],
  ["ativo = 'S'", "active = 'Y'"], ["'SP', 'RJ'", "'CA', 'NY'"]];

export function sample(dialect, locale) {
  const text = SAMPLE[dialect] ?? SAMPLE.oracle;
  if (String(locale || "").startsWith("pt")) return text;
  let out = text;
  for (const [pt, en] of IN_ENGLISH.slice().sort((a, b) => b[0].length - a[0].length)) {
    const word = /^\w/.test(pt) && /\w$/.test(pt);
    out = out.replace(word ? new RegExp(`\\b${pt}\\b`, "g") : new RegExp(pt.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "g"), en);
  }
  return out;
}

const CASES = [["upper", "db.fmtCase.upper"], ["lower", "db.fmtCase.lower"], ["preserve", "db.fmtCase.preserve"]];

// A number saved when the field is left (Enter or Tab), not on every key.
function NumberField({ label, value, min, max, help, onCommit }) {
  const [draft, setDraft] = useState(String(value));
  useEffect(() => setDraft(String(value)), [value]);
  return h(TextField, {
    label, type: "number", value: draft, min, max, help,
    onInput: (e) => setDraft(e.target.value),
    onChange: (e) => {
      const n = Math.round(Number(e.target.value));
      if (Number.isFinite(n)) onCommit(Math.min(max, Math.max(min, n)));
      else setDraft(String(value));
    },
  });
}

// The example formatted as the options say, colored like the editor.
function Preview({ fmt }) {
  const { t, locale } = useI18n();
  const ref = useRef(null);
  const [error, setError] = useState(null);
  useEffect(() => {
    let live = true;
    formatSql(sample(fmt.dialect, locale), fmt.dialect, fmt).then(({ text }) => {
      if (!live || !ref.current) return;
      setError(null);
      ref.current.textContent = "";
      if (window.CodeMirror?.runMode) window.CodeMirror.runMode(text.replace(/\n$/, ""), "text/x-sql", ref.current);
      else ref.current.textContent = text;
    }).catch((err) => live && setError(err.message));
    return () => { live = false; };
  }, [JSON.stringify(fmt), locale]);
  return h("div", { className: "ce-settings-field" },
    h("span", { className: "ce-settings-label" }, t("db.fmtPreview")),
    error
      ? h("p", { key: "error", className: "ce-settings-hint bd-fmt-error" }, error)
      : h("pre", { key: "pre", ref, className: "bd-fmt-preview cm-s-material-darker", style: { tabSize: fmt.tabWidth }, ariaLabel: t("db.fmtPreview") }));
}

export function BancosSettings() {
  const { t } = useI18n();
  const [prefs, setPrefs] = useState(options);
  const fmt = prefs.format;
  const setFormat = (patch) => setPrefs(setOptions({ format: patch }));
  const setComplete = (patch) => setPrefs(setOptions({ complete: patch }));
  const setExport = (patch) => setPrefs(setOptions({ export: patch }));
  const caseOptions = CASES.map(([value, key]) => ({ value, label: t(key) }));
  const select = (key, label, list, parse = (v) => v) => h(Select, {
    label, value: String(fmt[key]), options: list,
    onChange: (e) => setFormat({ [key]: parse(e.target.value) }),
  });

  return h("div", { className: "ce-settings-groups" },
    h("section", { key: "format", className: "ce-settings-group" },
      h("h3", { className: "ce-settings-group-title" }, t("db.fmtTitle")),
      h("div", { className: "bd-fmt-grid" },
        select("indentStyle", t("db.fmtStyle"), [
          { value: "standard", label: t("db.fmtStyle.standard") },
          { value: "tabularLeft", label: t("db.fmtStyle.tabularLeft") },
          { value: "tabularRight", label: t("db.fmtStyle.tabularRight") },
        ]),
        h(Select, {
          label: t("db.fmtIndent"),
          value: fmt.useTabs ? "tab" : String(fmt.tabWidth),
          options: [
            ...[2, 4, 8].map((n) => ({ value: String(n), label: t("db.fmtSpaces", { count: n }) })),
            { value: "tab", label: t("db.fmtTab") },
          ],
          onChange: (e) => setFormat(e.target.value === "tab" ? { useTabs: true } : { useTabs: false, tabWidth: Number(e.target.value) }),
        }),
        select("keywordCase", t("db.fmtKeywords"), caseOptions),
        select("functionCase", t("db.fmtFunctions"), caseOptions),
        select("dataTypeCase", t("db.fmtTypes"), caseOptions),
        select("identifierCase", t("db.fmtNames"), caseOptions),
        select("logicalOperatorNewline", t("db.fmtLogical"), [
          { value: "before", label: t("db.fmtLogical.before") },
          { value: "after", label: t("db.fmtLogical.after") },
        ]),
        select("linesBetweenQueries", t("db.fmtBetween"), [0, 1, 2].map((n) => ({ value: String(n), label: String(n) })), Number),
        h(NumberField, {
          label: t("db.fmtWidth"), value: fmt.expressionWidth, min: 10, max: 200,
          onCommit: (n) => setFormat({ expressionWidth: n }),
        }),
        select("dialect", t("db.fmtDialect"), [
          ...KINDS.map((k) => ({ value: k.kind, label: k.label })),
        ]),
      ),
      h("div", { className: "bd-fmt-switches" },
        h(Switch, { label: t("db.fmtDense"), checked: fmt.denseOperators, onChange: (e) => setFormat({ denseOperators: e.target.checked }) }),
        h(Switch, { label: t("db.fmtSemicolon"), checked: fmt.newlineBeforeSemicolon, onChange: (e) => setFormat({ newlineBeforeSemicolon: e.target.checked }) }),
      ),
      h(Preview, { fmt }),
      h("div", { className: "bd-fmt-foot" },
        h("p", { className: "ce-settings-hint" }, t("db.fmtHint")),
        h(Button, { variant: "text", onClick: () => setPrefs(resetFormat()) }, t("db.fmtReset"))),
    ),
    h("section", { key: "complete", className: "ce-settings-group" },
      h("h3", { className: "ce-settings-group-title" }, t("db.completeTitle")),
      h(Switch, { label: t("db.completeTyping"), checked: prefs.complete.whileTyping, onChange: (e) => setComplete({ whileTyping: e.target.checked }) }),
      h(Switch, { label: t("db.completeDatabase"), checked: prefs.complete.fromDatabase, onChange: (e) => setComplete({ fromDatabase: e.target.checked }) }),
      h("p", { className: "ce-settings-hint" }, t("db.completeHint")),
    ),
    h("section", { key: "export", className: "ce-settings-group" },
      h("h3", { className: "ce-settings-group-title" }, t("db.csvTitle")),
      h("div", { className: "bd-fmt-grid" },
        h(Select, {
          label: t("db.csvSeparator"), value: prefs.export.separator,
          options: [
            { value: ";", label: t("db.csvSeparator.semicolon") },
            { value: ",", label: t("db.csvSeparator.comma") },
            { value: "\t", label: t("db.csvSeparator.tab") },
          ],
          onChange: (e) => setExport({ separator: e.target.value }),
        })),
      h(Switch, { label: t("db.csvDecimalComma"), checked: prefs.export.decimalComma, onChange: (e) => setExport({ decimalComma: e.target.checked }) }),
      h("p", { className: "ce-settings-hint" }, t("db.csvHint")),
    ),
  );
}
