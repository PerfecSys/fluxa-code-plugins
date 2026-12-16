// "Carregar CSV…" on a table of the tree: the file (one of the project's, or another sent
// from the computer), how it reads (separator, encoding, header, decimal comma), the first
// rows with, over each column of the file, the table's column it goes to — matched by name
// at first —, and the load itself, with its count of rows and Stop (carga.py).

import { h, useState, useEffect, useRef } from "/dist/fluxaway.js";
import { Dialog, Button, Select, Checkbox, Spinner } from "/dist/fluxaway-components.js";
import { mount } from "./Dialogs.js";
import { api, children, loadConnections } from "./state.js";

const OTHER = "__other__";
const SEPARATORS = [[";", ";"], [",", ","], ["\t", "Tab"], ["|", "|"]];
const ENCODINGS = [["utf-8", "UTF-8"], ["utf-8-sig", "UTF-8 (BOM)"], ["cp1252", "Windows-1252 (Excel)"], ["latin-1", "ISO-8859-1"]];
const SHOWN = 8; // rows of the preview

// "Nome do Cliente", "NOME_CLIENTE", "nomecliente" → the same name ("de", "do", "da"… left out)
const LINKS = new Set(["de", "do", "da", "dos", "das", "e", "of", "the"]);
const plain = (name) => name.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase()
  .split(/[^a-z0-9]+/).filter((w) => w && !LINKS.has(w)).join("");

function automap(fields, columns, header) {
  if (!header) return fields.map((_, i) => columns[i]?.label ?? "");
  const byName = new Map(columns.map((c) => [plain(c.label), c.label]));
  return fields.map((f) => byName.get(plain(f)) ?? "");
}

async function sendFile(file) {
  const res = await fetch("/api/plugins/bancos/csv/upload", { method: "POST", body: file });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : res.statusText);
  return data;
}

function LoadDialog({ t, app, ref_, node, onDone }) {
  const [files, setFiles] = useState(null);         // the project's CSVs
  const [source, setSource] = useState("");          // a path, or "upload:<id>"
  const [uploaded, setUploaded] = useState(null);    // { source, name } — a file from outside
  const [columns, setColumns] = useState([]);        // the table's
  const [read, setRead] = useState(null);            // { encoding, separator }
  const [preview, setPreview] = useState(null);      // { rows, size }
  const [header, setHeader] = useState(true);
  const [decimalComma, setDecimalComma] = useState(true);
  const [empty, setEmpty] = useState(false);
  const [mapping, setMapping] = useState([]);        // per field of the file: a column, or ""
  const [busy, setBusy] = useState(false);
  const [loaded, setLoaded] = useState(null);        // rows so far, while loading
  const [error, setError] = useState(null);
  const poll = useRef(null);

  useEffect(() => {
    api("/csv/files").then((d) => { setFiles(d.files); if (d.files[0]) setSource(d.files[0]); }).catch((e) => setError(e.message));
    children(ref_, node.id).then(setColumns).catch((e) => setError(e.message));
    return () => clearInterval(poll.current);
  }, []);

  // the file read again whenever it or how it reads changes (auto: the first time)
  const look = async (src, how = null) => {
    if (!src) return;
    setError(null);
    try {
      const data = await api("/csv/preview", { source: src, ...(how ?? {}) });
      setRead({ encoding: data.encoding, separator: data.separator });
      if (!how) setDecimalComma(data.decimalComma); // as the file writes its numbers (1.234,5 or 1,234.5)
      setPreview({ rows: data.rows, size: data.size });
    } catch (err) {
      setPreview(null);
      setError(err.message);
    }
  };
  useEffect(() => { look(source); }, [source]);
  const fields = preview?.rows[0] ?? [];
  useEffect(() => { setMapping(automap(fields, columns, header)); }, [preview, columns.length, header]);

  const pickFile = async (e) => {
    const value = e.target.value;
    if (value !== OTHER) { setSource(value); return; }
    const input = document.createElement("input");
    input.type = "file";
    input.accept = ".csv,.tsv,.txt,text/csv";
    input.onchange = async () => {
      const file = input.files?.[0];
      if (!file) return;
      setBusy(true);
      try {
        const sent = await sendFile(file);
        setUploaded({ source: sent.source, name: file.name });
        setSource(sent.source);
      } catch (err) {
        setError(err.message);
      }
      setBusy(false);
    };
    input.click();
  };

  const linked = mapping.filter(Boolean);
  const twice = linked.find((c, i) => linked.indexOf(c) !== i);
  const start = async () => {
    setBusy(true);
    setError(null);
    setLoaded(0);
    poll.current = setInterval(() => api(`/csv/progress?ref=${encodeURIComponent(ref_)}`)
      .then((p) => p.running && setLoaded(p.rows)).catch(() => {}), 500);
    try {
      const map = {};
      mapping.forEach((column, index) => { if (column) map[column] = index; });
      const done = await api("/csv/load", {
        ref: ref_, table: node.id, source, encoding: read.encoding, separator: read.separator,
        header, decimalComma, empty, mapping: map,
      });
      clearInterval(poll.current);
      await loadConnections(); // the connection now has a pending change (Commit/Rollback)
      app.toast.success(t(done.committed ? "db.load.doneCommitted" : "db.load.done",
        { count: done.rows, n: done.rows.toLocaleString(), table: node.label }));
      onDone(done);
    } catch (err) {
      clearInterval(poll.current);
      setError(err.message);
      setBusy(false);
      setLoaded(null);
    }
  };
  const stop = () => api("/cancel", { ref: ref_ }).catch(() => {});

  const options = [
    ...(files ?? []).map((f) => ({ value: f, label: f })),
    ...(uploaded ? [{ value: uploaded.source, label: uploaded.name }] : []),
    { value: OTHER, label: t("db.load.otherFile") },
  ];
  const head = header ? fields : fields.map((_, i) => t("db.load.fieldN", { n: i + 1 }));
  const body = (header ? preview?.rows.slice(1) : preview?.rows)?.slice(0, SHOWN) ?? [];
  const said = error ? { cls: " is-error", text: error }
    : loaded !== null ? { cls: "", text: t("db.load.progress", { n: loaded.toLocaleString() }) }
      : twice ? { cls: " is-error", text: t("db.load.twice", { column: twice }) } : null;

  const actions = [
    h("p", { key: "said", className: `bd-gap bd-test${said?.cls ?? ""}`, role: "status" },
      loaded !== null && h(Spinner, { key: "s", size: "sm" }), said && ` ${said.text}`),
    loaded !== null
      ? h(Button, { key: "stop", variant: "outline", onClick: stop }, h("i", { className: "bi bi-stop-fill" }), ` ${t("db.stop")}`)
      : h(Button, { key: "cancel", variant: "text", onClick: () => onDone(null) }, t("db.cancel")),
    h(Button, { key: "go", variant: "contained", onClick: start, disabled: busy || !preview || !linked.length || !!twice },
      h("i", { className: "bi bi-upload" }), ` ${t("db.load.go")}`),
  ];
  return h(Dialog, {
    open: true, onClose: () => !busy && onDone(null), size: "lg", className: "bd-dialog bd-load",
    title: t("db.load.title", { table: node.label }), actions,
  },
    h("div", { className: "bd-form" },
      // the file and how it reads on one line, the options side by side: the room goes to the preview
      h("div", { className: "bd-row bd-load-top" },
        files === null ? h(Spinner, { key: "wait", size: "sm" })
          : h(Select, { key: "file", label: t("db.load.file"), value: source, onChange: pickFile, options }),
        read && h(Select, { key: "sep", label: t("db.load.separator"), value: read.separator,
          onChange: (e) => look(source, { ...read, separator: e.target.value }),
          options: SEPARATORS.map(([value, label]) => ({ value, label })) }),
        read && h(Select, { key: "enc", label: t("db.load.encoding"), value: read.encoding,
          onChange: (e) => look(source, { ...read, encoding: e.target.value }),
          options: ENCODINGS.map(([value, label]) => ({ value, label })) })),
      read && h("div", { className: "bd-load-checks", key: "checks" },
        h(Checkbox, { label: t("db.load.header"), checked: header, onChange: (e) => setHeader(e.target.checked) }),
        h(Checkbox, { label: t("db.load.decimalComma"), checked: decimalComma, onChange: (e) => setDecimalComma(e.target.checked) }),
        h(Checkbox, { label: t("db.load.empty", { table: node.label }), checked: empty, onChange: (e) => setEmpty(e.target.checked) })),
      preview && h("div", { className: "bd-load-preview", key: "preview" },
        h("table", null,
          h("thead", null,
            h("tr", { className: "bd-load-map" }, head.map((_, i) => h("th", { key: i },
              h("select", {
                value: mapping[i] ?? "", ariaLabel: t("db.load.columnFor", { field: head[i] }),
                className: mapping[i] ? "is-linked" : "",
                onChange: (e) => setMapping((m) => m.map((v, j) => (j === i ? e.target.value : v))),
              },
                h("option", { value: "" }, t("db.load.skip")),
                columns.map((c) => h("option", { key: c.label, value: c.label }, `${c.label} (${c.dataType})`)))))),
            h("tr", null, head.map((name, i) => h("th", { key: i, title: name }, name)))),
          h("tbody", null, body.map((row, r) => h("tr", { key: r }, head.map((_, i) => h("td", { key: i, title: row[i] ?? "" }, row[i] ?? "")))))),
        h("p", { className: "bd-load-note" }, t("db.load.note"))),
    ),
  );
}

// node: the table's in the tree ({ id, label }). Resolves with { rows, … } or null.
export function openLoadDialog(props) {
  return mount(LoadDialog, props);
}
