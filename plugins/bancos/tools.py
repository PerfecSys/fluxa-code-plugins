"""What Claude Code can do with the databases, through the editor's MCP server (the core's
routers/mcp.py; plugins.py collects agent_tools()).

- bancos_conexoes, bancos_estrutura: the connections and their schemas, tables, columns.
- bancos_consultar: only reading — every command must be one that reads (sqltools), and
  they run in a read-only transaction (Oracle/PostgreSQL/MySQL: SET TRANSACTION READ ONLY;
  SQLite: PRAGMA query_only), rolled back at the end. SQL Server has no read-only
  transaction: there the classification and the rollback are the guarantee. No question asked.
- bancos_executar: anything else; the assistant's panel asks the user first, with the SQL
  in front. On success it commits; on an error, nothing stays.
- bancos_plano: a command's execution plan, never running the command — Oracle's EXPLAIN
  PLAN writes only to PLAN_TABLE, in a transaction always rolled back (bancos_consultar's
  read-only one refuses it); PostgreSQL's and MySQL's EXPLAIN without ANALYZE, SQL Server's
  SHOWPLAN (the command compiles, never runs) and SQLite's EXPLAIN QUERY PLAN. One SELECT/WITH/INSERT/UPDATE/DELETE/MERGE only, so nothing can
  turn it into EXPLAIN ANALYZE (which runs the command).

Claude Code works on a connection of its own (not the user's session in the editor, whose
open transaction stays the user's), opened with the stored password — or the one the user
typed on connecting in this session of the editor.

A connection of the company's vault is another matter: there the assistant has an account of
its own, which the vault's administrator registered (the bundle's AI_USER, AI_PASSWORD — a
read-only account on masked views, say), and its session opens with that side alone — never
with the person's user and password. A vault connection with no account for the assistant is
one the AI doesn't reach, whatever the person can do in it.

The company's policy (the core's vault.policy()) adds three rules here: the assistants reach
only the vault's connections (assistant_connections: "vault" — never one the person set up by
hand, with their own password); every reading asks the person first (assistant_reads_ask:
read_only says no, so the assistant's panel asks); and a query gives at most so many rows
(assistant_max_rows). And each tool tells the editor what is worth noting of the call — the
connection, how many rows, whether the policy stopped it — for the vault's history: a
Result's or a ToolError's `facts`, never the SQL nor the rows.

For the extensions that keep sessions of their own on these connections (Relatórios,
Formulários): opening(conn) gives what opens a connection for whoever is asking — the person
(the editor's screens) or, under as_assistant() (a tool an assistant called), the assistant:
its side of a vault connection, and nothing where the vault or the policy keeps it out. With
reads_freely (a tool's read_only), row_cap(), note() and noted(), their tools follow the same
rules and leave the same record as these.
"""

import contextlib
import contextvars
import re
import threading
import time
import uuid
from typing import Any

from fastapi import HTTPException

from i18n import t
from routers.fs import _workspace_root

from . import engines, store
from .engines import DatabaseError, Session
from .sqltools import split

ROWS = 100       # rows a query brings back to Claude Code, unless it asks for others
MAX_ROWS = 1000
CELL = 300       # characters of a cell
OUTPUT_LINES = 200  # DBMS_OUTPUT lines per command

SESSIONS: dict[str, Session] = {}  # Claude Code's own connections
TYPED: dict[str, str] = {}  # passwords the user typed on connecting (backend.py), in memory only
_lock = threading.Lock()


class ToolError(Exception):
    """What the tool tells Claude Code went wrong (shown as the tool's error). blocked: the
    company's policy stopped it; facts: what is worth noting of the call (see Result)."""

    def __init__(self, message: str, blocked: bool = False, **facts: Any) -> None:
        super().__init__(message)
        self.blocked, self.facts = blocked, facts


class Result(str):
    """A tool's answer, with what is worth noting of the call for the company's vault's
    history — the connection, how many rows; the core's routers/mcp.py reads `facts`."""

    def __new__(cls, text: str, **facts: Any) -> "Result":
        self = super().__new__(cls, text)
        self.facts = facts
        return self


_noting: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar("bancos_tool_facts", default=None)


def _note(**facts: Any) -> None:
    box = _noting.get()
    if box is not None:
        box.update(facts)


def _noted(run):
    """A tool that gives its answer (or its error) with the facts noted while it ran."""
    def call(args: dict[str, Any]) -> str:
        facts: dict[str, Any] = {}
        token = _noting.set(facts)
        try:
            return Result(run(args), **facts)
        except ToolError as exc:
            exc.facts = {**facts, **exc.facts}
            raise
        finally:
            _noting.reset(token)
    return call


def _policy() -> dict[str, Any]:
    """The company's policy for this editor (the core's vault.policy()) — none in an editor
    from before it had one, or with no vault."""
    get = getattr(store._vault(), "policy", None)
    return get() if callable(get) else {}


def _vault_only() -> bool:
    return _policy().get("assistant_connections") == "vault"


VAULT_ONLY = ("The company's policy lets AI assistants reach only the connections of the company's vault, and "
              "\"{name}\" is one the user registered by hand. Don't ask for the password or for another way in — "
              "tell the user that this database is not open to assistants.")


def _resolve(name: str) -> dict[str, Any]:
    items = store.all_connections()
    wanted = (name or "").strip()
    vault_only = _vault_only()
    for c in items:
        if c["ref"] == wanted or c["name"].casefold() == wanted.casefold():
            _note(connection=c["name"], scope=c["scope"])
            if vault_only and not store.is_vault(c["ref"]):
                raise ToolError(VAULT_ONLY.format(name=c["name"]), blocked=True, reason="policy_vault_only")
            return c
    reachable = [c for c in items if not vault_only or store.is_vault(c["ref"])]
    names = ", ".join(f"\"{c['name']}\"" for c in reachable) or 'none — the user creates them in the Databases tab ("Bancos" in Portuguese)'
    raise ToolError(f"There is no connection \"{wanted}\". The connections are: {names}.")


def _workspace():
    try:
        return _workspace_root()
    except HTTPException:
        return None


def session_key(ref: str) -> str:
    if ref.startswith("project:"):
        root = _workspace()
        return f"{root.as_posix() if root else ''}|{ref}"
    return ref


def known_password(ref: str) -> str | None:
    """The connection's password without asking: stored, or typed on connecting in this
    session of the editor."""
    return store.get_secret(ref) or TYPED.get(session_key(ref))


NO_ASSISTANT = ("The connection \"{name}\" is of the company's vault, and its administrator registered no account "
                "for AI assistants in it: this database is not open to you. Don't ask for the password or for "
                "another way in — tell the user that access depends on the vault's administrator.")


VAULT_NOT_GIVEN = "The company's vault didn't give the connection \"{name}\": {error}"


# --- for the extensions that open sessions of their own ---------------------------------------

_side: contextvars.ContextVar[str] = contextvars.ContextVar("bancos_side", default="person")


def side() -> str:
    """For whom a connection is being opened now: "person" or "assistant"."""
    return _side.get()


@contextlib.contextmanager
def as_assistant():
    """While a tool an assistant called runs: what it opens is the assistant's."""
    token = _side.set("assistant")
    try:
        yield
    finally:
        _side.reset(token)


def reachable(conn: dict[str, Any]) -> None:
    """Raises ToolError (blocked, with the facts) when whoever is asking — side() — may not
    reach `conn`: an assistant, on a vault connection with no account of its own, or on a
    connection of the person's own under a policy that keeps the assistants to the vault's.

    It asks the vault nothing — what its list and the policy already say — so it is checked at
    every call, a session open or not: a rule the company changes holds at the next one."""
    if side() != "assistant":
        return
    if store.is_vault(conn["ref"]):
        if not conn.get("assistant"):
            raise ToolError(NO_ASSISTANT.format(name=conn["name"]), blocked=True, connection=conn["name"],
                            scope=conn["scope"], reason="no_assistant_account")
    elif _vault_only():
        raise ToolError(VAULT_ONLY.format(name=conn["name"]), blocked=True, connection=conn["name"],
                        scope=conn["scope"], reason="policy_vault_only")


def opening(conn: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
    """What opens `conn` (one of store.all_connections()) for whoever is asking — side() — as
    (the connection's settings, its password; None: not known, ask the person to connect).

    A vault connection is read from the vault now, that side of it: the person's for the
    person, the assistant's for an assistant. Raises ToolError as reachable() does, or when
    the vault doesn't give the connection."""
    reachable(conn)
    role = side()
    if store.is_vault(conn["ref"]):
        try:
            return store.vault_side(conn["ref"], role)
        except HTTPException as exc:
            if role == "assistant" and exc.status_code == 403:
                raise ToolError(NO_ASSISTANT.format(name=conn["name"]), blocked=True, connection=conn["name"],
                                scope=conn["scope"], reason="no_assistant_account") from exc
            # the person reads it on an extension's screen; an assistant, as the tool's answer
            said = (t("bancos.vaultNotGiven", name=conn["name"], error=exc.detail) if role == "person"
                    else VAULT_NOT_GIVEN.format(name=conn["name"], error=exc.detail))
            raise ToolError(said, connection=conn["name"], scope=conn["scope"]) from exc
    return conn, known_password(conn["ref"])


def row_cap(own: int) -> int:
    """How many rows a tool shows an assistant: its own number, or the company's limit when
    that is lower."""
    cap = int(_policy().get("assistant_max_rows") or 0)
    return min(own, cap) if cap else own


def _vault_session(conn: dict[str, Any]) -> Session:
    """The assistant's own session on a vault connection: its side of the bundle, read from
    the vault now (the vault's history records that the assistant took it)."""
    if not conn.get("assistant"):
        raise ToolError(NO_ASSISTANT.format(name=conn["name"]), blocked=True, reason="no_assistant_account")
    try:
        info, password = store.vault_side(conn["ref"], "assistant")
    except HTTPException as exc:
        if exc.status_code == 403:
            raise ToolError(NO_ASSISTANT.format(name=conn["name"]), blocked=True, reason="no_assistant_account") from exc
        raise ToolError(VAULT_NOT_GIVEN.format(name=conn["name"], error=exc.detail)) from exc
    try:
        return engines.open_session({**info, "autocommit": False}, password, _workspace())
    except DatabaseError as exc:
        raise ToolError(f"Couldn't connect to \"{conn['name']}\" with the assistants' account: {exc}") from exc


def _session(conn: dict[str, Any]) -> Session:
    key = session_key(conn["ref"])
    if store.is_vault(conn["ref"]) and not conn.get("assistant"):
        # checked at every call, a session open or not: the vault's administrator took the
        # assistants' account away
        raise ToolError(NO_ASSISTANT.format(name=conn["name"]), blocked=True, reason="no_assistant_account")
    with _lock:
        session = SESSIONS.get(key)
        if session is not None:
            return session
        if store.is_vault(conn["ref"]):
            session = SESSIONS[key] = _vault_session(conn)
            return session
        password = known_password(conn["ref"])
        if conn["kind"] != "sqlite" and not password:
            raise ToolError(f"The connection \"{conn['name']}\" asks for a password and it isn't stored. Ask the "
                            "user to connect to it in the editor (the Databases tab, \"Bancos\" in Portuguese) and try again.")
        try:
            session = engines.open_session({**conn, "autocommit": False}, password, _workspace())
        except DatabaseError as exc:
            raise ToolError(f"Couldn't connect to \"{conn['name']}\": {exc}") from exc
        SESSIONS[key] = session
        return session


def forget(ref: str) -> None:
    """The connection changed or went away: Claude Code's session of it closes too."""
    with _lock:
        session = SESSIONS.pop(session_key(ref), None)
    if session is not None:
        session.close()


def _cell(value: Any) -> str:
    if value is None:
        return "NULL"
    text = str(value).replace("\r", " ").replace("\n", " ").replace("|", "\\|")
    return text if len(text) <= CELL else text[:CELL] + "…"


def _report(results: list[dict[str, Any]], limit: int) -> str:
    """The results as Claude Code reads them: a table per query, a line per change."""
    out = []
    for i, r in enumerate(results, 1):
        head = f"Statement {i}: {r['sql'].splitlines()[0][:80]}"
        if r.get("error"):
            out.append(f"{head}\nERROR: {r['error']}")
        elif r.get("columns"):
            rows = r["rows"]
            cols = [c["name"] for c in r["columns"]]
            table = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
            table += ["| " + " | ".join(_cell(v) for v in row) + " |" for row in rows]
            more = f" (only the first {limit}; there are more — ask for more rows or filter)" if r.get("more") else ""
            out.append(f"{head}\n{len(rows)} row(s){more}:\n" + "\n".join(table))
        elif r.get("rowcount") is not None and r["kind"] != "ddl":
            out.append(f"{head}\n{r['rowcount']} row(s) changed.")
        else:
            out.append(f"{head}\nExecuted.")
        if r.get("output"):  # what the PL/SQL printed (DBMS_OUTPUT)
            lines = r["output"]
            cut = f"\n… (+{len(lines) - OUTPUT_LINES} lines)" if len(lines) > OUTPUT_LINES else ""
            out[-1] += "\nDBMS_OUTPUT:\n" + "\n".join(lines[:OUTPUT_LINES]) + cut
    return "\n\n".join(out)


def _statements(conn: dict[str, Any], sql: str):
    statements = split(sql or "", conn["kind"])
    if not statements:
        raise ToolError("There is no SQL statement to run.")
    return statements


# --- the tools -------------------------------------------------------------------------

def connections(_args: dict[str, Any]) -> str:
    items = store.all_connections()
    if not items:
        return "No connection is set up. The user creates them in the editor's Databases tab (\"Bancos\" in Portuguese)."
    vault_only = _vault_only()
    lines = [_vault_line(c) if store.is_vault(c["ref"]) else
             f"- \"{c['name']}\" — {engines_label(c['kind'])}"
             f"{', of the project' if c['scope'] == 'project' else ', global'}"
             + (": NOT open to AI assistants (the company's policy opens only the vault's)" if vault_only else
                f"{', user ' + c['user'] if c.get('user') else ''}"
                f"{'' if c.get('hasPassword') or c['kind'] == 'sqlite' else ' (password not stored)'}") for c in items]
    return "The editor's database connections (give the name as \"conexao\"):\n" + "\n".join(lines)


def _vault_line(c: dict[str, Any]) -> str:
    where = c.get("environment") or ""
    reach = ("you sign in with the assistants' own account" if c.get("assistant")
             else "NOT open to AI assistants (no account of yours registered)")
    return (f"- \"{c['name']}\" — {engines_label(c['kind'])}, of the company's vault"
            f"{', ' + where if where else ''}: {reach}")


def engines_label(kind: str) -> str:
    return {"oracle": "Oracle", "postgres": "PostgreSQL", "mysql": "MySQL", "mssql": "SQL Server",
            "sqlite": "SQLite"}[kind]


def structure(args: dict[str, Any]) -> str:
    conn = _resolve(args.get("conexao", ""))
    session = _session(conn)
    schema, table = (args.get("esquema") or "").strip(), (args.get("tabela") or "").strip()
    try:
        schemas = engines.tree(session, "")
        if not schema:
            schema = schemas[0]["label"] if schemas else ""
        match = next((s for s in schemas if s["label"].casefold() == schema.casefold()), None)
        if match is None:
            return f"There is no schema \"{schema}\". Schemas: " + ", ".join(s["label"] for s in schemas)
        tables, views = (engines.tree(session, g["id"]) for g in engines.tree(session, match["id"]))
        if not table:
            others = [s["label"] for s in schemas if s is not match]
            return (f"Schema {match['label']} ({engines_label(conn['kind'])}).\n"
                    f"Tables: {', '.join(t['label'] for t in tables) or '(none)'}\n"
                    f"Views: {', '.join(v['label'] for v in views) or '(none)'}"
                    + (f"\nOther schemas: {', '.join(others)}" if others else ""))
        obj = next((t for t in tables + views if t["label"].casefold() == table.casefold()), None)
        if obj is None:
            return f"There is no \"{table}\" in {match['label']}. Tables: " + ", ".join(t["label"] for t in tables)
        cols = engines.tree(session, obj["id"])
        lines = [f"- {c['label']} {c['dataType']}{' NOT NULL' if c['notNull'] else ''}{' (key)' if c['key'] else ''}"
                 for c in cols]
        return f"{match['label']}.{obj['label']} ({'view' if obj['type'] == 'view' else 'table'}):\n" + "\n".join(lines)
    finally:
        with session.lock:
            session.db.rollback()


def query(args: dict[str, Any]) -> str:
    conn = _resolve(args.get("conexao", ""))
    statements = _statements(conn, args.get("sql", ""))
    writes = [s for s in statements if s.kind != "read"]
    if writes:
        raise ToolError("bancos_consultar only reads (SELECT, WITH, EXPLAIN…). To change data or the "
                        "structure use bancos_executar — the user approves it in the editor. Statement: "
                        + writes[0].text.splitlines()[0][:120])
    cap = int(_policy().get("assistant_max_rows") or 0) or MAX_ROWS  # the company's limit, when it set one
    limit = max(1, min(int(args.get("linhas") or ROWS), MAX_ROWS, cap))
    session = _session(conn)
    for attempt in range(3):
        engines.read_only(session, True)
        try:
            results = engines.run(session, statements, page=limit)
        finally:
            engines.end_transaction(session, commit=False)
            engines.read_only(session, False)
        # Oracle: a read-only transaction just after DDL on a table (say, Claude Code created
        # it a moment ago) gets ORA-01466 — the DDL's time is kept to the second; a moment
        # later the same read goes through.
        if attempt == 2 or conn["kind"] != "oracle" or not any("ORA-01466" in (r.get("error") or "") for r in results):
            break
        time.sleep(1.5)
    text = _report(results, limit)
    _note(statements=len(statements), rows=sum(len(r.get("rows") or []) for r in results))
    if any(r.get("error") for r in results):
        raise ToolError(text)
    return text


def execute(args: dict[str, Any]) -> str:
    conn = _resolve(args.get("conexao", ""))
    statements = _statements(conn, args.get("sql", ""))
    session = _session(conn)
    engines.read_only(session, False)
    results = engines.run(session, statements, page=ROWS)
    failed = any(r.get("error") for r in results)
    engines.end_transaction(session, commit=not failed)
    _note(statements=len(statements), committed=not failed)
    text = _report(results, ROWS)
    if failed:
        raise ToolError(text + "\n\nNothing was saved (rollback).")
    return text + "\n\nChanges saved (commit)."


PLANNABLE = re.compile(r"\s*\(*\s*(SELECT|WITH|INSERT|UPDATE|DELETE|MERGE)\b", re.IGNORECASE)


def plan(args: dict[str, Any]) -> str:
    conn = _resolve(args.get("conexao", ""))
    statements = _statements(conn, args.get("sql", ""))
    if len(statements) != 1:
        raise ToolError("bancos_plano explains one statement at a time.")
    text = statements[0].text
    if not PLANNABLE.match(text):
        raise ToolError("bancos_plano explains SELECT, WITH, INSERT, UPDATE, DELETE or MERGE (without EXPLAIN "
                        "in front: the tool adds it). Statement: " + text.splitlines()[0][:120])
    session = _session(conn)
    if conn["kind"] == "oracle":
        sid = f"ce{uuid.uuid4().hex[:12]}"
        with session.lock:
            session.db.rollback()
            cur = session.db.cursor()
            try:
                cur.execute(f"EXPLAIN PLAN SET STATEMENT_ID = '{sid}' FOR {text}")
                cur.execute("SELECT plan_table_output FROM TABLE(DBMS_XPLAN.DISPLAY('PLAN_TABLE', :1, 'TYPICAL'))", [sid])
                lines = [row[0] for row in cur.fetchall()]
            except Exception as exc:  # noqa: BLE001 — what Oracle said
                raise ToolError(f"Oracle didn't explain the statement: {engines.friendly(exc)}") from exc
            finally:
                cur.close()
                session.db.rollback()  # PLAN_TABLE keeps nothing
    elif conn["kind"] == "mssql":
        # SHOWPLAN_TEXT on: the batches that follow compile and give their plan, never run
        with session.lock:
            session.db.rollback()
            cur = session.db.cursor()
            try:
                cur.execute("SET SHOWPLAN_TEXT ON")
                try:
                    cur.execute(text)
                    lines = []
                    while True:
                        if cur.description:
                            lines += [str(row[0]) for row in cur.fetchall()]
                        if not cur.nextset():
                            break
                finally:
                    cur.execute("SET SHOWPLAN_TEXT OFF")
            except Exception as exc:  # noqa: BLE001 — what SQL Server said
                raise ToolError(f"SQL Server didn't explain the statement: {engines.friendly(exc)}") from exc
            finally:
                cur.close()
                session.db.rollback()
    else:
        prefix = {"sqlite": "EXPLAIN QUERY PLAN ", "mysql": "EXPLAIN FORMAT=TREE "}.get(conn["kind"], "EXPLAIN ")
        engines.read_only(session, True)
        try:
            with session.lock:
                cur = session.db.cursor()
                try:
                    cur.execute(prefix + text)
                    rows = cur.fetchall()
                except Exception as exc:  # noqa: BLE001
                    raise ToolError(f"The database didn't explain the statement: {engines.friendly(exc)}") from exc
                finally:
                    cur.close()
        finally:
            engines.end_transaction(session, commit=False)
            engines.read_only(session, False)
        lines = [" | ".join(str(v) for v in row) for row in rows]
    return "Execution plan (the statement was not run):\n" + "\n".join(lines)


CONNECTION = {"type": "string", "description": "The connection's name (see bancos_conexoes)."}


def _reads(_args: dict[str, Any]) -> bool:
    """Whether a tool that only reads goes ahead without asking: yes — unless the company's
    policy says every reading of a database by an assistant asks the person first."""
    return not _policy().get("assistant_reads_ask")


# their public names, for the other extensions' tools
reads_freely, note, noted = _reads, _note, _noted


def agent_tools() -> list[dict[str, Any]]:
    return [{**tool, "run": _noted(tool["run"])} for tool in _tools()]


def _tools() -> list[dict[str, Any]]:
    return [
        {"name": "bancos_conexoes", "read_only": True, "run": connections,
         "description": "Lists the database connections set up in the editor (Oracle, PostgreSQL, "
                        "MySQL, SQL Server, SQLite). Use it before the other bancos_* tools.",
         "input": {"type": "object", "properties": {}}},
        {"name": "bancos_estrutura", "read_only": _reads, "run": structure,
         "description": "A database's structure: with no schema or table, the schemas and the tables/views of the "
                        "user's schema; with a table, its columns (type, NOT NULL, key).",
         "input": {"type": "object", "required": ["conexao"], "properties": {
             "conexao": CONNECTION,
             "esquema": {"type": "string", "description": "The schema (optional; default: the user's)."},
             "tabela": {"type": "string", "description": "A table or view (optional)."}}}},
        {"name": "bancos_consultar", "read_only": _reads, "run": query,
         "description": "Runs SQL that only reads (SELECT, WITH, EXPLAIN) in a read-only transaction and "
                        "gives the rows back as a table. Several statements separated by ; run in order. "
                        "Use the database's dialect (Oracle: FETCH FIRST n ROWS ONLY; SQL Server: TOP n; "
                        "MySQL: LIMIT n; no ; inside blocks). "
                        "For the execution plan use bancos_plano (in Oracle, EXPLAIN PLAN doesn't run here).",
         "input": {"type": "object", "required": ["conexao", "sql"], "properties": {
             "conexao": CONNECTION,
             "sql": {"type": "string", "description": "The SQL."},
             "linhas": {"type": "integer", "description": f"The most rows per query (default {ROWS}, up to {MAX_ROWS})."}}}},
        {"name": "bancos_plano", "read_only": _reads, "run": plan,
         "description": "A statement's execution plan, without running it: Oracle (EXPLAIN PLAN + "
                        "DBMS_XPLAN), PostgreSQL (EXPLAIN), MySQL (EXPLAIN FORMAT=TREE), SQL Server "
                        "(SHOWPLAN_TEXT) and SQLite (EXPLAIN QUERY PLAN). One SELECT, WITH, "
                        "INSERT, UPDATE, DELETE or MERGE, without EXPLAIN in front.",
         "input": {"type": "object", "required": ["conexao", "sql"], "properties": {
             "conexao": CONNECTION,
             "sql": {"type": "string", "description": "The statement to explain."}}}},
        {"name": "bancos_executar", "read_only": False, "run": execute,
         "description": "Runs SQL that changes data or the structure (INSERT, UPDATE, DELETE, MERGE, CREATE, "
                        "ALTER, DROP, PL/SQL blocks). The user sees the SQL and approves it in the editor first. "
                        "If everything goes well, it commits; if a statement fails, all are rolled back. In Oracle, "
                        "separate PL/SQL blocks with a line of only /; in SQL Server, batches with a line of only GO; "
                        "in MySQL, routines between DELIMITER $$ and DELIMITER ;.",
         "input": {"type": "object", "required": ["conexao", "sql"], "properties": {
             "conexao": CONNECTION,
             "sql": {"type": "string", "description": "The SQL."}}}},
    ]
