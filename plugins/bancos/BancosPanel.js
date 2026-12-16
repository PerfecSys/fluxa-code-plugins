// The "Bancos" tab: the connections (the company's vault's, the project's, then the global
// ones) and, under one that is open, its structure — schemas → Tabelas/Views → columns — read as it unfolds.
// A table can show its data; a double click puts a name into the open .sql file. The right
// button opens a menu: the connection's SQL (with a table's SELECT), and the rest.

import { h, useState, useEffect, useRef, useI18n, useContextMenu } from "/dist/fluxaway.js";
import { Button, IconButton, Spinner, ContextMenu } from "/dist/fluxaway-components.js";
import { state, connect, disconnect, children, forgetTree, loadConnections, endTransaction, nodeActions } from "./state.js";
import { openConnectionDialog } from "./Dialogs.js";
import { openLoadDialog } from "./Carga.js";

const NODE_ICON = { schema: "diagram-3", group: "folder2", table: "table", view: "eye", column: "dot" };
const GROUP_LABEL = { table: "db.tables", view: "db.views" };

const ENVIRONMENT = { production: "db.envProduction", staging: "db.envStaging", development: "db.envDevelopment" };
// in the row, where the name needs the room: the whole word is in the row's title
const ENVIRONMENT_SHORT = { production: "db.envShortProduction", staging: "db.envShortStaging", development: "db.envShortDevelopment" };

const menuIcon = (name) => h("i", { className: `bi bi-${name}` });

function TreeNode({ app, ref_, node, depth, open, toggle, onSeeData, onMenu }) {
  const { t } = useI18n();
  const key = `${ref_}|${node.id}`;
  const expanded = open.has(key);
  const icon = node.type === "column" && node.key ? "key-fill" : node.type === "group" && node.group === "view" ? "eye" : NODE_ICON[node.type];
  const label = GROUP_LABEL[node.group] ? t(GROUP_LABEL[node.group]) : node.label;
  return h("li", { className: "bd-node" },
    h("div", {
      className: `bd-node-row is-${node.type}`, style: { paddingLeft: `${8 + depth * 14}px` },
      onClick: () => !node.leaf && toggle(key),
      onDblClick: () => (node.type === "column" || node.type === "table" || node.type === "view") && app.editorInsert(node.label),
      onContextMenu: (e) => onMenu(e, node),
      title: node.type === "column" ? `${node.label} ${node.dataType}${node.notNull ? " NOT NULL" : ""}` : label,
    },
      h("i", { className: `bd-caret bi bi-chevron-${node.leaf ? "" : expanded ? "down" : "right"}` }),
      h("i", { className: `bd-node-icon bi bi-${icon}` }),
      h("span", { className: "bd-node-label" }, label),
      node.type === "column" && h("span", { className: "bd-node-type", key: "type" }, node.dataType),
      node.select && h("button", {
        key: "see", type: "button", className: "bd-node-action", title: t("db.seeData"),
        onClick: (e) => { e.stopPropagation(); onSeeData(ref_, node.select); },
      }, h("i", { className: "bi bi-play-btn" })),
    ),
    expanded && !node.leaf && h(Children, { key: "kids", app, ref_, node: node.id, depth: depth + 1, open, toggle, onSeeData, onMenu }),
  );
}

function Children({ app, ref_, node, depth, open, toggle, onSeeData, onMenu }) {
  const { t } = useI18n();
  const cached = state.trees.get(`${ref_}|${node}`);
  const [error, setError] = useState(null);
  const [, setTick] = useState(0);
  useEffect(() => {
    if (cached) return;
    children(ref_, node).then(() => setTick((n) => n + 1)).catch((err) => setError(err.message));
  }, [ref_, node, !!cached]);
  if (error) return h("p", { className: "bd-tree-note is-error", style: { paddingLeft: `${8 + depth * 14}px` } }, error);
  if (!cached) return h("p", { className: "bd-tree-note", style: { paddingLeft: `${8 + depth * 14}px` } }, h(Spinner, { size: "sm" }));
  if (!cached.length) return h("p", { className: "bd-tree-note", style: { paddingLeft: `${8 + depth * 14}px` } }, t("db.empty"));
  return h("ul", { className: "bd-tree" },
    cached.map((n) => h(TreeNode, { key: n.id, app, ref_, node: n, depth, open, toggle, onSeeData, onMenu })));
}

function ConnectionRow({ app, conn, open, toggle, onEdit, onNewQuery, onSeeData }) {
  const { t } = useI18n();
  const key = `${conn.ref}|`;
  const expanded = open.has(key) && conn.connected;
  const [busy, setBusy] = useState(false);
  const { menu, openMenu, closeMenu } = useContextMenu();
  const [target, setTarget] = useState(null); // the tree node right-clicked; null: the connection
  const [fit, setFit] = useState(null); // where the menu goes when the click's spot would cut it off
  const menuBox = useRef(null);
  const onMenu = (e, node = null) => {
    setTarget(node);
    setFit(null);
    openMenu(e);
  };
  // FluxaWay's ContextMenu opens at the click; near the window's bottom (a long list of
  // tables) or right edge, move it back inside.
  useEffect(() => {
    const el = menu.open && menuBox.current?.firstElementChild;
    if (!el) return;
    const x = Math.max(4, Math.min(menu.x, window.innerWidth - el.offsetWidth - 4));
    const y = Math.max(4, Math.min(menu.y, window.innerHeight - el.offsetHeight - 4));
    if (x !== menu.x || y !== menu.y) setFit({ x, y });
  }, [menu.open, menu.x, menu.y]);

  const act = (fn) => async (e) => {
    e?.stopPropagation();
    setBusy(true);
    try {
      await fn();
    } catch (err) {
      app.toast.error(err.message);
    }
    setBusy(false);
  };
  const expand = act(async () => {
    if (expanded) { toggle(key); return; }
    if (await connect(conn.ref)) toggle(key, true);
  });

  const copy = async (value) => {
    try {
      await navigator.clipboard.writeText(value);
      app.toast.success(t("db.copied"));
    } catch { /* no clipboard (http) */ }
  };
  const fromVault = conn.scope === "vault";
  const environment = ENVIRONMENT[conn.environment] ? t(ENVIRONMENT[conn.environment]) : conn.environment;
  const named = target && (target.type === "table" || target.type === "view" || target.type === "column");
  const menuItems = [
    { label: t("db.openSql"), icon: menuIcon("file-earmark-code"), onClick: () => onNewQuery(conn.ref) },
    ...(target?.select ? [
      { label: t("db.openSqlSelect"), icon: menuIcon("code-square"), onClick: () => onNewQuery(conn.ref, `${target.select};`) },
      { label: t("db.seeData"), icon: menuIcon("play-btn"), onClick: () => onSeeData(conn.ref, target.select) },
    ] : []),
    ...(target?.type === "table" ? [
      { label: t("db.load.menu"), icon: menuIcon("upload"),
        onClick: () => openLoadDialog({ t: app.t, app, ref_: conn.ref, node: target }) },
    ] : []),
    ...(target ? nodeActions.filter((a) => { try { return a.match(target, conn); } catch { return false; } }).map((a) => (
      { label: typeof a.label === "function" ? a.label() : a.label, icon: menuIcon(a.icon ?? "puzzle"), onClick: () => a.run(target, conn, app) })) : []),
    ...(named ? [
      { divider: true },
      { label: t("db.insertName"), icon: menuIcon("input-cursor-text"), disabled: !app.activeFile, onClick: () => app.editorInsert(target.label) },
      { label: t("db.copyName"), icon: menuIcon("clipboard"), onClick: () => copy(target.label) },
    ] : []),
    ...(!target ? [
      { divider: true },
      { label: conn.connected ? t("db.disconnect") : t("db.connect"), icon: menuIcon(conn.connected ? "plug-fill" : "plug"),
        onClick: act(() => (conn.connected ? disconnect(conn.ref) : connect(conn.ref))) },
      ...(conn.connected ? [{ label: t("db.reloadTree"), icon: menuIcon("arrow-clockwise"), onClick: () => forgetTree(conn.ref) }] : []),
      // pending changes (a CSV load, say) end here too, without opening a .sql
      ...(conn.dirty ? [
        { divider: true },
        { label: t("db.commit"), icon: menuIcon("check2-circle"), onClick: act(() => endTransaction(conn.ref, true)) },
        { label: t("db.rollback"), icon: menuIcon("arrow-counterclockwise"), onClick: act(() => endTransaction(conn.ref, false)) },
      ] : []),
      // a vault connection is the company's: its administrator changes it, there
      ...(fromVault ? [] : [{ label: t("db.edit"), icon: menuIcon("pencil"), onClick: () => onEdit(conn) }]),
    ] : []),
  ];

  const status = conn.connected ? (conn.dirty ? "is-dirty" : "is-on") : "";
  return h("li", { className: "bd-conn" },
    h("div", {
      className: `bd-conn-row${expanded ? " is-open" : ""}`, onClick: expand, onContextMenu: (e) => onMenu(e),
      title: conn.connected ? `${conn.version} — ${conn.user}${conn.dirty ? ` — ${t("db.pending")}` : ""}`
        : fromVault ? t("db.vaultTitle", { name: conn.name, environment, assistant: t(conn.assistant ? "db.vaultAssistant" : "db.vaultNoAssistant") })
          : t("db.clickToConnect"),
    },
      h("i", { className: `bd-caret bi bi-chevron-${expanded ? "down" : "right"}` }),
      h("i", { className: `bd-kind bi bi-database-fill is-${conn.kind}` }),
      h("span", { className: "bd-conn-name" }, conn.name),
      fromVault && environment && h("span", { key: "env", className: `bd-env is-${conn.environment}`, title: environment },
        ENVIRONMENT_SHORT[conn.environment] ? t(ENVIRONMENT_SHORT[conn.environment]) : environment),
      fromVault && h("i", {
        key: "ai", className: `bd-ai bi bi-${conn.assistant ? "robot" : "slash-circle"}${conn.assistant ? " is-on" : ""}`,
        title: t(conn.assistant ? "db.vaultAssistant" : "db.vaultNoAssistant"),
      }),
      h("span", { className: `bd-dot ${status}` }),
      busy && h(Spinner, { key: "busy", size: "sm" }),
      h("span", { className: "bd-conn-actions", key: "actions" },
        h("button", { type: "button", className: "bd-icon", title: t("db.newQuery"), onClick: (e) => { e.stopPropagation(); onNewQuery(conn.ref); } },
          h("i", { className: "bi bi-file-earmark-plus" })),
        conn.connected && h("button", { key: "reload", type: "button", className: "bd-icon", title: t("db.reloadTree"), onClick: (e) => { e.stopPropagation(); forgetTree(conn.ref); } },
          h("i", { className: "bi bi-arrow-clockwise" })),
        h("button", { key: "plug", type: "button", className: "bd-icon", title: conn.connected ? t("db.disconnect") : t("db.connect"),
          onClick: act(() => (conn.connected ? disconnect(conn.ref) : connect(conn.ref))) },
          h("i", { className: `bi bi-${conn.connected ? "plug-fill" : "plug"}` })),
        !fromVault && h("button", { key: "edit", type: "button", className: "bd-icon", title: t("db.edit"), onClick: (e) => { e.stopPropagation(); onEdit(conn); } },
          h("i", { className: "bi bi-pencil" }))),
    ),
    expanded && h(Children, { key: "tree", app, ref_: conn.ref, node: "", depth: 1, open, toggle, onSeeData, onMenu }),
    h("div", { key: "menu", ref: menuBox, className: "bd-menu-box" },
      h(ContextMenu, {
        open: menu.open, x: fit?.x ?? menu.x, y: fit?.y ?? menu.y, onClose: closeMenu,
        ariaLabel: conn.name, className: "bd-menu", items: menuItems,
      })),
  );
}

export function BancosPanel({ app, onNewQuery, onSeeData }) {
  const { t } = useI18n();
  const [open, setOpen] = useState(() => new Set());
  const toggle = (key, value) => setOpen((set) => {
    const next = new Set(set);
    if (value ?? !next.has(key)) next.add(key);
    else next.delete(key);
    return next;
  });

  const edit = async (existing = null) => {
    const saved = await openConnectionDialog({ t: app.t, existing, hasWorkspace: state.hasWorkspace });
    if (saved) await loadConnections();
  };

  const groups = [
    ["vault", t("db.groupVault")],
    ["project", t("db.groupProject")],
    ["global", t("db.groupGlobal")],
  ].map(([scope, label]) => [scope, label, state.connections.filter((c) => c.scope === scope)]);

  return h("div", { className: "bd-panel" },
    h("div", { className: "bd-head" },
      h("span", { className: "bd-title" }, t("db.title")),
      h(IconButton, { label: t("db.reload"), variant: "text", onClick: () => loadConnections() }, h("i", { className: "bi bi-arrow-clockwise" })),
      h(IconButton, { label: t("db.newConnection"), variant: "text", onClick: () => edit() }, h("i", { className: "bi bi-plus-lg" })),
    ),
    h("div", { className: "bd-body" },
      !state.loaded && h("p", { className: "bd-tree-note", key: "loading" }, h(Spinner, { size: "sm" })),
      state.error && h("p", { className: "bd-tree-note is-error", key: "error" }, state.error),
      state.vaultError && h("p", { className: "bd-tree-note is-error", key: "vault" }, t("db.vaultError", { error: state.vaultError })),
      state.loaded && !state.connections.length && h("div", { className: "bd-empty", key: "empty" },
        h("p", null, t("db.none")),
        h(Button, { variant: "tonal", onClick: () => edit() }, h("i", { className: "bi bi-plus-lg" }), ` ${t("db.newConnection")}`)),
      groups.map(([scope, label, items]) => items.length > 0 && h("section", { key: scope, className: "bd-group" },
        h("div", { className: "bd-group-label" }, label),
        h("ul", { className: "bd-tree" },
          items.map((conn) => h(ConnectionRow, { key: conn.ref, app, conn, open, toggle, onEdit: edit, onNewQuery, onSeeData }))))),
    ),
  );
}
