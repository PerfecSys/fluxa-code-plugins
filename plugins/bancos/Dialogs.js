// The plugin's dialogs: a connection (new or edited, with "Testar") and the password asked
// on connecting. Each one mounts on its own root on <body> — the sidebar that opens them
// may be hidden — and resolves when it closes. They get the editor's t() (ctx.app.t): a
// root of their own has no I18n provider of the editor's.

import { h, render, unmount, useState, useRef, useEffect } from "/dist/fluxaway.js";
import { Dialog, Button, TextField, Select, Checkbox, RadioGroup, Spinner } from "/dist/fluxaway-components.js";
import { KINDS, defaultPort } from "./kinds.js";

export function mount(Component, props) {
  return new Promise((resolve) => {
    const host = document.body.appendChild(document.createElement("div"));
    const done = (value) => {
      unmount(host);
      host.remove();
      resolve(value);
    };
    render(() => h(Component, { ...props, onDone: done }), host);
  });
}

const API = "/api/plugins/bancos";

async function post(path, body, method = "POST") {
  const res = await fetch(`${API}${path}`, {
    method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Erro");
  return data;
}

// --- a connection ---

function blank(kind = "oracle") {
  return {
    kind, name: "", host: "localhost", port: defaultPort(kind), service: kind === "oracle" ? "FREEPDB1" : "",
    dsn: "", database: "", user: "", file: "", ssl: false, savePassword: true, confirmWrites: true, autocommit: false,
  };
}

// existing: the connection being edited (null: a new one). Resolves to the saved one,
// { deleted: ref }, or null.
function ConnectionDialog({ t, existing, hasWorkspace, onDone }) {
  const [form, setForm] = useState(() => (existing ? { ...blank(existing.kind), ...existing } : blank()));
  const [scope, setScope] = useState(existing?.scope ?? (hasWorkspace ? "project" : "global"));
  const [password, setPassword] = useState("");
  const [advanced, setAdvanced] = useState(!!existing?.dsn);
  const [test, setTest] = useState(null); // { busy } | { ok, text }
  const [error, setError] = useState(null);
  const [saving, setSaving] = useState(false);
  const [deleting, setDeleting] = useState(false); // the first click on "Excluir" asks for a second

  const set = (key) => (e) => {
    const value = e.target.type === "checkbox" ? e.target.checked : e.target.value;
    setForm((f) => ({ ...f, [key]: value }));
    setTest(null);
  };
  const setKind = (e) => {
    const kind = e.target.value;
    setForm((f) => ({ ...f, kind, port: defaultPort(kind), service: kind === "oracle" ? f.service || "FREEPDB1" : f.service,
      savePassword: kind === "sqlite" ? false : f.savePassword }));
    setTest(null);
  };

  const payload = () => ({
    name: form.name, kind: form.kind, host: form.host, port: form.port === "" ? null : Number(form.port),
    service: form.service, dsn: advanced ? form.dsn : "", database: form.database, user: form.user, file: form.file,
    ssl: !!form.ssl, savePassword: !!form.savePassword, confirmWrites: !!form.confirmWrites, autocommit: !!form.autocommit,
  });

  const runTest = async () => {
    setTest({ busy: true });
    try {
      const res = await post("/test", { ref: existing?.ref ?? null, connection: payload(), password: password || null });
      setTest(res.ok ? { ok: true, text: t("db.testOk", { version: res.version, user: res.user }) } : { ok: false, text: res.error });
    } catch (err) {
      setTest({ ok: false, text: err.message });
    }
  };

  const save = async () => {
    setSaving(true);
    setError(null);
    try {
      const body = { scope, connection: payload(), password: password ? password : (form.savePassword ? null : "") };
      const saved = existing
        ? await post(`/connections/${encodeURIComponent(existing.ref)}`, body, "PUT")
        : await post("/connections", body);
      onDone(saved);
    } catch (err) {
      setError(err.message);
      setSaving(false);
    }
  };

  const remove = async () => {
    if (!deleting) {
      setDeleting(true);
      return;
    }
    try {
      await post(`/connections/${encodeURIComponent(existing.ref)}`, {}, "DELETE");
      onDone({ deleted: existing.ref });
    } catch (err) {
      setError(err.message);
    }
  };

  const field = (key, label, props = {}) => h(TextField, {
    label, value: form[key] ?? "", onInput: set(key), ...props,
  });
  const server = form.kind !== "sqlite";
  const keeps = existing?.hasPassword && form.savePassword;

  // the buttons in the dialog's own footer, and beside them what Testar or Salvar said: it stays
  // in sight while a short window scrolls the form
  const said = error ? { ok: false, text: error, icon: "exclamation-triangle" }
    : test && { ...test, icon: test.ok ? "check-circle" : "x-circle" };
  const actions = [
    existing && h(Button, { key: "del", variant: deleting ? "danger" : "text", className: "bd-delete", onClick: remove },
      deleting ? t("db.deleteConfirm") : t("db.delete")),
    h("p", { key: "said", className: `bd-gap bd-test${!said || said.busy ? "" : said.ok ? " is-ok" : " is-error"}`, role: "status" },
      said && (said.busy ? h(Spinner, { size: "sm" }) : h("i", { className: `bi bi-${said.icon}` })),
      said && " ", said && (said.busy ? t("db.testing") : said.text)),
    h(Button, { key: "test", variant: "outline", onClick: runTest, disabled: test?.busy }, t("db.test")),
    h(Button, { key: "cancel", variant: "text", onClick: () => onDone(null) }, t("db.cancel")),
    h(Button, { key: "save", variant: "contained", onClick: save, disabled: saving }, t("db.save")),
  ];
  return h(Dialog, {
    open: true, onClose: () => onDone(null), size: "lg", className: "bd-dialog",
    title: existing ? t("db.editTitle", { name: existing.name }) : t("db.newTitle"), actions,
  },
    h("div", { className: "bd-form" },
      h("div", { className: "bd-row" },
        h(Select, { label: t("db.kind"), value: form.kind, onChange: setKind, options: KINDS.map((k) => ({ value: k.kind, label: k.label })) }),
        field("name", t("db.name"), { placeholder: t("db.namePlaceholder") })),
      server && !advanced && h("div", { className: "bd-row bd-row-server", key: "server" },
        field("host", t("db.host")),
        field("port", t("db.port"), { type: "number" }),
        form.kind === "oracle" ? field("service", t("db.service")) : field("database", t("db.database"))),
      server && advanced && h("div", { className: "bd-row", key: "dsn" },
        field("dsn", t("db.dsn"), { placeholder: "host:1521/servico  ou  (DESCRIPTION=…)", help: t("db.dsnHelp") })),
      server && h("div", { className: "bd-row", key: "login" },
        field("user", t("db.user"), { autocomplete: "off" }),
        h(TextField, {
          label: t("db.password"), type: "password", value: password, autocomplete: "new-password",
          placeholder: keeps ? t("db.passwordKept") : "",
          onInput: (e) => { setPassword(e.target.value); setTest(null); },
        })),
      !server && h("div", { className: "bd-row", key: "file" },
        field("file", t("db.file"), { placeholder: "dados/loja.db", help: t(scope === "project" ? "db.fileHelpProject" : "db.fileHelpGlobal") })),
      h("div", { className: "bd-checks" },
        server && h(Checkbox, { key: "save", label: t("db.savePassword"), checked: !!form.savePassword, onChange: set("savePassword") }),
        form.kind === "oracle" && h(Checkbox, { key: "adv", label: t("db.useDsn"), checked: advanced, onChange: (e) => setAdvanced(e.target.checked) }),
        form.kind !== "sqlite" && h(Checkbox, { key: "ssl", label: t(form.kind === "oracle" ? "db.tcps" : "db.ssl"), checked: !!form.ssl, onChange: set("ssl") }),
        h(Checkbox, { key: "confirm", label: t("db.confirmWrites"), checked: !!form.confirmWrites, onChange: set("confirmWrites") }),
        h(Checkbox, { key: "auto", label: t("db.autocommit"), checked: !!form.autocommit, onChange: set("autocommit") })),
      h(RadioGroup, {
        id: "bd-scope", label: t("db.scope"), inline: true, value: scope, onChange: setScope,
        options: [
          { value: "project", label: t("db.scopeProject"), disabled: !hasWorkspace },
          { value: "global", label: t("db.scopeGlobal") },
        ],
      }),
    ),
  );
}

export function openConnectionDialog(props) {
  return mount(ConnectionDialog, props);
}

// --- the password, on connecting ---

function PasswordDialog({ t, name, canRemember, error, onDone }) {
  const [password, setPassword] = useState("");
  const [remember, setRemember] = useState(false);
  const inputRef = useRef(null);
  useEffect(() => { setTimeout(() => inputRef.current?.focus(), 0); }, []);
  const submit = () => password && onDone({ password, remember });

  const actions = [
    h(Button, { key: "cancel", variant: "text", onClick: () => onDone(null) }, t("db.cancel")),
    h(Button, { key: "ok", variant: "contained", onClick: submit, disabled: !password }, t("db.connect")),
  ];
  return h(Dialog, { open: true, onClose: () => onDone(null), title: t("db.passwordTitle", { name }), actions },
    h("div", { className: "bd-form" },
      h(TextField, {
        ref: inputRef, label: t("db.password"), type: "password", value: password, autocomplete: "current-password",
        onInput: (e) => setPassword(e.target.value),
        onKeyDown: (e) => { if (e.key === "Enter") { e.preventDefault(); submit(); } },
        error: error || "",
      }),
      canRemember && h(Checkbox, { key: "remember", label: t("db.rememberPassword"), checked: remember, onChange: (e) => setRemember(e.target.checked) }),
    ),
  );
}

export function openPasswordDialog(props) {
  return mount(PasswordDialog, props);
}
