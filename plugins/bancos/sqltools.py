"""A .sql file into the commands a database runs one at a time — and what each one does.

The split follows the tools people already use: commands end in ";" outside quotes and
comments; in Oracle, a PL/SQL block (BEGIN/DECLARE, CREATE PROCEDURE, PACKAGE, TRIGGER…)
holds ";" inside and ends at a line with only "/" (SQL*Plus, SQL Developer); in SQLite a
trigger's BEGIN … END ends where sqlite3.complete_statement() says. In MySQL, a
"DELIMITER $$" line changes what ends a command, as in the mysql client (for procedures
and triggers). In SQL Server a line with only "GO" ends a batch, and a batch that keeps
variables or runs code (DECLARE @x, BEGIN … END, IF, WHILE, CREATE PROCEDURE…) goes
whole: its variables live only inside it (SSMS). Quotes: '…' (with ''), "…", Oracle's
q'[…]', PostgreSQL's $tag$…$tag$ and E'…', MySQL's `…` and backslash escapes, SQL
Server's […]; MySQL's # comments.
"""

import re
import sqlite3
from dataclasses import dataclass
from typing import Any

DIALECTS = ("oracle", "postgres", "sqlite", "mysql", "mssql")


@dataclass
class Statement:
    start: int  # offset of its first character in the file
    end: int    # offset just after its last one (the ";" or "/" left out)
    text: str   # what goes to the database
    kind: str   # read | write | ddl | tx | other
    stop: int = 0       # offset just after its ";" or "/" line (end when it has none)
    block: bool = False  # PL/SQL, a SQLite trigger, a MySQL routine, a T-SQL batch: code the SQL formatter doesn't understand


# Oracle: what starts a PL/SQL unit, which ends at a "/" line instead of at ";"
PLSQL_START = re.compile(
    r"(?:BEGIN|DECLARE)\b|CREATE\s+(?:OR\s+REPLACE\s+)?(?:(?:NON)?EDITIONABLE\s+)?"
    r"(?:PROCEDURE|FUNCTION|PACKAGE|TRIGGER|TYPE|LIBRARY|JAVA)\b",
    re.IGNORECASE)
SLASH_LINE = re.compile(r"[ \t]*/[ \t]*(?:\r?\n|$)")
SQLITE_TRIGGER = re.compile(r"CREATE\s+(?:TEMP(?:ORARY)?\s+)?TRIGGER\b", re.IGNORECASE)
# MySQL: the mysql client's "DELIMITER $$" line; a routine's body
DELIMITER_LINE = re.compile(r"DELIMITER[ \t]+(\S+)[ \t]*(?:\r?\n|$)", re.IGNORECASE)
MYSQL_ROUTINE = re.compile(r"CREATE\s+(?:DEFINER\s*=\s*\S+\s+)?(?:PROCEDURE|FUNCTION|TRIGGER|EVENT)\b", re.IGNORECASE)
# SQL Server: the batch separator, and what makes a batch one piece
GO_LINE = re.compile(r"[ \t]*GO(?:[ \t]+\d+)?[ \t]*(?:\r?\n|$)", re.IGNORECASE)
TSQL_WHOLE = re.compile(
    r"\bDECLARE\s+@|\bBEGIN\b(?!\s+(?:TRAN|TRANSACTION|DISTRIBUTED)\b)|(?:^|[;\n])\s*(?:IF|WHILE|GOTO)\b"
    r"|^\s*(?:CREATE|ALTER)\s+(?:OR\s+ALTER\s+)?(?:PROC|PROCEDURE|FUNCTION|TRIGGER)\b",
    re.IGNORECASE)
Q_PAIRS = {"[": "]", "(": ")", "{": "}", "<": ">"}
DOLLAR_TAG = re.compile(r"\$(?:[A-Za-z_][A-Za-z_0-9]*)?\$")


def _skip_quoted(text: str, i: int, dialect: str) -> int:
    """At an opening quote (or comment) at i: the offset just after it closes; i if none."""
    c = text[i]
    nxt = text[i + 1] if i + 1 < len(text) else ""
    if (c == "-" and nxt == "-") or (c == "#" and dialect == "mysql"):
        j = text.find("\n", i)
        return len(text) if j < 0 else j + 1
    if c == "/" and nxt == "*":
        j = text.find("*/", i + 2)
        return len(text) if j < 0 else j + 2
    if dialect == "oracle" and c in "qQ" and nxt == "'" and i + 2 < len(text) and (
            i == 0 or not (text[i - 1].isalnum() or text[i - 1] == "_")):
        opener = text[i + 2]
        closer = Q_PAIRS.get(opener, opener)
        j = text.find(closer + "'", i + 3)
        return len(text) if j < 0 else j + 2
    if dialect == "postgres" and c == "$":
        tag = DOLLAR_TAG.match(text, i)
        if tag and (i == 0 or not (text[i - 1].isalnum() or text[i - 1] == "_")):
            j = text.find(tag.group(0), tag.end())
            return len(text) if j < 0 else j + len(tag.group(0))
        return i
    if c == "[" and dialect == "mssql":  # [a name], "]]" inside
        j = i + 1
        while j < len(text):
            if text[j] == "]":
                if text[j + 1:j + 2] == "]":
                    j += 2
                    continue
                return j + 1
            j += 1
        return len(text)
    if c == "'" or (c == '"' and dialect == "mysql"):  # MySQL: "…" is a string too
        backslash = dialect == "mysql" or (dialect == "postgres" and i > 0 and text[i - 1] in "eE" and (
            i == 1 or not (text[i - 2].isalnum() or text[i - 2] == "_")))
        j = i + 1
        while j < len(text):
            if backslash and text[j] == "\\":
                j += 2
                continue
            if text[j] == c:
                if j + 1 < len(text) and text[j + 1] == c:
                    j += 2
                    continue
                return j + 1
            j += 1
        return len(text)
    if c == '"' or (c == "`" and dialect in ("sqlite", "mysql")):
        j = text.find(c, i + 1)
        return len(text) if j < 0 else j + 1
    return i


def _skip_space(text: str, i: int, dialect: str) -> int:
    """Past whitespace and comments."""
    while i < len(text):
        if text[i].isspace():
            i += 1
            continue
        if text.startswith("--", i) or text.startswith("/*", i) or (text[i] == "#" and dialect == "mysql"):
            i = _skip_quoted(text, i, dialect)
            continue
        break
    return i


def _at_line_start(text: str, i: int) -> bool:
    j = i - 1
    while j >= 0 and text[j] in " \t":
        j -= 1
    return j < 0 or text[j] == "\n"


def _go_line(text: str, i: int):
    return GO_LINE.match(text, i) if _at_line_start(text, i) else None


def _batch_end(text: str, i: int) -> int:
    """SQL Server: where the batch that goes on at i ends (its GO line, or the end)."""
    j = i
    while j < len(text):
        c = text[j]
        if c in "gG" and _go_line(text, j):
            return j
        if c in "-/'\"[":
            k = _skip_quoted(text, j, "mssql")
            if k != j:
                j = k
                continue
        j += 1
    return len(text)


def split(text: str, dialect: str) -> list[Statement]:
    """The commands of a script, in order (empty ones left out)."""
    out: list[Statement] = []
    delimiter = ";"  # MySQL's, changed by DELIMITER lines
    i = _skip_space(text, 0, dialect)
    while i < len(text):
        if dialect == "mysql" and _at_line_start(text, i) and (m := DELIMITER_LINE.match(text, i)):
            delimiter = m.group(1)
            i = _skip_space(text, m.end(), dialect)
            continue
        start = i
        block = dialect == "oracle" and PLSQL_START.match(text, i) is not None
        if dialect == "mysql":
            block = delimiter != ";" or MYSQL_ROUTINE.match(text, i) is not None
        if dialect == "mssql":
            block = TSQL_WHOLE.search(_code_only(text[i:_batch_end(text, i)], dialect)) is not None
        end = len(text)
        resume = len(text)
        j = i
        while j < len(text):
            c = text[j]
            if dialect == "oracle" and c == "/" and _at_line_start(text, j) and SLASH_LINE.match(text, j):
                end, resume = j, SLASH_LINE.match(text, j).end()
                break
            if dialect == "mssql" and c in "gG" and (go := _go_line(text, j)):
                end, resume = j, go.end()
                break
            if dialect == "mysql" and delimiter != ";" and text.startswith(delimiter, j):
                end, resume = j, j + len(delimiter)
                break
            if c in "-/'\"qQ$`#[":
                k = _skip_quoted(text, j, dialect)
                if k != j:
                    j = k
                    continue
            if c == ";" and not block:
                if dialect != "sqlite" or sqlite3.complete_statement(text[start:j + 1]):
                    end, resume = j, j + 1
                    break
            j += 1
        body = text[start:end].rstrip()
        if body:
            stop = resume if resume > end else start + len(body)
            if text[end:resume].endswith("\n"):
                stop -= 2 if text[end:resume].endswith("\r\n") else 1  # the "/" or GO line's own line break stays outside
            block = block or (dialect == "sqlite" and SQLITE_TRIGGER.match(body) is not None)
            out.append(Statement(start, start + len(body), body, classify(body, dialect), stop, block))
        i = _skip_space(text, resume, dialect)
    return out


BIND = re.compile(r":([A-Za-z_][A-Za-z_0-9]*)")


def binds(text: str, dialect: str) -> tuple[str, list[str]]:
    """A query's :name placeholders (outside quotes and comments; not PostgreSQL's ::casts)
    → (the query as its driver takes them, the names in the driver's order).

    Oracle and SQLite get :p0, :p1… — one per name, so a name Oracle reserves (:date, :size)
    still binds; MySQL and SQL Server %(p0)s…, and their drivers format the whole text, so a
    % in it doubles; PostgreSQL (pg8000) %s per occurrence, a name used twice listed twice,
    and a % outside quotes doubles. Build what to pass with bind_args. With no placeholder
    the text comes back as it is."""
    out: list[str] = []
    order: list[str] = []
    every_percent = dialect in ("mysql", "mssql")
    i = 0
    while i < len(text):
        c = text[i]
        if c in "-/'\"qQ$`#[":
            k = _skip_quoted(text, i, dialect)
            if k != i:
                part = text[i:k]
                if every_percent or (dialect == "postgres" and part[0] in "-/"):
                    part = part.replace("%", "%%")
                out.append(part)
                i = k
                continue
        m = BIND.match(text, i) if c == ":" and text[i - 1:i] != ":" else None
        if m:
            name = m.group(1)
            if dialect == "postgres":
                order.append(name)
                out.append("%s")
            else:
                if name not in order:
                    order.append(name)
                key = f"p{order.index(name)}"
                out.append(f"%({key})s" if every_percent else f":{key}")
            i = m.end()
            continue
        out.append("%%" if c == "%" and dialect in ("postgres", "mysql", "mssql") else c)
        i += 1
    if not order:
        return text, []
    return "".join(out), order


def bind_args(dialect: str, order: list[str], values: dict) -> Any:
    """What the driver takes for binds()'s placeholders: a list (PostgreSQL) or a dict."""
    if dialect == "postgres":
        return [values[name] for name in order]
    return {f"p{k}": values[name] for k, name in enumerate(order)}


def statement_at(statements: list[Statement], offset: int) -> Statement | None:
    """The command under the cursor: the last one starting at or before it (a cursor in
    the blank lines after a command still means that command)."""
    found = None
    for s in statements:
        if s.start <= offset:
            found = s
        else:
            break
    return found or (statements[0] if statements else None)


READ = {"SELECT", "WITH", "SHOW", "DESCRIBE", "DESC", "EXPLAIN", "VALUES", "TABLE", "PRAGMA"}
WRITE = {"INSERT", "UPDATE", "DELETE", "MERGE", "UPSERT", "REPLACE", "CALL", "EXEC", "EXECUTE",
         "BEGIN", "DECLARE", "COPY", "DO", "LOCK", "VACUUM", "ANALYZE", "REINDEX", "CLUSTER"}
DDL = {"CREATE", "ALTER", "DROP", "TRUNCATE", "RENAME", "GRANT", "REVOKE", "COMMENT", "PURGE",
       "FLASHBACK", "ATTACH", "DETACH"}
TX = {"COMMIT", "ROLLBACK", "SAVEPOINT", "RELEASE", "START", "END", "ABORT", "SET"}
DML_INSIDE = re.compile(r"\b(?:INSERT|UPDATE|DELETE|MERGE)\b", re.IGNORECASE)
# SQL Server: in a batch of variables and control flow, what changes something
TSQL_DDL = re.compile(r"\b(?:CREATE|ALTER|DROP|TRUNCATE|GRANT|REVOKE|DENY)\b", re.IGNORECASE)
TSQL_WRITE = re.compile(r"\b(?:INSERT|UPDATE|DELETE|MERGE|INTO|EXEC|EXECUTE|BULK|BACKUP|RESTORE|DBCC|KILL|"
                        r"RECONFIGURE|SHUTDOWN|OPENROWSET|OPENQUERY|OPENDATASOURCE|COMMIT|ROLLBACK|SAVE)\b|"
                        r"\bBEGIN\s+(?:DISTRIBUTED\s+)?TRAN", re.IGNORECASE)
WORD = re.compile(r"[A-Za-z_]+")


def _code_only(text: str, dialect: str) -> str:
    """The command without its quoted text and comments (so a word inside them is no keyword)."""
    out, i = [], 0
    while i < len(text):
        if text[i] in "-/'\"qQ$`#[":
            k = _skip_quoted(text, i, dialect)
            if k != i:
                out.append(" ")
                i = k
                continue
        out.append(text[i])
        i += 1
    return "".join(out)


def classify(text: str, dialect: str = "postgres") -> str:
    """read (only looks), write (changes data or runs code), ddl (changes the structure),
    tx (transaction control), other."""
    code = _code_only(text, dialect).lstrip(" \t\r\n(")
    first = WORD.match(code)
    word = first.group(0).upper() if first else ""
    if word in READ:
        if word == "WITH" and DML_INSIDE.search(code):
            return "write"
        if word == "PRAGMA" and "=" in code:
            return "write"
        if word == "EXPLAIN" and re.match(r"EXPLAIN\s+(?:\(.*?\banalyze\b|analyze\b)", code, re.IGNORECASE | re.DOTALL):
            return "write"  # EXPLAIN ANALYZE runs the command
        if word == "SELECT" and re.search(r"\bFOR\s+UPDATE\b|\bINTO\b", code, re.IGNORECASE):
            # INTO: a new table (PostgreSQL, SQL Server), a variable or a file (MySQL); in
            # Oracle and SQLite, PL/SQL's SELECT INTO a variable
            into_writes = dialect in ("postgres", "mysql", "mssql")
            return "write" if into_writes or re.search(r"\bFOR\s+UPDATE\b", code, re.IGNORECASE) else "read"
        return "read"
    if word == "BEGIN" and dialect == "mssql" and re.match(r"BEGIN\s+(?:DISTRIBUTED\s+)?TRAN(?:SACTION)?\b", code, re.IGNORECASE):
        return "tx"
    if dialect == "mssql" and word in ("DECLARE", "BEGIN", "IF", "WHILE", "PRINT", "SET", "WAITFOR", "THROW"):
        # a batch of variables and control flow: only reads unless something in it changes things
        if TSQL_DDL.search(code):
            return "ddl"
        if TSQL_WRITE.search(code):
            return "write"
        return "read"
    if word == "BEGIN" and dialect != "oracle":
        return "tx"  # PostgreSQL/SQLite/MySQL: BEGIN opens a transaction (Oracle: a PL/SQL block)
    if word in WRITE:
        return "write"
    if word in DDL:
        return "ddl"
    if word in TX:
        return "tx"
    return "other"
