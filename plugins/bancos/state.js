// What the sidebar and the results panel share: the connections (and which are open), the
// connection each .sql file uses, and each file's results. A change re-renders the editor.

import { openPasswordDialog } from "./Dialogs.js";

const API = "/api/plugins/bancos";
const FILES_KEY = "ce-bancos-arquivos"; // "<folder>|<file>" → the connection's ref

let ctx = null;
const refresh = () => ctx?.refresh();

// What other plugins add to the tree's right-click menu on a table, view or column:
// { id, label: () => text, icon, match(node, conn), run(node, conn, app) } — the Relatórios
// plugin's "Novo relatório desta tabela", say. node: { type, label, select… }.
export const nodeActions = [];

export const state = {
  connections: [],  // GET /connections — each with connected, dirty, version…
  hasWorkspace: false,
  loaded: false,
  error: null,
  vaultError: null,   // why the company's vault didn't give its connections, when it didn't
  results: new Map(), // file path → { ref, items, active, running, error }
  trees: new Map(),   // `${ref}|${node}` → children (the sidebar's tree, read as it opens)
};

export function bind(context) {
  ctx = context;
}

export async function api(path, body = undefined, method = body === undefined ? "GET" : "POST") {
  const res = await fetch(`${API}${path}`, body === undefined ? { method } : {
    method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err = new Error(typeof data.detail === "string" ? data.detail : ctx.app.t("db.failed"));
    err.status = res.status;
    throw err;
  }
  return data;
}

export async function loadConnections() {
  try {
    const data = await api("/connections");
    state.connections = data.connections;
    state.hasWorkspace = data.hasWorkspace;
    state.vaultError = data.vaultError ?? null;
    state.error = null;
  } catch (err) {
    state.error = err.message;
  }
  state.loaded = true;
  refresh();
}

export function connection(ref) {
  return state.connections.find((c) => c.ref === ref) ?? null;
}

function setStatus(ref, status) {
  state.connections = state.connections.map((c) => (c.ref === ref ? { ...c, ...status } : c));
  if (!status.connected) for (const key of [...state.trees.keys()]) if (key.startsWith(`${ref}|`)) state.trees.delete(key);
  refresh();
}

// --- which connection a file uses ---

function fileKey(path) {
  return `${ctx.app.workspaceRoot ?? ""}|${path}`;
}

function files() {
  try { return JSON.parse(localStorage.getItem(FILES_KEY)) ?? {}; } catch { return {}; }
}

export function connectionOf(path) {
  const ref = files()[fileKey(path)];
  if (ref && connection(ref)) return ref;
  return state.connections.length === 1 ? state.connections[0].ref : null; // the only one there is
}

export function setConnectionOf(path, ref) {
  const map = files();
  if (ref) map[fileKey(path)] = ref;
  else delete map[fileKey(path)];
  try { localStorage.setItem(FILES_KEY, JSON.stringify(map)); } catch { /* private mode */ }
  refresh();
}

// --- sessions ---

// Opens the connection, asking for the password when it isn't stored. false: the user gave up.
export async function connect(ref) {
  const conn = connection(ref);
  if (conn?.connected) return true;
  if (conn?.hasPassword || conn?.kind === "sqlite") {
    try {
      setStatus(ref, await api("/connect", { ref }));
      return true;
    } catch (err) {
      if (err.status !== 428) throw err; // the stored one didn't open (another computer's key): ask
    }
  }
  for (let error = null; ;) {
    const answer = await openPasswordDialog({ t: ctx.app.t, name: conn?.name ?? ref, canRemember: conn?.savePassword !== false, error });
    if (!answer) return false;
    try {
      setStatus(ref, await api("/connect", { ref, password: answer.password, remember: answer.remember }));
      if (answer.remember) await loadConnections();
      return true;
    } catch (err) {
      error = err.message;
    }
  }
}

// Opens the connection without asking anything — open already, or its password stored (or
// SQLite); false otherwise. The autocomplete's: it never asks for a password mid-typing.
const quiet = new Map(); // ref → the connect under way
export async function connectQuietly(ref) {
  const conn = connection(ref);
  if (!conn) return false;
  if (conn.connected) return true;
  if (!(conn.hasPassword || conn.kind === "sqlite")) return false;
  if (!quiet.has(ref)) {
    quiet.set(ref, api("/connect", { ref })
      .then((status) => { setStatus(ref, status); return true; })
      .catch(() => false)
      .finally(() => quiet.delete(ref)));
  }
  return quiet.get(ref);
}

// What to do with a transaction that waits: "commit", "rollback", or undefined (the user gave up).
function askPending(question, conn) {
  return ctx.app.choose(ctx.app.t(question, { name: conn.name }), [
    { value: "rollback", label: ctx.app.t("db.rollback"), variant: "tonal" },
    { value: "commit", label: ctx.app.t("db.commit") },
  ], ctx.app.t("db.pendingTitle"));
}

export async function disconnect(ref) {
  const conn = connection(ref);
  let commit = false;
  if (conn?.dirty) {
    const choice = await askPending("db.pendingOnDisconnect", conn);
    if (!choice) return;
    commit = choice === "commit";
  }
  setStatus(ref, await api("/disconnect", { ref, commit }));
}

export async function endTransaction(ref, commit) {
  setStatus(ref, await api(commit ? "/commit" : "/rollback", { ref }));
}

// .sql files about to close, with `open` the ones that stay: a connection none of those uses
// would keep its transaction — and its locks — with no file to end it from. false: they stay too.
export async function endBeforeClosing(closing, open) {
  const refsOf = (paths) => new Set(paths.flatMap((path) => [state.results.get(path)?.ref, connectionOf(path)]));
  const inUse = refsOf(open);
  for (const ref of refsOf(closing)) {
    const conn = connection(ref);
    if (!conn?.dirty || inUse.has(ref)) continue;
    const choice = await askPending("db.pendingOnClose", conn);
    if (!choice) return false;
    try {
      await endTransaction(ref, choice === "commit");
    } catch (err) {
      ctx.app.toast.error(err.message);
      if (choice === "commit") return false; // not committed: the file stays to see why
    }
  }
  return true;
}

export async function children(ref, node = "") {
  const key = `${ref}|${node}`;
  if (!state.trees.has(key)) {
    state.trees.set(key, (await api(`/tree?ref=${encodeURIComponent(ref)}&node=${encodeURIComponent(node)}`)).children);
  }
  return state.trees.get(key);
}

export function forgetTree(ref) {
  for (const key of [...state.trees.keys()]) if (key.startsWith(`${ref}|`)) state.trees.delete(key);
  refresh();
}

// --- running ---

// mode: "statement" (under the cursor, or the selection), "all", or { sql } (a command of
// the plugin's own — "see the data" in the tree). The file is the open one.
export async function run(path, mode) {
  const app = ctx.app;
  const ref = connectionOf(path);
  if (!ref) {
    app.toast.error(app.t("db.pickConnection"));
    return;
  }
  const own = typeof mode === "object";
  const editor = own ? null : app.editorState();
  if (!own && !editor) return;
  const body = own
    ? { ref, sql: mode.sql, cursor: 0 }
    : { ref, sql: editor.text, cursor: editor.cursor, selection: editor.selection, all: mode === "all" };
  const previous = state.results.get(path);
  try {
    if (!(await connect(ref))) return;
    state.results.set(path, { ...(previous ?? {}), ref, running: true });
    refresh();
    let res = await api("/run", body);
    if (res.confirm) {
      const list = res.confirm.map((c) => `• ${c.sql.split("\n")[0].slice(0, 90)}`).join("\n");
      const ok = await app.confirm(app.t("db.confirmChanges", { count: res.confirm.length, list }));
      if (!ok) {
        state.results.set(path, { ...(previous ?? {}), ref, running: false });
        refresh();
        return;
      }
      res = await api("/run", { ...body, confirmed: true });
    }
    const failed = res.results.findIndex((r) => r.error);
    state.results.set(path, {
      ref, items: res.results, running: false, own,
      active: failed >= 0 ? failed : res.results.length - 1,
    });
    const { results, ...status } = res;
    if (results.some((r) => r.kind === "ddl" && !r.error)) forgetTree(ref); // the structure changed
    setStatus(ref, status);
  } catch (err) {
    state.results.set(path, { ...(previous ?? {}), ref, running: false, error: err.message });
    refresh();
  }
}

export async function cancel(path) {
  const current = state.results.get(path);
  if (current?.ref) await api("/cancel", { ref: current.ref }).catch(() => {});
}

export async function fetchMore(path, index) {
  const current = state.results.get(path);
  const item = current?.items?.[index];
  if (!item?.cursor || item.loading) return;
  item.loading = true;
  refresh();
  try {
    const page = await api("/fetch", { ref: current.ref, cursor: item.cursor });
    item.rows = [...item.rows, ...page.rows];
    item.more = page.more;
  } catch (err) {
    ctx.app.toast.error(err.message);
    item.more = false;
  }
  item.loading = false;
  refresh();
}

export function selectResult(path, index) {
  const current = state.results.get(path);
  if (current) {
    current.active = index;
    refresh();
  }
}
