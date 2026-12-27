"""Bancos: databases in the editor — connections (store.py), sessions and queries
(engines.py), the commands of a .sql file (sqltools.py). Served at /api/plugins/bancos.

A session is an open connection, kept until the user disconnects (or the editor closes):
its transaction stays open between runs, as in SQL Developer, until Commit or Rollback.
"""

import re
import threading
import unicodedata
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel

from routers.fs import _resolve_within_root, _workspace_root
from i18n import add_folder, http_error

from . import carga, engines, store, tools
from .engines import DatabaseError, Session
from .sqltools import classify, split, statement_at
from .tools import agent_tools  # noqa: F401 — Claude Code's tools (plugins.py collects them)

add_folder(Path(__file__).resolve().parent / "locales")  # this plugin's messages (i18n)

router = APIRouter()


SESSIONS: dict[str, Session] = {}
_sessions_lock = threading.Lock()


def _workspace() -> Path | None:
    try:
        return _workspace_root()
    except HTTPException:
        return None


_key = tools.session_key  # a project's connection is that folder's: the same id elsewhere is another


def _session(ref: str) -> Session | None:
    return SESSIONS.get(_key(ref))


def _require(ref: str) -> Session:
    session = _session(ref)
    if session is None:
        raise http_error(409, "bancos.connectFirst")
    return session


def _status(ref: str) -> dict[str, Any]:
    session = _session(ref)
    if session is None:
        return {"connected": False}
    return {"connected": True, "dirty": session.dirty, "running": session.running,
            "version": session.version, "user": session.user, "autocommit": session.autocommit}


def _close(ref: str, commit: bool = False) -> None:
    with _sessions_lock:
        session = SESSIONS.pop(_key(ref), None)
    if session is not None:
        session.close(commit=commit)


# --- connections -----------------------------------------------------------------------

class SaveBody(BaseModel):
    scope: Literal["global", "project"]
    connection: dict[str, Any]
    password: str | None = None  # None: keep the stored one; "": forget it


def _drop_vault_sessions(still: set[str]) -> None:
    """The vault's connections that are no longer the person's (out of the group, the editor
    disconnected from the vault): their sessions close — the person's and the assistants'."""
    for sessions, lock in ((SESSIONS, _sessions_lock), (tools.SESSIONS, tools._lock)):
        with lock:
            gone = [key for key in sessions if store.is_vault(key) and key not in still]
            closing = [sessions.pop(key) for key in gone]
        for session in closing:
            session.close()


@router.get("/connections")
def list_connections():
    found = store.all_connections()
    vault_error = store.vault_connections()[1]
    if vault_error is None:  # a vault out of reach closes nothing: it may come back
        _drop_vault_sessions({c["ref"] for c in found if c["scope"] == store.VAULT})
    items = [{**c, **_status(c["ref"])} for c in found]
    return {"connections": items, "hasWorkspace": store.has_workspace(), "projectFile": store.project_file(),
            "vaultError": vault_error}


@router.post("/connections")
def create_connection(body: SaveBody):
    if body.scope == "project" and not store.has_workspace():
        raise http_error(400, "bancos.openFolderForProject")
    return store.save(body.scope, body.connection, password=body.password)


@router.put("/connections/{ref}")
def update_connection(ref: str, body: SaveBody):
    if store.is_vault(ref):
        raise http_error(400, "bancos.vaultManaged")
    session = _session(ref)
    if session is not None and session.dirty:
        raise http_error(409, "bancos.uncommitted")
    _close(ref)  # it reconnects with the new settings
    tools.forget(ref)
    return store.save(body.scope, body.connection, ref=ref, password=body.password)


@router.delete("/connections/{ref}")
def delete_connection(ref: str):
    if store.is_vault(ref):
        raise http_error(400, "bancos.vaultManaged")
    _close(ref)
    tools.forget(ref)
    store.delete(ref)
    return {"ok": True}


class TestBody(BaseModel):
    ref: str | None = None
    connection: dict[str, Any] | None = None  # the form as it is (not saved yet)
    password: str | None = None


@router.post("/test")
def test_connection(body: TestBody):
    if not body.connection and store.is_vault(body.ref):
        info, password = store.vault_side(body.ref, "person")
    else:
        info = store.clean(body.connection) if body.connection else store.get(body.ref or "")
        password = body.password if body.password else (store.get_secret(body.ref) if body.ref else None)
    try:
        session = engines.open_session(info, password, _workspace())
    except DatabaseError as exc:
        return {"ok": False, "error": str(exc)}
    session.close()
    return {"ok": True, "version": session.version, "user": session.user}


# --- sessions --------------------------------------------------------------------------

class ConnectBody(BaseModel):
    ref: str
    password: str | None = None
    remember: bool = False  # keep the password typed now (if the connection saves passwords)


@router.post("/connect")
def connect(body: ConnectBody):
    if _session(body.ref) is not None:
        return _status(body.ref)
    if store.is_vault(body.ref):
        # the person's side, asked of the vault now: its history has who took the credential
        info, password = store.vault_side(body.ref, "person")
    else:
        info = store.get(body.ref)
        password = body.password or store.get_secret(body.ref)
    if not password and info["kind"] != "sqlite":
        raise http_error(428, "bancos.password")
    try:
        session = engines.open_session(info, password, _workspace())
    except DatabaseError as exc:
        raise HTTPException(400, str(exc)) from exc
    if body.password and body.remember and info.get("savePassword"):
        store.set_secret(body.ref, body.password)
    if body.password and not store.is_vault(body.ref):
        tools.TYPED[_key(body.ref)] = body.password  # Claude Code's own session opens with it too
    with _sessions_lock:
        SESSIONS[_key(body.ref)] = session
    return _status(body.ref)


class RefBody(BaseModel):
    ref: str
    commit: bool = False


@router.post("/disconnect")
def disconnect(body: RefBody):
    _close(body.ref, commit=body.commit)
    return {"connected": False}


@router.get("/status")
def status():
    return {c["ref"]: _status(c["ref"]) for c in store.all_connections()}


@router.get("/tree")
def tree(ref: str = Query(...), node: str = Query("")):
    try:
        return {"children": engines.tree(_require(ref), node)}
    except DatabaseError as exc:
        raise HTTPException(400, str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 — what the database said about the catalog
        raise HTTPException(400, engines.friendly(exc)) from exc


class RunBody(BaseModel):
    ref: str
    sql: str                             # the whole file, as it is in the editor
    cursor: int | None = None            # the cursor's offset: the command under it runs
    selection: tuple[int, int] | None = None  # or the selected text (its commands, in order)
    all: bool = False                    # or every command of the file
    confirmed: bool = False              # the user already said yes to the changes
    page: int = engines.PAGE


@router.post("/run")
def run(body: RunBody):
    session = _require(body.ref)
    info = store.get(body.ref)
    dialect = info["kind"]
    if body.selection and body.selection[1] > body.selection[0]:
        start, end = body.selection
        statements = split(body.sql[start:end], dialect)
        for st in statements:
            st.start += start
            st.end += start
    else:
        statements = split(body.sql, dialect)
        if not body.all:
            one = statement_at(statements, body.cursor or 0)
            statements = [one] if one else []
    if not statements:
        raise http_error(400, "bancos.nothingToRun")
    changes = [s for s in statements if s.kind in ("write", "ddl")]
    if changes and info.get("confirmWrites") and not body.confirmed:
        return {"confirm": [{"kind": s.kind, "sql": s.text[:300]} for s in changes]}
    results = engines.run(session, statements, page=max(1, min(body.page, 5000)))
    return {"results": results, **_status(body.ref)}


class SplitBody(BaseModel):
    sql: str
    dialect: Literal["oracle", "postgres", "mysql", "mssql", "sqlite"]


@router.post("/split")
def split_commands(body: SplitBody):
    """Where each command of a text is (its ";" or "/" up to stop) and which ones are PL/SQL
    or a trigger — for the formatter, which only touches the others."""
    return {"statements": [{"start": s.start, "end": s.end, "stop": s.stop, "block": s.block}
                           for s in split(body.sql, body.dialect)]}


class ExportBody(BaseModel):
    ref: str
    sql: str                      # the query of a result (its "query")
    path: str                     # in the project folder; ".csv" added when missing
    separator: Literal[";", ",", "\t"] = ";"
    decimalComma: bool = False
    overwrite: bool = False


@router.post("/export")
def export(body: ExportBody):
    """A result, whole, into a CSV in the project: the query runs again (the grid holds only
    the rows read so far). An existing file is replaced only with overwrite — the editor asks."""
    session = _require(body.ref)
    if classify(body.sql, store.get(body.ref)["kind"]) != "read":
        raise http_error(400, "bancos.exportQueryOnly")
    name = body.path.strip()
    if not name:
        raise http_error(400, "bancos.fileName")
    if not name.lower().endswith(".csv"):
        name += ".csv"
    root = _workspace_root()
    out = _resolve_within_root(name)
    rel = out.relative_to(root).as_posix()
    if out.is_dir():
        raise http_error(400, "bancos.isFolder", path=rel)
    if out.exists() and not body.overwrite:
        raise HTTPException(409, rel)
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        rows = engines.export_csv(session, body.sql, out, body.separator, body.decimalComma)
    except PermissionError:
        raise http_error(423, "bancos.closeFile", name=out.name) from None
    except DatabaseError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"path": rel, "rows": rows}


class FetchBody(BaseModel):
    ref: str
    cursor: str
    page: int = engines.PAGE


@router.post("/fetch")
def fetch(body: FetchBody):
    try:
        return engines.fetch(_require(body.ref), body.cursor, max(1, min(body.page, 5000)))
    except DatabaseError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/commit")
def commit(body: RefBody):
    try:
        engines.end_transaction(_require(body.ref), commit=True)
    except DatabaseError as exc:
        raise HTTPException(400, str(exc)) from exc
    return _status(body.ref)


@router.post("/rollback")
def rollback(body: RefBody):
    try:
        engines.end_transaction(_require(body.ref), commit=False)
    except DatabaseError as exc:
        raise HTTPException(400, str(exc)) from exc
    return _status(body.ref)


class QueryFileBody(BaseModel):
    ref: str
    hint: str = "Ctrl+Enter runs the statement at the cursor (or the selection); Ctrl+Shift+Enter, the whole file."


@router.post("/query-file")
def query_file(body: QueryFileBody):
    """The connection's query file in the project (.fluxa-code/consultas/<name>.sql),
    made the first time with a line on how to run it (hint: in the interface's language)."""
    info = store.get(body.ref)
    plain = unicodedata.normalize("NFKD", info["name"]).encode("ascii", "ignore").decode()
    name = re.sub(r"[^a-z0-9]+", "-", plain.lower()).strip("-")[:40] or "consulta"
    rel = f"{store.project_dir()}/consultas/{name}.sql"
    path = _workspace_root() / rel
    created = not path.exists()
    if created:
        path.parent.mkdir(parents=True, exist_ok=True)
        hint = " ".join(body.hint.split())[:300]  # one comment line
        path.write_text(f"-- {info['name']}\n-- {hint}\n\n", encoding="utf-8")
    return {"path": rel, "created": created}


@router.post("/cancel")
def cancel(body: RefBody):
    session = _session(body.ref)
    return {"cancelled": bool(session and engines.cancel(session))}


# --- loading a CSV into a table (carga.py) ----------------------------------------------

UPLOADS = "bancos-cargas"   # beside config.json: a file chosen outside the project, while it loads
CSV_FILES = (".csv", ".tsv", ".txt")
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build"}


def _uploads() -> Path:
    return store._config_dir() / UPLOADS


def _csv_source(source: str) -> Path:
    """"upload:<id>" (sent from outside the project) or a path in the project."""
    if source.startswith("upload:"):
        name = source.removeprefix("upload:")
        if not re.fullmatch(r"[0-9a-f]{32}", name):
            raise http_error(400, "fs.badPath")
        path = _uploads() / f"{name}.csv"
    else:
        path = _resolve_within_root(source)
    if not path.is_file():
        raise http_error(404, "fs.fileNotFound")
    return path


@router.get("/csv/files")
def csv_files():
    """The project's CSV files (dot folders, dependencies and builds left out), the newest first."""
    root = _workspace()
    found: list[tuple[float, str]] = []
    if root is not None:
        stack = [root]
        while stack and len(found) < 500:
            folder = stack.pop()
            try:
                entries = list(folder.iterdir())
            except OSError:
                continue
            for entry in entries:
                if entry.name.startswith(".") or entry.name in SKIP_DIRS:
                    continue
                if entry.is_dir():
                    if not (entry.is_symlink() or entry.is_junction()):  # a link to a folder above has no end
                        stack.append(entry)
                elif entry.suffix.lower() in CSV_FILES:
                    found.append((entry.stat().st_mtime, entry.relative_to(root).as_posix()))
    return {"files": [path for _, path in sorted(found, reverse=True)]}


@router.post("/csv/upload")
async def csv_upload(request: Request):
    """A file from outside the project, kept until it is loaded (or the next upload, a day later)."""
    import time
    import uuid
    folder = _uploads()
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.glob("*.csv"):
        if time.time() - old.stat().st_mtime > 86400:
            old.unlink(missing_ok=True)
    name = uuid.uuid4().hex
    with open(folder / f"{name}.csv", "wb") as f:
        async for chunk in request.stream():
            f.write(chunk)
    return {"source": f"upload:{name}"}


class CsvPreviewBody(BaseModel):
    source: str
    encoding: str | None = None
    separator: str | None = None


@router.post("/csv/preview")
def csv_preview(body: CsvPreviewBody):
    try:
        return carga.preview(_csv_source(body.source), body.encoding or None, body.separator or None)
    except LookupError:
        raise http_error(400, "bancos.load.encoding", encoding=body.encoding) from None


class CsvLoadBody(BaseModel):
    ref: str
    table: str            # the tree node of the table ("o:…")
    source: str
    encoding: str
    separator: str
    header: bool = True
    decimalComma: bool = True
    empty: bool = False   # DELETE FROM the table first (in the same transaction)
    mapping: dict[str, int]  # column name → the field's index


@router.post("/csv/load")
def csv_load(body: CsvLoadBody):
    session = _require(body.ref)
    if not body.table.startswith("o:"):
        raise http_error(400, "bancos.unknownNode")
    schema, table = engines._dec(body.table[2:])
    columns = [c for c in engines.tree(session, body.table) if c["label"] in body.mapping]
    if not columns:
        raise http_error(400, "bancos.load.noColumns")
    path = _csv_source(body.source)
    try:
        done = carga.load(session, schema, table, columns, path, body.encoding, body.separator, body.header,
                          body.decimalComma, [body.mapping[c["label"]] for c in columns], body.empty)
    except DatabaseError as exc:
        raise HTTPException(400, str(exc)) from exc
    if body.source.startswith("upload:"):
        path.unlink(missing_ok=True)
    return {**done, **_status(body.ref)}


@router.get("/csv/progress")
def csv_progress(ref: str = Query(...)):
    session = _session(ref)
    return {"rows": session.progress if session else 0, "running": bool(session and session.running)}
