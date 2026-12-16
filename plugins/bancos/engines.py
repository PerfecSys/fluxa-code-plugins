"""Talking to each database: open, run, page through rows, cancel, commit or roll back, and
the structure for the tree (schemas → tables/views → columns).

Oracle through python-oracledb in thin mode (no Oracle Client), PostgreSQL through pg8000,
MySQL/MariaDB through PyMySQL, SQL Server through python-tds (all pure Python), SQLite
through the standard library — all go inside the exe. The drivers block, so every call runs
in FastAPI's thread pool; a session takes one command at a time (its lock), and cancel()
works from another thread while one runs.

MySQL and SQL Server read one result at a time per connection: a result still being paged
closes when the next command runs (release()), and the tree reads the catalog through a
second connection of the session (meta), so it never closes the user's result.
"""

import base64
import csv
import datetime
import decimal
import json
import os
import re
import socket
import sqlite3
import ssl
import struct
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import certifi
import oracledb
import pg8000.dbapi
import pymysql
import pymysql.cursors
import pytds

from i18n import http_error, t

from .sqltools import Statement

oracledb.defaults.fetch_lobs = False  # CLOB as text, BLOB as bytes: no LOB objects to read later
PAGE = 200            # rows per page in the grid
EXPORT_PAGE = 2000    # rows per fetch when writing a CSV
TEXT_LIMIT = 20_000   # a cell longer than this is cut (the grid isn't a text viewer)
CONNECT_TIMEOUT = 15  # seconds


class DatabaseError(Exception):
    """What the database said, ready to show."""


def friendly(exc: Exception) -> str:
    text = str(exc).strip()
    if isinstance(exc, pymysql.err.MySQLError) and len(exc.args) == 2 and isinstance(exc.args[0], int):
        return f"{exc.args[1]} ({t('bancos.code', code=exc.args[0])})"
    if isinstance(exc, pytds.tds_base.Error) and getattr(exc, "text", None):
        number = getattr(exc, "number", None)
        return exc.text + (f" ({t('bancos.code', code=number)})" if number else "")
    if isinstance(exc, pg8000.dbapi.DatabaseError) and exc.args and isinstance(exc.args[0], dict):
        info = exc.args[0]
        text = f"{info.get('M', text)}" + (f" ({t('bancos.code', code=info['C'])})" if info.get("C") else "")
        if info.get("P"):
            text += f" — {t('bancos.position', position=info['P'])}"
    return text or exc.__class__.__name__


# --- values for the browser -------------------------------------------------------------

def cell(value: Any) -> Any:
    """A value the grid can show (JSON): exact numbers stay exact, as text."""
    if value is None or isinstance(value, (bool, str)):
        return value[:TEXT_LIMIT] + "…" if isinstance(value, str) and len(value) > TEXT_LIMIT else value
    if isinstance(value, int):
        return value if abs(value) < 2**53 else str(value)
    if isinstance(value, float):
        return value if value == value and value not in (float("inf"), float("-inf")) else str(value)
    if isinstance(value, decimal.Decimal):
        return str(value)
    if isinstance(value, (datetime.datetime, datetime.date, datetime.time)):
        return value.isoformat(sep=" ") if isinstance(value, datetime.datetime) else value.isoformat()
    if isinstance(value, (bytes, bytearray, memoryview)):
        raw = bytes(value)
        return f"0x{raw[:32].hex().upper()}{'…' if len(raw) > 32 else ''} ({len(raw)} bytes)"
    if isinstance(value, (list, tuple, dict)):
        return json.dumps(value, ensure_ascii=False, default=str)[:TEXT_LIMIT]
    return str(value)[:TEXT_LIMIT]


def rows_out(rows: list) -> list[list[Any]]:
    return [[cell(v) for v in row] for row in rows]


def plain(value: Any, decimal_comma: bool = False) -> str:
    """A value as a CSV holds it: whole (no cut like the grid's), "" for NULL; with
    decimal_comma, 12.5 as 12,5 — what Excel in Portuguese reads as a number."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (float, decimal.Decimal)):
        text = format(value, "f") if isinstance(value, decimal.Decimal) else repr(value)
        return text.replace(".", ",") if decimal_comma else text
    if isinstance(value, datetime.datetime):
        return value.isoformat(sep=" ")
    if isinstance(value, (datetime.date, datetime.time)):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray, memoryview)):
        return f"0x{bytes(value).hex().upper()}"
    if isinstance(value, (list, tuple, dict)):
        return json.dumps(value, ensure_ascii=False, default=str)
    return str(value)


# --- a session -------------------------------------------------------------------------

@dataclass
class Session:
    kind: str
    db: Any
    autocommit: bool
    version: str = ""
    user: str = ""
    lock: threading.Lock = field(default_factory=threading.Lock)
    cursors: dict[str, Any] = field(default_factory=dict)  # a result with more rows to fetch
    running: bool = False
    pg_key: bytes | tuple[int, int] | None = None  # PostgreSQL: the backend's pid and key, to cancel
    pg_addr: tuple[str, int] | None = None
    opener: Any = None   # MySQL, SQL Server: opens another connection (autocommit) like this one
    meta: Any = None     # … that one, for the tree (see the module's notes)
    current: Any = None  # SQL Server: the cursor running now, to cancel
    stop: bool = False   # Stop during a CSV load (carga.py): it stops between batches too
    progress: int = 0    # … and how many rows it has loaded

    # -- transaction state, from the driver itself
    @property
    def dirty(self) -> bool:
        try:
            if self.kind == "oracle":
                return bool(self.db.transaction_in_progress)
            if self.kind == "postgres":
                return self.db._transaction_status in (b"T", b"E") and self.wrote
            if self.kind == "mysql":
                in_trans = pymysql.constants.SERVER_STATUS.SERVER_STATUS_IN_TRANS
                return bool(self.db.server_status & in_trans) and (self.wrote or self.explicit)
            if self.kind == "mssql":
                return self.wrote or self.explicit
            return bool(self.db.in_transaction)
        except Exception:  # noqa: BLE001 — a closed connection has nothing pending
            return False

    # PostgreSQL's, MySQL's and SQL Server's transactions start on any command, a read too:
    # wrote = this one changed data; explicit = the user opened it (BEGIN, START TRANSACTION)
    wrote: bool = False
    explicit: bool = False

    @property
    def aborted(self) -> bool:
        return self.kind == "postgres" and getattr(self.db, "_transaction_status", b"") == b"E"

    def close(self, commit: bool = False) -> None:
        for cur in self.cursors.values():
            try:
                cur.close()
            except Exception:  # noqa: BLE001
                pass
        self.cursors.clear()
        try:
            if not self.autocommit:
                (self.db.commit if commit else self.db.rollback)()
        except Exception:  # noqa: BLE001
            pass
        for db in (self.db, self.meta):
            try:
                if db is not None:
                    db.close()
            except Exception:  # noqa: BLE001
                pass


def fast_host(host: str, port: int, tls: bool) -> str:
    """"localhost" as 127.0.0.1 when that answers. Windows tries ::1 first, and a database in
    WSL or Docker neither answers nor refuses there: the driver waited the whole
    CONNECT_TIMEOUT on every connection before trying IPv4. Not with TLS — the certificate
    names the host — nor when 127.0.0.1 doesn't answer (a database only on ::1)."""
    if tls or host.strip().lower() != "localhost":
        return host
    try:
        socket.create_connection(("127.0.0.1", port), timeout=1).close()
        return "127.0.0.1"
    except OSError:
        return host


EZ_LOCALHOST = re.compile(r"(\s*(?:tcp://)?)localhost(?=$|[:/])", re.I)  # an EZConnect string's host


def _oracle_dsn(info: dict[str, Any]) -> str:
    if info.get("dsn"):
        dsn = info["dsn"]
        m = EZ_LOCALHOST.match(dsn)
        if not m:
            return dsn
        rest = dsn[m.end():]
        port = re.match(r":(\d+)", rest)
        return m.group(1) + fast_host("localhost", int(port.group(1)) if port else 1521, False) + rest
    proto = "tcps://" if info.get("ssl") else ""
    port = int(info.get("port") or 1521)
    return f"{proto}{fast_host(info['host'], port, bool(info.get('ssl')))}:{port}/{info.get('service') or ''}"


def sqlite_path(info: dict[str, Any], workspace: Path | None) -> Path:
    path = Path(info["file"]).expanduser()
    if not path.is_absolute():
        if workspace is None:
            raise http_error(400, "bancos.sqliteRelative")
        path = workspace / path
    return path


def open_session(info: dict[str, Any], password: str | None, workspace: Path | None) -> Session:
    """Connects; raises DatabaseError with what went wrong."""
    kind = info["kind"]
    autocommit = bool(info.get("autocommit"))
    try:
        if kind == "oracle":
            db = oracledb.connect(user=info.get("user") or None, password=password or None,
                                  dsn=_oracle_dsn(info), tcp_connect_timeout=CONNECT_TIMEOUT)
            db.autocommit = autocommit
            _enable_output(db)
            return Session(kind, db, autocommit, version=f"Oracle {db.version}", user=db.username or "")
        if kind == "postgres":
            port = int(info.get("port") or 5432)
            host = fast_host(info["host"], port, bool(info.get("ssl")))
            db = pg8000.dbapi.connect(
                user=info.get("user") or "postgres", password=password or None, host=host,
                port=port, database=info.get("database") or None,
                ssl_context=ssl.create_default_context() if info.get("ssl") else None,
                timeout=CONNECT_TIMEOUT, application_name="Fluxa Code")
            db.autocommit = True
            cur = db.cursor()
            cur.execute("SELECT version(), current_user")
            version, user = cur.fetchone()
            cur.close()
            sock = getattr(db, "_usock", None)
            if sock is not None:
                sock.settimeout(None)  # pg8000 keeps the time to connect as every answer's limit
            db.autocommit = autocommit
            session = Session(kind, db, autocommit, version=version.split(" on ")[0], user=user)
            session.pg_key = getattr(db, "_backend_key_data", None)
            session.pg_addr = (host, port)
            return session
        if kind == "mysql":
            return _open_mysql(info, password, autocommit)
        if kind == "mssql":
            return _open_mssql(info, password, autocommit)
        path = sqlite_path(info, workspace)
        if not path.parent.is_dir():
            raise DatabaseError(t("bancos.sqliteFolderMissing", path=path.parent))
        db = sqlite3.connect(path, check_same_thread=False, isolation_level=None if autocommit else "DEFERRED")
        return Session(kind, db, autocommit, version=f"SQLite {sqlite3.sqlite_version}", user=path.name)
    except DatabaseError:
        raise
    except Exception as exc:  # noqa: BLE001 — every driver has its own errors
        raise DatabaseError(friendly(exc)) from exc


def _open_mysql(info: dict[str, Any], password: str | None, autocommit: bool) -> Session:
    port = int(info.get("port") or 3306)
    tls = bool(info.get("ssl"))
    params = dict(host=fast_host(info["host"], port, tls), port=port, user=info.get("user") or "root",
                  password=password or "", database=info.get("database") or None, charset="utf8mb4",
                  connect_timeout=CONNECT_TIMEOUT, ssl=ssl.create_default_context() if tls else None,
                  program_name="Fluxa Code")
    db = pymysql.connect(**params, autocommit=autocommit)
    with db.cursor() as cur:
        cur.execute("SELECT CURRENT_USER()")
        user = cur.fetchone()[0]
    if not autocommit:
        db.rollback()
    server = db.get_server_info()
    version = f"MariaDB {server.split('-MariaDB')[0]}" if "MariaDB" in server else f"MySQL {server}"
    session = Session("mysql", db, autocommit, version=version, user=user)
    session.opener = lambda: pymysql.connect(**params, autocommit=True)
    return session


SQLSERVER_YEARS = {"16": "2022", "15": "2019", "14": "2017", "13": "2016", "12": "2014", "11": "2012"}


def _open_mssql(info: dict[str, Any], password: str | None, autocommit: bool) -> Session:
    port = int(info.get("port") or 1433)
    tls = bool(info.get("ssl"))
    params = dict(dsn=fast_host(info["host"], port, tls), port=port, database=info.get("database") or None,
                  user=info.get("user") or "sa", password=password or "", login_timeout=CONNECT_TIMEOUT,
                  appname="Fluxa Code", cafile=certifi.where() if tls else None, validate_host=tls)
    db = pytds.connect(**params, autocommit=autocommit)
    with db.cursor() as cur:
        cur.execute("SELECT SUSER_SNAME(), CAST(SERVERPROPERTY('ProductVersion') AS nvarchar(40)), "
                    "CAST(SERVERPROPERTY('EngineEdition') AS int)")
        user, product, edition = cur.fetchone()
    if not autocommit:
        db.rollback()
    major = product.split(".")[0]
    version = "Azure SQL" if edition == 5 else f"SQL Server {SQLSERVER_YEARS.get(major, product)}"
    session = Session("mssql", db, autocommit, version=version, user=user)
    session.opener = lambda: pytds.connect(**params, autocommit=True)
    return session


def _meta(session: Session) -> Any:
    """MySQL, SQL Server: the session's second connection, for the catalog (opened once)."""
    if session.meta is None:
        session.meta = session.opener()
    return session.meta


def release(session: Session) -> None:
    """MySQL, SQL Server: the connection takes one result at a time — a result still open
    (more rows to page through) closes before the next command. Its "Load more" then
    says to run it again."""
    if session.kind not in ("mysql", "mssql"):
        return
    for pager in session.cursors.values():
        try:
            pager.close()
        except Exception:  # noqa: BLE001
            pass
    session.cursors.clear()


def _cursor(session: Session) -> Any:
    """A cursor for the user's commands: MySQL's streams rows (PyMySQL's plain one reads the
    whole result into memory)."""
    if session.kind == "mysql":
        return session.db.cursor(pymysql.cursors.SSCursor)
    return session.db.cursor()


def _end_read(session: Session) -> None:
    """After reading: a transaction that changed nothing ends (rolled back), so it holds
    nothing open — and in MySQL, so the next read sees what others committed since (its
    REPEATABLE READ keeps the first read's snapshot until the transaction ends). Not when
    the user opened the transaction, nor while a result is still being paged."""
    if (session.kind in ("postgres", "mysql", "mssql") and not session.autocommit and not session.wrote
            and not session.explicit and not session.cursors):
        try:
            session.db.rollback()
        except Exception:  # noqa: BLE001
            pass


def _pg_cancel(session: Session) -> None:
    """PostgreSQL's cancel request: a separate connection that names the backend and its key."""
    if not session.pg_key or not session.pg_addr:
        return
    key = session.pg_key
    if not isinstance(key, bytes):  # as the server sent it, or read into (pid, key) by some pg8000
        key = struct.pack("!ii", *key)
    with socket.create_connection(session.pg_addr, timeout=5) as s:
        s.sendall(struct.pack("!ii", 8 + len(key), 80877102) + key)


def cancel(session: Session) -> bool:
    if not session.running:
        return False
    session.stop = True
    try:
        if session.kind == "oracle":
            session.db.cancel()
        elif session.kind == "postgres":
            _pg_cancel(session)
        elif session.kind == "mysql":
            killer = session.opener()
            try:
                with killer.cursor() as cur:
                    cur.execute(f"KILL QUERY {int(session.db.thread_id())}")
            finally:
                killer.close()
        elif session.kind == "mssql":
            # only the attention packet: the thread running the command reads the answer
            # (python-tds' cursor.cancel() reads it here too, and two readers kill the connection)
            tds = getattr(session.current, "_session", None)
            if tds is None or tds.in_cancel:
                return False
            tds.put_cancel()
        else:
            session.db.interrupt()
        return True
    except Exception:  # noqa: BLE001
        return False


# --- running ---------------------------------------------------------------------------

# PostgreSQL describes columns by type OID
PG_TYPES = {16: "bool", 17: "bytea", 18: "char", 20: "int8", 21: "int2", 23: "int4", 25: "text",
            26: "oid", 114: "json", 700: "float4", 701: "float8", 1042: "bpchar", 1043: "varchar",
            1082: "date", 1083: "time", 1114: "timestamp", 1184: "timestamptz", 1186: "interval",
            1700: "numeric", 2950: "uuid", 3802: "jsonb"}
# MySQL's field types (pymysql.constants.FIELD_TYPE)
MYSQL_TYPES = {0: "decimal", 1: "tinyint", 2: "smallint", 3: "int", 4: "float", 5: "double", 7: "timestamp",
               8: "bigint", 9: "mediumint", 10: "date", 11: "time", 12: "datetime", 13: "year", 15: "varchar",
               16: "bit", 245: "json", 246: "decimal", 247: "enum", 248: "set", 249: "blob", 250: "blob",
               251: "blob", 252: "blob", 253: "varchar", 254: "char", 255: "geometry"}
# SQL Server's TDS types (pytds.tds_base)
TDS_TYPES = {48: "tinyint", 52: "smallint", 56: "int", 127: "bigint", 38: "int", 50: "bit", 104: "bit",
             59: "real", 62: "float", 109: "float", 60: "money", 122: "smallmoney", 110: "money",
             106: "decimal", 108: "numeric", 61: "datetime", 58: "smalldatetime", 111: "datetime",
             40: "date", 41: "time", 42: "datetime2", 43: "datetimeoffset", 175: "char", 167: "varchar",
             231: "nvarchar", 239: "nchar", 165: "varbinary", 173: "binary", 35: "text", 99: "ntext",
             34: "image", 36: "uniqueidentifier", 98: "sql_variant", 241: "xml"}
NUMERIC = re.compile(r"number|int|float|double|decimal|numeric|real|money|binary_(?:float|double)", re.I)
TYPE_CODES = {"postgres": PG_TYPES, "mysql": MYSQL_TYPES, "mssql": TDS_TYPES}


def _columns(description, kind: str = "") -> list[dict[str, Any]]:
    codes = TYPE_CODES.get(kind, {})
    cols = []
    for d in description:
        code = d[1]
        name = getattr(code, "name", None) or codes.get(code) or ("" if code is None else str(code))
        name = name.replace("DB_TYPE_", "").lower()
        cols.append({"name": d[0], "type": name,
                     "numeric": bool(NUMERIC.search(name)) and name not in ("interval", "tinyint(1)", "bit")})
    return cols


def _infer_numeric(columns: list[dict[str, Any]], rows: list) -> None:
    """SQLite says no types: a column is numeric when its values on the page are numbers."""
    for i, col in enumerate(columns):
        if col["type"]:
            continue
        values = [row[i] for row in rows if row[i] is not None]
        col["numeric"] = bool(values) and all(
            isinstance(v, (int, float, decimal.Decimal)) and not isinstance(v, bool) for v in values)


# PostgreSQL: pg8000 reads a whole result into memory, so a query that returns rows runs as a
# server cursor and comes back a page at a time (Oracle and SQLite fetch in batches already).
PG_CURSOR_ABLE = re.compile(r"\s*(?:\(\s*)*(?:SELECT|WITH|VALUES|TABLE)\b", re.I)


@dataclass
class PgCursor:
    cur: Any
    name: str

    def fetchmany(self, size: int) -> list:
        self.cur.execute(f"FETCH FORWARD {int(size)} FROM {self.name}")
        return self.cur.fetchall()

    def close(self) -> None:
        try:
            self.cur.execute(f"CLOSE {self.name}")
        except Exception:  # noqa: BLE001 — the transaction's end closed it already
            pass
        self.cur.close()


class Pager:
    """A result read a page at a time. One row beyond the page is read to know whether there
    is more — and kept, for the next page."""

    def __init__(self, source: Any, first: list) -> None:
        self.source = source
        self.buffer = list(first)
        self.done = False

    def page(self, size: int) -> tuple[list, bool]:
        while not self.done and len(self.buffer) <= size:
            chunk = self.source.fetchmany(size + 1 - len(self.buffer))
            if not chunk:
                self.done = True
            self.buffer.extend(chunk)
        rows, self.buffer = self.buffer[:size], self.buffer[size:]
        return rows, bool(self.buffer)

    def close(self) -> None:
        try:
            self.source.close()
        except Exception:  # noqa: BLE001
            pass


# --- Oracle's DBMS_OUTPUT --------------------------------------------------------------

OUTPUT_CHUNK = 1000
OUTPUT_LIMIT = 20000  # lines kept per command; a runaway loop doesn't fill the browser
CALL = re.compile(r"\s*(?:CALL|EXEC(?:UTE)?)\b", re.IGNORECASE)


def _enable_output(db: Any) -> None:
    """What PL/SQL prints with DBMS_OUTPUT.PUT_LINE is kept for the editor (no size limit)."""
    try:
        with db.cursor() as cur:
            cur.callproc("dbms_output.enable", [None])
    except Exception:  # noqa: BLE001 — without it, the commands still run
        pass


def take_output(session: Session) -> list[str]:
    """The lines DBMS_OUTPUT holds, emptying it (None = an empty line)."""
    lines: list[str] = []
    try:
        with session.db.cursor() as cur:
            chunk = cur.arrayvar(str, OUTPUT_CHUNK)
            count = cur.var(int)
            while True:
                count.setvalue(0, OUTPUT_CHUNK)
                cur.callproc("dbms_output.get_lines", (chunk, count))
                got = count.getvalue()
                if len(lines) < OUTPUT_LIMIT:
                    lines += ["" if line is None else line for line in chunk.getvalue()[:got]]
                if got < OUTPUT_CHUNK:
                    break
    except Exception:  # noqa: BLE001 — the output is a bonus, never the error
        pass
    return lines[:OUTPUT_LIMIT]


def _prints(st: Statement) -> bool:
    """A command whose DBMS_OUTPUT is read right after it: a PL/SQL block or a CALL. What
    other commands print (a trigger, a function in a SELECT) goes with the next block or
    with the last command of the run — reading after each INSERT of a long script would
    cost a round trip each."""
    return st.block or bool(CALL.match(st.text))


def _execute(session: Session, cur: Any, st: Statement, page: int) -> tuple[Any, list | None, Any]:
    """Runs one command: (description, the first page + 1 rows or None, what to fetch more from)."""
    if session.kind == "postgres" and st.kind == "read" and PG_CURSOR_ABLE.match(st.text):
        name = f"ce_{uuid.uuid4().hex[:10]}"
        hold = " WITH HOLD" if session.autocommit else ""  # outside a transaction it must outlive it
        cur.execute(f"DECLARE {name} NO SCROLL CURSOR{hold} FOR {st.text}")
        source = PgCursor(cur, name)
        rows = source.fetchmany(page + 1)
        return cur.description, rows, source
    cur.execute(st.text)
    if not cur.description:
        return None, None, cur
    return cur.description, cur.fetchmany(page + 1), cur


def _rows_into(out: dict[str, Any], session: Session, st: Statement, description, rows, source, page: int) -> None:
    """A result with rows into out: its columns, the first page, and a cursor when there's more."""
    out["query"] = st.text  # whole: "Export" runs it again
    out["columns"] = _columns(description, session.kind)
    pager = Pager(source, rows)
    pager.done = source is None  # all there is (a T-SQL result before another one)
    first, out["more"] = pager.page(page)
    _infer_numeric(out["columns"], first)
    out["rows"] = rows_out(first)
    if out["more"] and source is not None:
        out["cursor"] = uuid.uuid4().hex[:12]
        session.cursors[out["cursor"]] = pager


def _tsql_sets(session: Session, cur: Any, out: dict[str, Any], st: Statement, page: int) -> list[dict[str, Any]]:
    """SQL Server: a batch gives its results one after the other (nextset): each one with
    rows becomes a result of its own; what it PRINTed is the output of the last. One with
    more rows than a page stays open to page through — what comes after it is not read."""
    found: list[dict[str, Any]] = []
    changed = None
    while True:
        _tsql_cancelled(cur)
        if cur.description:
            item = dict(out) if not found else {**out, "sql": out["sql"]}
            rows = cur.fetchmany(page + 1)
            _tsql_cancelled(cur)
            more = len(rows) > page
            _rows_into(item, session, st, cur.description, rows, cur if more else None, page)
            found.append(item)
            if more:
                break
        elif cur.rowcount is not None and cur.rowcount >= 0:
            changed = (changed or 0) + cur.rowcount
        if not cur.nextset():
            break
    messages = [m[1].text for m in cur.messages if getattr(m[1], "severity", 99) <= 10]
    if not found:
        out["rowcount"] = changed if not st.block else None
        found.append(out)
    if messages:
        found[-1]["output"] = messages
    return found


def _tsql_cancelled(cur: Any) -> None:
    """SQL Server: Stop sent the attention packet (cancel()) — its answer is read here, by
    the thread that runs the command, and the command ends as cancelled."""
    tds = getattr(cur, "_session", None)
    if tds is not None and tds.in_cancel:
        tds.process_cancel()
        raise DatabaseError(t("bancos.cancelled"))


def run(session: Session, statements: list[Statement], page: int = PAGE) -> list[dict[str, Any]]:
    """Runs the commands in order, stopping at the first error. Each result: the command's
    place in the file, and rows (a page; more → fetch) or how many rows changed."""
    results = []
    with session.lock:
        session.running = True
        session.stop = False  # set by cancel(): Stop, pressed during this run
        release(session)
        try:
            for st in statements:
                started = time.monotonic()
                out: dict[str, Any] = {"start": st.start, "end": st.end, "kind": st.kind,
                                       "sql": st.text[:400]}
                cur = _cursor(session)
                session.current = cur
                produced = [out]
                try:
                    if session.kind == "mssql":
                        cur.execute(st.text)
                        produced = _tsql_sets(session, cur, out, st, page)
                        if not any("cursor" in item for item in produced):
                            cur.close()
                    else:
                        description, rows, source = _execute(session, cur, st, page)
                        if description:
                            _rows_into(out, session, st, description, rows, source, page)
                            if "cursor" not in out:
                                (source or cur).close()
                        else:
                            counted = cur.rowcount is not None and cur.rowcount >= 0 and not st.block  # a block changes no rows itself
                            out["rowcount"] = cur.rowcount if counted else None
                            cur.close()
                    _note_transaction(session, st)
                except Exception as exc:  # noqa: BLE001
                    if session.kind == "mssql":  # what the batch printed before the error
                        printed = [m[1].text for m in getattr(cur, "messages", None) or []
                                   if getattr(m[1], "severity", 99) <= 10]
                        if printed:
                            out["output"] = printed
                    try:
                        cur.close()
                    except Exception:  # noqa: BLE001
                        pass
                    # Stop: what each driver says of it ("interrupted", "canceling statement due
                    # to user request", ORA-01013…) is the same thing, said by the person
                    out["error"] = t("bancos.cancelled") if session.stop else friendly(exc)
                    if session.aborted and not session.wrote:
                        session.db.rollback()  # nothing of the user's to lose: PostgreSQL works again
                    elif session.aborted:
                        out["error"] += f" — {t('bancos.pgAborted')}"
                finally:
                    session.current = None
                elapsed = round((time.monotonic() - started) * 1000)
                for item in produced:
                    item["ms"] = elapsed
                last = "error" in out or st is statements[-1]
                if session.kind == "oracle" and (last or _prints(st)) and (lines := take_output(session)):
                    out["output"] = lines
                results.extend(produced)
                if "error" in out or session.stop:  # Stop: what came after it doesn't run, even
                    break                               # when the command stopped ended without an error
            if session.kind == "mysql":
                _end_read(session)  # REPEATABLE READ: the next read should see what's new
        finally:
            session.running = False
    return results


TX_OPENS = re.compile(r"\s*(?:BEGIN|START\s+TRANSACTION)\b", re.IGNORECASE)
TX_ENDS = re.compile(r"\s*(?:COMMIT|ROLLBACK)\b(?!\s+TO\b)", re.IGNORECASE)


def _note_transaction(session: Session, st: Statement) -> None:
    """What a command did to the transaction: changed data (wrote), or the user opened or
    ended one himself."""
    if session.autocommit:
        return
    if session.kind in ("postgres", "mysql", "mssql") and st.kind in ("write", "ddl"):
        session.wrote = True
    if st.kind == "tx":
        if TX_ENDS.match(st.text):
            session.wrote = session.explicit = False
        elif TX_OPENS.match(st.text) and session.kind in ("mysql", "mssql"):
            session.explicit = True
        elif session.kind == "postgres":
            session.wrote = session.wrote and session.dirty
    if session.kind == "mysql":  # its DDL commits by itself: no transaction left, nothing pending
        if not session.db.server_status & pymysql.constants.SERVER_STATUS.SERVER_STATUS_IN_TRANS:
            session.wrote = session.explicit = False


def read_only(session: Session, on: bool) -> None:
    """The session's next transaction only reads (on) — Oracle/PostgreSQL/MySQL: SET TRANSACTION
    READ ONLY; SQLite: PRAGMA query_only — or back to normal. SQL Server has none: there the
    caller's check of the commands and its rollback are the guarantee. Ends what was open."""
    with session.lock:
        session.db.rollback()
        cur = session.db.cursor()
        try:
            if session.kind == "sqlite":
                cur.execute(f"PRAGMA query_only = {'ON' if on else 'OFF'}")
            elif on and session.kind != "mssql":
                cur.execute("SET TRANSACTION READ ONLY")
        finally:
            cur.close()


def read_rows(session: Session, sql: str, args: Any, limit: int) -> tuple[list[dict[str, Any]], list[tuple], bool]:
    """One query, with its parameters (args, as sqltools.bind_args builds them, or None), up to
    limit rows as the driver gives them — whole values, not the grid's. → (columns, rows, more)."""
    with session.lock:
        session.running = True
        release(session)
        cur = _cursor(session)
        session.current = cur
        source = cur
        try:
            if session.kind == "oracle":
                cur.arraysize = cur.prefetchrows = min(limit + 1, 1000)
            run = (lambda text: cur.execute(text, args)) if args else cur.execute
            if session.kind == "postgres" and PG_CURSOR_ABLE.match(sql):
                name = f"ce_{uuid.uuid4().hex[:10]}"
                run(f"DECLARE {name} NO SCROLL CURSOR FOR {sql}")
                source = PgCursor(cur, name)
            else:
                run(sql)
            if session.kind != "postgres" and not cur.description:
                raise DatabaseError(t("bancos.noRows"))
            rows = source.fetchmany(limit + 1)
            if not cur.description:
                raise DatabaseError(t("bancos.noRows"))
            columns = _columns(cur.description, session.kind)
            more = len(rows) > limit
            rows = rows[:limit]
            if session.kind == "sqlite":
                _infer_numeric(columns, rows)
            return columns, rows, more
        except DatabaseError:
            raise
        except Exception as exc:  # noqa: BLE001 — what the database said
            raise DatabaseError(friendly(exc)) from exc
        finally:
            for closing in (source, cur):
                try:
                    closing.close()
                except Exception:  # noqa: BLE001
                    pass
            session.current = None
            session.running = False


def export_csv(session: Session, sql: str, path: Path, separator: str = ";", decimal_comma: bool = False) -> int:
    """Runs a query again and writes all its rows to path as CSV — UTF-8 with a BOM, which
    Excel needs to read accents — a batch at a time, never the whole result in memory. The
    file appears only when complete (written beside it, then renamed). → the rows written."""
    tmp = path.with_name(f".{path.name}.tmp")
    with session.lock:
        session.running = True
        release(session)
        cur = _cursor(session)
        session.current = cur
        source = None
        try:
            description, rows, source = _execute(session, cur, Statement(0, len(sql), sql, "read"), EXPORT_PAGE)
            if not description:
                raise DatabaseError(t("bancos.noRows"))
            count = 0
            with open(tmp, "w", encoding="utf-8-sig", newline="") as f:
                out = csv.writer(f, delimiter=separator, lineterminator="\r\n")
                out.writerow([d[0] for d in description])
                while rows:
                    out.writerows([[plain(v, decimal_comma) for v in row] for row in rows])
                    count += len(rows)
                    rows = source.fetchmany(EXPORT_PAGE)
            os.replace(tmp, path)
            return count
        except (DatabaseError, PermissionError):
            raise
        except Exception as exc:  # noqa: BLE001 — what the database said
            raise DatabaseError(friendly(exc)) from exc
        finally:
            tmp.unlink(missing_ok=True)
            for closing in (source, cur):
                try:
                    closing.close()
                except Exception:  # noqa: BLE001
                    pass
            _end_read(session)  # the read shouldn't hold a transaction open
            session.current = None
            session.running = False


def fetch(session: Session, cursor_id: str, size: int = PAGE) -> dict[str, Any]:
    with session.lock:
        pager = session.cursors.get(cursor_id)
        if pager is None:
            raise http_error(404, "bancos.resultClosed")
        try:
            rows, more = pager.page(size)
        except Exception as exc:  # noqa: BLE001
            session.cursors.pop(cursor_id, None)
            raise DatabaseError(friendly(exc)) from exc
        if not more:
            session.cursors.pop(cursor_id, None)
            pager.close()
        return {"rows": rows_out(rows), "more": more}


def end_transaction(session: Session, commit: bool) -> None:
    with session.lock:
        for cur in session.cursors.values():
            try:
                cur.close()
            except Exception:  # noqa: BLE001
                pass
        session.cursors.clear()
        try:
            (session.db.commit if commit else session.db.rollback)()
        except Exception as exc:  # noqa: BLE001
            raise DatabaseError(friendly(exc)) from exc
        session.wrote = session.explicit = False


# --- the structure ---------------------------------------------------------------------

def _query(session: Session, sql: str, params: Any = ()) -> list[tuple]:
    with session.lock:
        separate = session.kind in ("mysql", "mssql")  # one result at a time per connection
        cur = (_meta(session) if separate else session.db).cursor()
        try:
            cur.execute(sql, params)
            return cur.fetchall()
        finally:
            cur.close()
            if session.kind == "postgres":
                _end_read(session)  # reading the catalog shouldn't hold a transaction open


def quote(kind: str, name: str) -> str:
    """The name as SQL: bare when the database would read it back the same."""
    if kind == "oracle" and re.fullmatch(r"[A-Z][A-Z0-9_$#]*", name):
        return name
    if kind == "postgres" and re.fullmatch(r"[a-z_][a-z0-9_$]*", name):
        return name
    if kind in ("sqlite", "mysql", "mssql") and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
        return name
    if kind == "mysql":
        return "`" + name.replace("`", "``") + "`"
    if kind == "mssql":
        return "[" + name.replace("]", "]]") + "]"
    return '"' + name.replace('"', '""') + '"'


def _node(id_: str, label: str, type_: str, leaf: bool = False, **extra) -> dict[str, Any]:
    return {"id": id_, "label": label, "type": type_, "leaf": leaf, **extra}


def _enc(*parts: str) -> str:
    return ".".join(base64.urlsafe_b64encode(p.encode()).decode().rstrip("=") for p in parts)


def _dec(text: str) -> list[str]:
    return [base64.urlsafe_b64decode(p + "=" * (-len(p) % 4)).decode() for p in text.split(".")] if text else []


def tree(session: Session, node: str) -> list[dict[str, Any]]:
    """The children of a node: "" → schemas; s:<schema> → Tabelas/Views; g:<schema>.<group>
    → objects; o:<schema>.<name> → columns."""
    kind, (tag, _, rest) = session.kind, node.partition(":")
    if not node:
        if kind == "oracle":
            rows = _query(session, "SELECT username FROM all_users WHERE oracle_maintained = 'N' "
                                   "OR username = USER ORDER BY CASE WHEN username = USER THEN 0 ELSE 1 END, username")
        elif kind == "postgres":
            rows = _query(session, "SELECT nspname FROM pg_namespace WHERE nspname NOT LIKE 'pg\\_%' "
                                   "AND nspname <> 'information_schema' "
                                   "ORDER BY nspname <> current_schema(), nspname")
        elif kind == "mysql":  # its databases are the schemas
            rows = _query(session, "SELECT schema_name FROM information_schema.schemata WHERE schema_name NOT IN "
                                   "('mysql', 'information_schema', 'performance_schema', 'sys') "
                                   "ORDER BY schema_name <> COALESCE(DATABASE(), ''), schema_name")
        elif kind == "mssql":  # the database's schemas, not the roles' own
            rows = _query(session, "SELECT name FROM sys.schemas WHERE schema_id < 16384 "
                                   "AND name NOT IN ('sys', 'INFORMATION_SCHEMA', 'guest') "
                                   "ORDER BY CASE WHEN name = SCHEMA_NAME() THEN 0 ELSE 1 END, name")
        else:
            rows = [(r[1],) for r in _query(session, "PRAGMA database_list")]
        return [_node(f"s:{_enc(r[0])}", r[0], "schema", current=i == 0) for i, r in enumerate(rows)]
    if tag == "s":
        (schema,) = _dec(rest)
        # group: the interface shows it in its own language; label is for the tools
        return [_node(f"g:{_enc(schema, g)}", label, "group", group=g) for g, label in (("table", "Tabelas"), ("view", "Views"))]
    if tag == "g":
        schema, group = _dec(rest)
        if kind == "oracle":
            sql = ("SELECT table_name FROM all_tables WHERE owner = :1 AND nested = 'NO' AND secondary = 'N' "
                   "AND dropped = 'NO' ORDER BY table_name") if group == "table" else \
                  "SELECT view_name FROM all_views WHERE owner = :1 ORDER BY view_name"
            rows = _query(session, sql, [schema])
        elif kind in ("postgres", "mysql", "mssql"):
            sql = ("SELECT table_name FROM information_schema.tables WHERE table_schema = %s AND table_type = %s "
                   "ORDER BY table_name")
            rows = _query(session, sql, (schema, "BASE TABLE" if group == "table" else "VIEW"))
        else:
            rows = _query(session, f"SELECT name FROM {quote('sqlite', schema)}.sqlite_master WHERE type = ? "
                                   "AND name NOT LIKE 'sqlite\\_%' ESCAPE '\\' ORDER BY name", (group,))
        return [_node(f"o:{_enc(schema, r[0])}", r[0], group,
                      select=f"SELECT * FROM {quote(kind, schema)}.{quote(kind, r[0])}") for r in rows]
    if tag == "o":
        schema, name = _dec(rest)
        if kind == "oracle":
            rows = _query(session, """
                SELECT c.column_name, c.data_type
                       || CASE WHEN c.data_type IN ('VARCHAR2', 'NVARCHAR2', 'CHAR', 'NCHAR', 'RAW')
                               THEN '(' || c.char_length || ')'
                               WHEN c.data_type = 'NUMBER' AND c.data_precision IS NOT NULL
                               THEN '(' || c.data_precision || ',' || c.data_scale || ')' END,
                       c.nullable,
                       (SELECT COUNT(*) FROM all_constraints k JOIN all_cons_columns kc
                          ON kc.owner = k.owner AND kc.constraint_name = k.constraint_name
                         WHERE k.owner = c.owner AND k.table_name = c.table_name
                           AND k.constraint_type = 'P' AND kc.column_name = c.column_name)
                  FROM all_tab_columns c WHERE c.owner = :1 AND c.table_name = :2 ORDER BY c.column_id""",
                          [schema, name])
            cols = [(r[0], r[1], r[2] == "N", r[3] > 0) for r in rows]
        elif kind == "postgres":
            rows = _query(session, """
                SELECT c.column_name,
                       CASE WHEN c.character_maximum_length IS NOT NULL
                            THEN c.data_type || '(' || c.character_maximum_length || ')' ELSE c.data_type END,
                       c.is_nullable = 'NO',
                       EXISTS (SELECT 1 FROM information_schema.table_constraints t
                                 JOIN information_schema.key_column_usage k
                                   ON k.constraint_name = t.constraint_name AND k.table_schema = t.table_schema
                                WHERE t.table_schema = c.table_schema AND t.table_name = c.table_name
                                  AND t.constraint_type = 'PRIMARY KEY' AND k.column_name = c.column_name)
                  FROM information_schema.columns c WHERE c.table_schema = %s AND c.table_name = %s
                 ORDER BY c.ordinal_position""", (schema, name))
            cols = [tuple(r) for r in rows]
        elif kind == "mysql":
            rows = _query(session, """
                SELECT column_name, column_type, is_nullable = 'NO', column_key = 'PRI'
                  FROM information_schema.columns WHERE table_schema = %s AND table_name = %s
                 ORDER BY ordinal_position""", (schema, name))
            cols = [(r[0], r[1], bool(r[2]), bool(r[3])) for r in rows]
        elif kind == "mssql":
            rows = _query(session, """
                SELECT c.column_name,
                       c.data_type + CASE
                           WHEN c.character_maximum_length = -1 THEN '(max)'
                           WHEN c.character_maximum_length IS NOT NULL
                           THEN '(' + CAST(c.character_maximum_length AS varchar(10)) + ')'
                           WHEN c.data_type IN ('decimal', 'numeric')
                           THEN '(' + CAST(c.numeric_precision AS varchar(5)) + ',' + CAST(c.numeric_scale AS varchar(5)) + ')'
                           ELSE '' END,
                       CASE WHEN c.is_nullable = 'NO' THEN 1 ELSE 0 END,
                       CASE WHEN EXISTS (
                           SELECT 1 FROM information_schema.table_constraints t
                             JOIN information_schema.key_column_usage k
                               ON k.constraint_name = t.constraint_name AND k.table_schema = t.table_schema
                            WHERE t.table_schema = c.table_schema AND t.table_name = c.table_name
                              AND t.constraint_type = 'PRIMARY KEY' AND k.column_name = c.column_name)
                       THEN 1 ELSE 0 END
                  FROM information_schema.columns c WHERE c.table_schema = %s AND c.table_name = %s
                 ORDER BY c.ordinal_position""", (schema, name))
            cols = [(r[0], r[1], bool(r[2]), bool(r[3])) for r in rows]
        else:
            rows = _query(session, f"PRAGMA {quote('sqlite', schema)}.table_info({quote('sqlite', name)})")
            cols = [(r[1], r[2] or "", bool(r[3]), r[5] > 0) for r in rows]
        return [_node(f"c:{_enc(schema, name, c[0])}", c[0], "column", leaf=True, dataType=c[1],
                      notNull=c[2], key=c[3]) for c in cols]
    raise http_error(400, "bancos.unknownNode")
