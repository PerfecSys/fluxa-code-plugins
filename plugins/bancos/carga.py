"""Loading a CSV file into a table: what the file looks like (preview), then the rows,
converted by the columns' types, inserted in batches — all or nothing.

The file is read as it goes (never whole in memory). Numbers and dates are converted here,
not by the database (Oracle would read "12,5" or "22/10/2026" by its session's NLS);
an empty field is NULL. A row that fails stops the load with its line and column, and
everything loaded so far is rolled back. Without autocommit the load stays pending, like
any other change in the editor (Commit or Rollback); with autocommit it is committed at
the end — still all or nothing.

Batches: Oracle, MySQL and SQLite insert many rows per call with executemany (array DML,
multi-row INSERT, in-process); PostgreSQL (pg8000 sends one row per round trip) gets
INSERT … VALUES (…), (…) of many rows, and SQL Server the same with the values written in.
"""

import codecs
import csv
import datetime
import decimal
import re
import time
from pathlib import Path
from typing import Any, Iterator

from i18n import http_error, t

from . import engines
from .engines import DatabaseError, Session

PREVIEW_ROWS = 20
BATCH = 1000
SEPARATORS = (";", ",", "\t", "|")
NUMBER = re.compile(r"number|int|dec|numeric|float|double|real|money", re.I)
DATE = re.compile(r"date|time", re.I)  # date, datetime, timestamp, time (not interval)
DATE_FORMATS = ("%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d",
                "%d/%m/%Y %H:%M:%S.%f", "%d.%m.%Y")
MSSQL_ROWS = 1000  # SQL Server takes at most 1000 rows in a VALUES
PG_ROWS = 500


# --- the file --------------------------------------------------------------------------

def encoding_of(path: Path) -> str:
    """UTF-8 (with or without the BOM Excel writes) when the start of the file reads as it;
    else Windows' Latin (what Excel saves as "CSV" in Portuguese)."""
    with open(path, "rb") as f:
        head = f.read(256 * 1024)
    if head.startswith(codecs.BOM_UTF8):
        return "utf-8-sig"
    try:
        head.decode("utf-8")
    except UnicodeDecodeError as exc:
        if exc.start < len(head) - 4:  # not just a character cut at the end of the sample
            return "cp1252"
    return "utf-8"


def separator_of(sample: str) -> str:
    """The separator that splits the first lines into the same number of fields (>1)."""
    lines = [line for line in sample.splitlines()[:30] if line.strip()]
    best, score = ";", 0
    for sep in SEPARATORS:
        try:
            counts = [len(row) for row in csv.reader(lines, delimiter=sep)]
        except csv.Error:
            continue
        if counts and counts[0] > 1:
            steady = sum(1 for c in counts if c == counts[0])
            if (steady, counts[0]) > (score, 0) and steady >= max(1, len(counts) * 0.8):
                best, score = sep, steady
    return best


COMMA_NUMBER = re.compile(r"-?\d{1,3}(?:\.\d{3})*,\d+|-?\d+,\d+")    # 1.234,5  12,5
POINT_NUMBER = re.compile(r"-?\d{1,3}(?:,\d{3})*\.\d+|-?\d+\.\d+")    # 1,234.5  12.5


def decimal_comma_of(rows: list[list[str]]) -> bool:
    """Whether the numbers use a decimal comma (12,5), by the fields that look like numbers;
    with none of either kind, the ";" separator (Excel in Portuguese) says yes."""
    comma = point = 0
    for row in rows:
        for cell in row:
            value = cell.strip()
            comma += bool(COMMA_NUMBER.fullmatch(value))
            point += bool(POINT_NUMBER.fullmatch(value))
    return comma > point


def preview(path: Path, encoding: str | None = None, separator: str | None = None) -> dict[str, Any]:
    encoding = encoding or encoding_of(path)
    with open(path, encoding=encoding, errors="replace", newline="") as f:
        sample = f.read(64 * 1024)
    separator = separator or separator_of(sample)
    rows = []
    with open(path, encoding=encoding, errors="replace", newline="") as f:
        for row in csv.reader(f, delimiter=separator):
            if any(cell.strip() for cell in row):
                rows.append(row)
            if len(rows) > PREVIEW_ROWS:
                break
    comma = decimal_comma_of(rows[1:]) if len(rows) > 1 else separator == ";"
    if not any(COMMA_NUMBER.fullmatch(c.strip()) or POINT_NUMBER.fullmatch(c.strip()) for r in rows[1:] for c in r):
        comma = separator == ";"
    return {"encoding": encoding, "separator": separator, "decimalComma": comma, "rows": rows,
            "size": path.stat().st_size}


def _rows(path: Path, encoding: str, separator: str, header: bool) -> Iterator[tuple[int, list[str]]]:
    """(line number, fields) of each data row; blank lines skipped."""
    with open(path, encoding=encoding, newline="") as f:
        reader = csv.reader(f, delimiter=separator)
        first = True
        for row in reader:
            if first and header:
                first = False
                continue
            first = False
            if any(cell.strip() for cell in row):
                yield reader.line_num, row


# --- converting ------------------------------------------------------------------------

TRUE = {"1", "true", "t", "sim", "s", "yes", "y", "verdadeiro", "v"}
FALSE = {"0", "false", "f", "não", "nao", "n", "no", "falso"}


def kind_of(data_type: str) -> str:
    low = data_type.lower()
    if low.startswith("bool") or low == "bit":
        return "bool"
    if NUMBER.search(data_type) and "interval" not in data_type.lower():
        return "number"
    if DATE.search(data_type) and "interval" not in data_type.lower():
        return "date"
    return "text"


def to_number(text: str, decimal_comma: bool) -> decimal.Decimal:
    value = text.strip().replace(" ", "").replace(" ", "")
    if decimal_comma:
        value = value.replace(".", "").replace(",", ".")
    else:
        value = value.replace(",", "")
    return decimal.Decimal(value)


def to_date(text: str) -> datetime.datetime:
    value = text.strip()
    try:
        return datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        pass
    for fmt in DATE_FORMATS:
        try:
            return datetime.datetime.strptime(value, fmt)
        except ValueError:
            continue
    raise ValueError(value)


def to_bool(text: str) -> bool:
    value = text.strip().lower()
    if value in TRUE:
        return True
    if value in FALSE:
        return False
    raise ValueError(value)


BAD = {"number": "bancos.load.badNumber", "date": "bancos.load.badDate", "bool": "bancos.load.badBool"}


class LoadError(DatabaseError):
    pass


def _sqlite_value(value: Any) -> Any:
    """SQLite binds no Decimal (and Python's datetime adapter is deprecated): a number as text
    (its NUMERIC affinity reads it back exact), a date as ISO text, a bool as 0/1."""
    if isinstance(value, decimal.Decimal):
        return str(value)
    if isinstance(value, datetime.datetime):
        return value.date().isoformat() if value.time() == datetime.time() else value.isoformat(sep=" ")
    if isinstance(value, bool):
        return int(value)
    return value


def _converter(columns: list[dict[str, Any]], decimal_comma: bool, kind: str = ""):
    kinds = [kind_of(c["dataType"]) for c in columns]
    adapt = _sqlite_value if kind == "sqlite" else None

    def convert(line: int, fields: list[str], picks: list[int]) -> list[Any]:
        out = []
        for i, (index, kind) in enumerate(zip(picks, kinds)):
            text = fields[index] if index < len(fields) else ""
            if text.strip() == "":
                out.append(None)
                continue
            try:
                out.append(to_number(text, decimal_comma) if kind == "number"
                           else to_date(text) if kind == "date" else to_bool(text) if kind == "bool" else text)
            except (ValueError, decimal.InvalidOperation):
                raise LoadError(t(BAD[kind], line=line, column=columns[i]["label"], value=text[:60])) from None
        return [adapt(v) for v in out] if adapt else out
    return convert


# --- inserting -------------------------------------------------------------------------

def _placeholder(kind: str, n: int) -> str:
    return {"oracle": f":{n}", "sqlite": "?"}.get(kind, "%s")


def _insert(kind: str, target: str, names: list[str], rows: int = 1) -> str:
    cols = ", ".join(names)
    if rows == 1:
        values = "(" + ", ".join(_placeholder(kind, i + 1) for i in range(len(names))) + ")"
    else:
        values = ", ".join("(" + ", ".join(["%s"] * len(names)) + ")" for _ in range(rows))
    return f"INSERT INTO {target} ({cols}) VALUES {values}"


def _tsql_literal(value: Any) -> str:
    """A value written into T-SQL: N'…' with its quotes doubled (T-SQL has no other escape),
    a number as itself, a date in ISO, a bool as 1/0."""
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, decimal.Decimal):
        return format(value, "f")
    if isinstance(value, datetime.datetime):  # datetime reads up to 3 decimals of a second
        spec = "seconds" if not value.microsecond else "milliseconds" if not value.microsecond % 1000 else "microseconds"
        return "'" + value.replace(tzinfo=None).isoformat(timespec=spec) + "'"
    return "N'" + str(value).replace("'", "''") + "'"


def _many(session: Session, cur: Any, target: str, names: list[str], batch: list[list[Any]], sizes=None) -> None:
    kind = session.kind
    if sizes:  # Oracle: a first row with an empty field mustn't make the column text
        cur.setinputsizes(*sizes)
    if kind == "postgres":
        for i in range(0, len(batch), PG_ROWS):
            chunk = batch[i:i + PG_ROWS]
            cur.execute(_insert(kind, target, names, len(chunk)), [v for row in chunk for v in row])
    elif kind == "mssql":
        # values written in (python-tds takes ~0.1 s to send a command of 2000 parameters)
        cols = ", ".join(names)
        for i in range(0, len(batch), MSSQL_ROWS):
            rows = ", ".join("(" + ", ".join(_tsql_literal(v) for v in row) + ")" for row in batch[i:i + MSSQL_ROWS])
            cur.execute(f"INSERT INTO {target} ({cols}) VALUES {rows}")
    else:
        cur.executemany(_insert(kind, target, names), batch)


def _set_autocommit(session: Session, on: bool) -> None:
    db = session.db
    if session.kind == "mysql":
        db.autocommit(on)
    elif session.kind == "sqlite":
        db.isolation_level = None if on else "DEFERRED"
    else:
        db.autocommit = on


def load(session: Session, schema: str, table: str, columns: list[dict[str, Any]], path: Path,
         encoding: str, separator: str, header: bool, decimal_comma: bool, picks: list[int],
         empty: bool) -> dict[str, Any]:
    """columns: the table's columns that get a field (the tree's nodes: label, dataType);
    picks: for each, the index of its field in a row. → {rows, ms}."""
    if session.dirty:
        raise http_error(409, "bancos.load.pending")
    target = f"{engines.quote(session.kind, schema)}.{engines.quote(session.kind, table)}"
    if session.kind == "sqlite" and schema == "main":
        target = engines.quote("sqlite", table)
    names = [engines.quote(session.kind, c["label"]) for c in columns]
    convert = _converter(columns, decimal_comma, session.kind)
    started = time.monotonic()
    done = 0
    with session.lock:
        session.running = True
        session.stop = False
        session.progress = 0
        engines.release(session)
        was_auto = session.autocommit
        if was_auto:
            _set_autocommit(session, False)  # all or nothing, even on an autocommit connection
        cur = session.db.cursor()
        session.current = cur
        try:
            if empty:
                cur.execute(f"DELETE FROM {target}")
            sizes = [_oracle_type(c["dataType"]) for c in columns] if session.kind == "oracle" else None
            batch: list[list[Any]] = []
            lines: list[int] = []
            for line, fields in _rows(path, encoding, separator, header):
                batch.append(convert(line, fields, picks))
                lines.append(line)
                if len(batch) >= BATCH:
                    _flush(session, cur, target, names, batch, lines, sizes)
                    done += len(batch)
                    session.progress = done
                    batch, lines = [], []
                    if session.stop:
                        raise LoadError(t("bancos.cancelled"))
            if batch:
                _flush(session, cur, target, names, batch, lines, sizes)
                done += len(batch)
                session.progress = done
            if was_auto:
                session.db.commit()
            else:
                session.wrote = True
            return {"rows": done, "ms": round((time.monotonic() - started) * 1000), "committed": was_auto}
        except UnicodeDecodeError:
            _undo(session)
            raise LoadError(t("bancos.load.encoding", encoding=encoding)) from None
        except DatabaseError:
            _undo(session)
            raise
        except Exception as exc:  # noqa: BLE001 — what the database said
            _undo(session)
            raise LoadError(engines.friendly(exc)) from exc
        finally:
            try:
                cur.close()
            except Exception:  # noqa: BLE001
                pass
            if was_auto:
                _set_autocommit(session, True)
            session.current = None
            session.running = False


def _oracle_type(data_type: str) -> Any:
    import oracledb
    kind = kind_of(data_type)
    if kind == "number":
        return oracledb.DB_TYPE_NUMBER
    if kind == "date":
        return oracledb.DB_TYPE_TIMESTAMP if "timestamp" in data_type.lower() else oracledb.DB_TYPE_DATE
    return None


def _savepoint(session: Session, cur: Any, rollback: bool = False) -> None:
    # Oracle: on a cursor of its own (the batch's keeps its input sizes); SQL Server takes
    # one cursor at a time (a new one closes the batch's)
    own = session.db.cursor() if session.kind == "oracle" else cur
    try:
        if session.kind == "mssql":
            own.execute("ROLLBACK TRANSACTION ce_lote" if rollback else "SAVE TRANSACTION ce_lote")
        else:
            own.execute("ROLLBACK TO SAVEPOINT ce_lote" if rollback else "SAVEPOINT ce_lote")
    finally:
        if own is not cur:
            own.close()


def _flush(session: Session, cur: Any, target: str, names: list[str], batch: list[list[Any]], lines: list[int],
           sizes=None) -> None:
    """A batch, after a savepoint: when the database refuses it (naming no row), back to the
    savepoint and the batch again a row at a time, in the same state, finds the line."""
    _savepoint(session, cur)
    try:
        _many(session, cur, target, names, batch, sizes)
        return
    except Exception as exc:  # noqa: BLE001
        if session.stop:
            raise LoadError(t("bancos.cancelled")) from None
        error = engines.friendly(exc)
    try:
        _savepoint(session, cur, rollback=True)
        one = _insert(session.kind, target, names)
        for row, line in zip(batch, lines):
            try:
                cur.execute(one, row)
            except Exception as exc:  # noqa: BLE001
                raise LoadError(t("bancos.load.lineFailed", line=line, error=engines.friendly(exc))) from exc
    except LoadError:
        raise
    except Exception:  # noqa: BLE001 — no savepoint here: say where the batch starts
        pass
    raise LoadError(t("bancos.load.batchFailed", line=lines[0], error=error))


def _undo(session: Session) -> None:
    try:
        session.db.rollback()
    except Exception:  # noqa: BLE001
        pass
    session.wrote = session.explicit = False
