"""The Bancos plugin: splitting .sql files, the connections and their passwords, and queries
for real — SQLite always; PostgreSQL, Oracle, MySQL and SQL Server when the test servers
answer (see DATABASES: containers on 127.0.0.1 — ce-test-postgres 55432, ce-test-oracle
51521, ce-test-mysql 53306, ce-test-mssql 51433 — otherwise those tests skip)."""

import json
import os
import socket

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

import config_store
from main import app  # loads the plugins
import ce_plugins.bancos as backend  # noqa: E402 — the plugin's package IS its backend.py (plugins.py);
from ce_plugins.bancos import engines, store, tools  # noqa: E402 — "ce_plugins.bancos.backend" would be a copy
from ce_plugins.bancos.sqltools import classify, split, statement_at  # noqa: E402

API = "/api/plugins/bancos"
DATABASES = {
    "postgres": {"kind": "postgres", "host": "127.0.0.1", "port": 55432, "database": "loja",
                 "user": "postgres", "password": "teste123"},
    "oracle": {"kind": "oracle", "host": "127.0.0.1", "port": 51521, "service": "FREEPDB1",
               "user": "loja", "password": "teste123"},
    "mysql": {"kind": "mysql", "host": "127.0.0.1", "port": 53306, "database": "loja",
              "user": "loja", "password": "teste123"},
    "mssql": {"kind": "mssql", "host": "127.0.0.1", "port": 51433, "database": "loja",
              "user": "sa", "password": "Teste123!forte"},
}


@pytest.fixture
def ide(tmp_path, monkeypatch):
    monkeypatch.setattr(config_store, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.delenv("CE_BANCOS_KEY", raising=False)
    workspace = tmp_path / "ws"
    workspace.mkdir()
    config_store.save_config({"workspaceRoot": str(workspace)})
    with TestClient(app) as client:
        yield client, workspace
    # the editor's sessions and Claude Code's: a transaction left open (SQL Server's DDL is
    # transactional) would hold its locks into the next test
    for sessions in (backend.SESSIONS, tools.SESSIONS):
        for key in list(sessions):
            sessions.pop(key).close()


# --- splitting and classifying --------------------------------------------------------

def test_oracle_scripts_split_like_sql_developer():
    script = """-- clientes
SELECT 'a;b' AS x, q'[it's; fine]' AS y FROM dual;

/* um comentário; com ponto e vírgula */
UPDATE clientes SET nome = 'O''Neil' WHERE id = 1;
CREATE OR REPLACE PROCEDURE ola AS
BEGIN
  dbms_output.put_line('oi;');
END;
/
BEGIN
  ola;
END;
/
select 1 from dual"""
    parts = split(script, "oracle")
    assert [p.kind for p in parts] == ["read", "write", "ddl", "write", "read"]
    assert parts[0].text == "SELECT 'a;b' AS x, q'[it's; fine]' AS y FROM dual"  # comments before it stay out
    assert parts[2].text.endswith("END;") and "put_line('oi;')" in parts[2].text
    assert parts[3].text == "BEGIN\n  ola;\nEND;"
    assert parts[4].text == "select 1 from dual"
    # the cursor anywhere in a command, or in the blank lines after it, means that command
    assert statement_at(parts, script.index("O''Neil")).kind == "write"
    assert statement_at(parts, script.index("/* um")) is parts[0]


def test_postgres_and_sqlite_keep_their_own_quoting():
    pg = "CREATE FUNCTION f() RETURNS int AS $$ BEGIN RETURN 1; END; $$ LANGUAGE plpgsql;\n" \
         "SELECT E'it\\'s;' ;  \nBEGIN; INSERT INTO t VALUES (1); COMMIT;"
    assert [p.kind for p in split(pg, "postgres")] == ["ddl", "read", "tx", "write", "tx"]
    lite = "CREATE TRIGGER tg AFTER INSERT ON t BEGIN UPDATE t SET n = n + 1; END; SELECT 1;"
    assert [p.text for p in split(lite, "sqlite")] == [
        "CREATE TRIGGER tg AFTER INSERT ON t BEGIN UPDATE t SET n = n + 1; END", "SELECT 1"]


@pytest.mark.parametrize("sql, kind", [
    ("select * from t", "read"),
    ("  (SELECT 1) UNION (SELECT 2)", "read"),
    ("WITH x AS (SELECT 1) SELECT * FROM x", "read"),
    ("WITH x AS (DELETE FROM t RETURNING *) SELECT * FROM x", "write"),
    ("EXPLAIN ANALYZE DELETE FROM t", "write"),
    ("SELECT * FROM t FOR UPDATE", "write"),
    ("-- delete\nselect 'drop table x' from dual", "read"),
    ("MERGE INTO t USING s ON (1=1) WHEN MATCHED THEN UPDATE SET a = 1", "write"),
    ("truncate table t", "ddl"),
    ("PRAGMA table_info(t)", "read"),
    ("PRAGMA journal_mode = WAL", "write"),
])
def test_what_a_command_does(sql, kind):
    assert classify(sql, "postgres") == kind


# --- connections and passwords ---------------------------------------------------------

def test_the_formatter_gets_each_command_with_its_end_and_leaves_blocks_alone(ide):
    client, _ = ide
    script = ("-- topo\nselect 1 from dual -- fim\n;\nselect 2 from dual\n/\n"
              "create or replace procedure p as begin null; end;\n/\nselect 3 from dual")
    got = client.post(f"{API}/split", json={"sql": script, "dialect": "oracle"}).json()["statements"]
    pieces = [(script[s["start"]:s["stop"]], s["block"]) for s in got]
    assert pieces == [
        ("select 1 from dual -- fim\n;", False),  # the ";" after a comment comes along
        ("select 2 from dual\n/", False),         # a "/" line ends a command too; its line break stays out
        ("create or replace procedure p as begin null; end;\n/", True),
        ("select 3 from dual", False),             # no end at all
    ]
    trigger = "create trigger t after insert on a begin update b set x = 1; end;\nselect 1;"
    got = client.post(f"{API}/split", json={"sql": trigger, "dialect": "sqlite"}).json()["statements"]
    assert [s["block"] for s in got] == [True, False]


def test_passwords_never_leave_encrypted_and_never_reach_the_browser(ide, tmp_path):
    client, ws = ide
    made = client.post(f"{API}/connections", json={
        "scope": "project", "password": "segredo-123",
        "connection": {"name": "RH", "kind": "oracle", "host": "db.empresa", "service": "RH", "user": "app"},
    }).json()
    assert made["ref"].startswith("project:") and made["hasPassword"] and "password" not in made
    assert made["port"] == 1521 and made["confirmWrites"] and not made["autocommit"]

    listed = client.get(f"{API}/connections").json()["connections"]
    assert "segredo-123" not in json.dumps(listed)
    on_disk = (ws / ".fluxa-code" / "bancos.json").read_text(encoding="utf-8")
    assert "segredo" not in on_disk and '"RH"' in on_disk  # the project's file has no password
    secrets_file = tmp_path / "bancos-senhas.json"
    assert "segredo" not in secrets_file.read_text(encoding="utf-8")
    if os.name != "nt":
        assert oct((tmp_path / "bancos.key").stat().st_mode & 0o777) == "0o600"
    assert store.get_secret(made["ref"]) == "segredo-123"

    # moved to the global list, the password goes along; edited without one, it stays
    moved = client.put(f"{API}/connections/{made['ref']}", json={
        "scope": "global", "connection": {**made, "name": "RH prod"}}).json()
    assert moved["ref"].startswith("global:") and moved["hasPassword"]
    assert store.get_secret(moved["ref"]) == "segredo-123"
    assert json.loads((ws / ".fluxa-code" / "bancos.json").read_text(encoding="utf-8"))["conexoes"] == []
    # "ask every time" forgets it
    asks = client.put(f"{API}/connections/{moved['ref']}", json={
        "scope": "global", "connection": {**moved, "savePassword": False}}).json()
    assert not asks["hasPassword"] and store.get_secret(moved["ref"]) is None
    assert client.post(f"{API}/connect", json={"ref": moved["ref"]}).status_code == 428  # asks for it

    client.delete(f"{API}/connections/{moved['ref']}")
    assert client.get(f"{API}/connections").json()["connections"] == []


def test_a_copied_secrets_file_without_its_key_just_asks_again(ide, tmp_path):
    client, _ = ide
    made = client.post(f"{API}/connections", json={
        "scope": "global", "password": "x1",
        "connection": {"name": "A", "kind": "postgres", "host": "h", "user": "u"}}).json()
    (tmp_path / "bancos.key").unlink()
    assert store.get_secret(made["ref"]) is None


# --- running, for real -----------------------------------------------------------------

def _connect(client, connection, scope="project"):
    password = connection.pop("password", None)
    made = client.post(f"{API}/connections", json={
        "scope": scope, "password": password, "connection": {"name": connection["kind"], **connection}}).json()
    status = client.post(f"{API}/connect", json={"ref": made["ref"]})
    assert status.status_code == 200, status.text
    return made["ref"]


def _exercise(client, ref, dialect):
    """The same story on every database: create, change (asking first), page, commit."""
    table = "ce_teste_clientes"
    create = {
        "oracle": f"CREATE TABLE {table} (id NUMBER PRIMARY KEY, nome VARCHAR2(40), saldo NUMBER(10,2))",
        "postgres": f"CREATE TABLE {table} (id int PRIMARY KEY, nome varchar(40), saldo numeric(10,2))",
        "sqlite": f"CREATE TABLE {table} (id INTEGER PRIMARY KEY, nome TEXT, saldo NUMERIC)",
        "mysql": f"CREATE TABLE {table} (id int PRIMARY KEY, nome varchar(40), saldo decimal(10,2))",
        "mssql": f"CREATE TABLE {table} (id int PRIMARY KEY, nome varchar(40), saldo decimal(10,2))",
    }[dialect]
    drop = f"DROP TABLE {table}" + (" PURGE" if dialect == "oracle" else "")
    client.post(f"{API}/run", json={"ref": ref, "sql": drop, "confirmed": True})  # left from an earlier run
    script = f"{create};\n" + "".join(
        f"INSERT INTO {table} VALUES ({i}, 'Cliente {i}', {i}.5);\n" for i in range(1, 8)) + \
        f"SELECT id, nome, saldo FROM {table} ORDER BY id;\n"

    asked = client.post(f"{API}/run", json={"ref": ref, "sql": script, "all": True}).json()
    assert [c["kind"] for c in asked["confirm"]][:2] == ["ddl", "write"]  # nothing ran yet
    ran = client.post(f"{API}/run", json={"ref": ref, "sql": script, "all": True, "confirmed": True,
                                          "page": 3}).json()
    assert not any("error" in r for r in ran["results"]), ran["results"]
    assert ran["results"][1]["rowcount"] == 1
    last = ran["results"][-1]
    assert [c["name"].lower() for c in last["columns"]] == ["id", "nome", "saldo"]
    assert last["rows"][0][:2] == [1, "Cliente 1"] and last["more"]
    assert last["columns"][2]["numeric"]
    page2 = client.post(f"{API}/fetch", json={"ref": ref, "cursor": last["cursor"], "page": 3}).json()
    page3 = client.post(f"{API}/fetch", json={"ref": ref, "cursor": last["cursor"], "page": 3}).json()
    assert [r[0] for r in page2["rows"] + page3["rows"]] == [4, 5, 6, 7] and not page3["more"]
    assert ran["dirty"]  # nothing committed yet

    # the command under the cursor, only that one
    one = client.post(f"{API}/run", json={"ref": ref, "sql": script, "cursor": script.index("ORDER BY")}).json()
    assert len(one["results"]) == 1 and len(one["results"][0]["rows"]) == 7

    assert not client.post(f"{API}/commit", json={"ref": ref}).json()["dirty"]
    # the tree: schema → Tabelas → the table → its columns, the key marked
    schemas = client.get(f"{API}/tree", params={"ref": ref}).json()["children"]
    assert schemas[0]["current"]
    groups = client.get(f"{API}/tree", params={"ref": ref, "node": schemas[0]["id"]}).json()["children"]
    assert [g["group"] for g in groups] == ["table", "view"]  # the interface names them in its language
    tables = client.get(f"{API}/tree", params={"ref": ref, "node": groups[0]["id"]}).json()["children"]
    mine = next(t for t in tables if t["label"].lower() == table)
    assert mine["select"].lower().endswith(f".{table}")
    cols = client.get(f"{API}/tree", params={"ref": ref, "node": mine["id"]}).json()["children"]
    assert [(c["label"].lower(), c["key"]) for c in cols][:2] == [("id", True), ("nome", False)]

    # an error stops the script and says where
    bad = client.post(f"{API}/run", json={"ref": ref, "sql": f"SELECT nada FROM {table};\nSELECT 1 FROM {table}",
                                          "all": True}).json()
    assert len(bad["results"]) == 1 and bad["results"][0]["error"]
    # and the session still works (PostgreSQL rolls back its aborted transaction itself)
    again = client.post(f"{API}/run", json={"ref": ref, "sql": f"SELECT COUNT(*) FROM {table}"}).json()
    assert again["results"][0]["rows"][0][0] in (7, "7")
    client.post(f"{API}/run", json={"ref": ref, "sql": drop, "confirmed": True})


def test_sqlite_from_the_project_folder(ide):
    client, ws = ide
    (ws / "dados").mkdir()
    ref = _connect(client, {"kind": "sqlite", "file": "dados/loja.db"})
    _exercise(client, ref, "sqlite")
    assert (ws / "dados" / "loja.db").is_file()


def test_the_query_file_says_how_to_run_it_in_the_interfaces_language(ide):
    client, ws = ide
    ref = client.post(f"{API}/connections", json={
        "scope": "project", "connection": {"name": "Loja Nova", "kind": "sqlite", "file": "loja.db"}}).json()["ref"]
    made = client.post(f"{API}/query-file", json={"ref": ref, "hint": "Ctrl+Enter runs it;\nCtrl+Shift+Enter, all."}).json()
    assert made == {"path": ".fluxa-code/consultas/loja-nova.sql", "created": True}
    assert (ws / made["path"]).read_text() == "-- Loja Nova\n-- Ctrl+Enter runs it; Ctrl+Shift+Enter, all.\n\n"
    # made once: the second time it opens as it is
    assert client.post(f"{API}/query-file", json={"ref": ref, "hint": "x"}).json()["created"] is False


def test_localhost_goes_straight_to_ipv4_when_it_answers():
    # Windows tries ::1 first and a database in WSL/Docker doesn't answer there: 15 s each time
    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]
        assert engines.fast_host("localhost", port, tls=False) == "127.0.0.1"
        assert engines.fast_host("LocalHost", port, tls=False) == "127.0.0.1"
        assert engines.fast_host("localhost", port, tls=True) == "localhost"  # the certificate names it
        assert engines.fast_host("db.empresa", port, tls=False) == "db.empresa"
        oracle = {"kind": "oracle", "host": "localhost", "port": port, "service": "FREEPDB1"}
        assert engines._oracle_dsn(oracle) == f"127.0.0.1:{port}/FREEPDB1"
        assert engines._oracle_dsn({**oracle, "ssl": True}) == f"tcps://localhost:{port}/FREEPDB1"
        assert engines._oracle_dsn({"dsn": f"localhost:{port}/FREEPDB1"}) == f"127.0.0.1:{port}/FREEPDB1"
        assert engines._oracle_dsn({"dsn": f"tcp://localhost:{port}/X"}) == f"tcp://127.0.0.1:{port}/X"
        assert engines._oracle_dsn({"dsn": f"tcps://localhost:{port}/X"}) == f"tcps://localhost:{port}/X"
        descriptor = f"(DESCRIPTION=(ADDRESS=(PROTOCOL=TCP)(HOST=localhost)(PORT={port}))(CONNECT_DATA=(SERVICE_NAME=X)))"
        assert engines._oracle_dsn({"dsn": descriptor}) == descriptor
    # nobody on 127.0.0.1 any more: "localhost" stays (a database only on ::1 still connects)
    assert engines.fast_host("localhost", port, tls=False) == "localhost"


def test_a_project_from_before_the_new_name_keeps_its_folder(ide):
    """.code-editor was the folder's name before Fluxa Code: a project with it (and without
    .fluxa-code) goes on reading and writing there."""
    client, ws = ide
    (ws / ".code-editor").mkdir()
    (ws / ".code-editor" / "bancos.json").write_text(json.dumps({"conexoes": [
        {"id": "a1", "name": "Antiga", "kind": "sqlite", "file": "velha.db"}]}), encoding="utf-8")
    listed = client.get(f"{API}/connections").json()
    assert [c["name"] for c in listed["connections"]] == ["Antiga"]
    assert listed["projectFile"] == ".code-editor/bancos.json"
    made = client.post(f"{API}/query-file", json={"ref": listed["connections"][0]["ref"], "hint": "x"}).json()
    assert made["path"] == ".code-editor/consultas/antiga.sql" and not (ws / ".fluxa-code").exists()


def test_a_result_goes_whole_into_a_csv_in_the_project(ide):
    client, ws = ide
    ref = _connect(client, {"kind": "sqlite", "file": "loja.db"})
    client.post(f"{API}/run", json={"ref": ref, "sql": "CREATE TABLE itens (id INTEGER, nome TEXT, preco REAL)", "confirmed": True})
    values = ", ".join(f"({i}, 'item; \"{i}\"', {i}.5)" for i in range(1, 451)) + ", (451, NULL, NULL)"
    client.post(f"{API}/run", json={"ref": ref, "sql": f"INSERT INTO itens VALUES {values}", "confirmed": True})
    shown = client.post(f"{API}/run", json={"ref": ref, "sql": "SELECT * FROM itens ORDER BY id"}).json()["results"][0]
    assert len(shown["rows"]) == 200 and shown["more"]          # the grid holds a page...
    assert shown["query"] == "SELECT * FROM itens ORDER BY id"  # ...and the whole query, to run again

    body = {"ref": ref, "sql": shown["query"], "path": "saida/itens", "decimalComma": True}
    got = client.post(f"{API}/export", json=body).json()
    assert got == {"path": "saida/itens.csv", "rows": 451}       # every row, not the 200 shown
    raw = (ws / "saida" / "itens.csv").read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")                      # the BOM Excel needs for accents
    lines = raw.decode("utf-8-sig").split("\r\n")
    assert lines[0] == "id;nome;preco"
    assert lines[1] == '1;"item; ""1""";1,5'                     # quoted where needed, decimal comma
    assert lines[451] == "451;;"                                 # NULL is empty
    assert not list((ws / "saida").glob(".*.tmp"))

    assert client.post(f"{API}/export", json=body).status_code == 409  # exists: the editor asks
    again = client.post(f"{API}/export", json={**body, "overwrite": True, "separator": ",", "decimalComma": False})
    assert again.status_code == 200
    assert (ws / "saida" / "itens.csv").read_bytes().decode("utf-8-sig").split("\r\n")[1] == '1,"item; ""1""",1.5'

    change = client.post(f"{API}/export", json={**body, "sql": "DELETE FROM itens", "overwrite": True})
    assert change.status_code == 400                             # only a query runs again
    assert client.post(f"{API}/export", json={**body, "path": "../fora.csv"}).status_code == 400


def _reachable(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return True
    except OSError:
        return False


def _server(dialect):
    """The test server, or skip. SQL Server's container starts without the database."""
    if not _reachable(DATABASES[dialect]["port"]):
        pytest.skip(f"no test {dialect} at 127.0.0.1:{DATABASES[dialect]['port']}")
    if dialect == "mssql":
        import pytds
        info = DATABASES["mssql"]
        with pytds.connect(dsn=info["host"], port=info["port"], user=info["user"], password=info["password"],
                           database="master", autocommit=True) as db, db.cursor() as cur:
            cur.execute("IF DB_ID('loja') IS NULL CREATE DATABASE loja")


@pytest.mark.parametrize("dialect", ["postgres", "oracle", "mysql", "mssql"])
def test_the_servers_for_real(ide, dialect):
    _server(dialect)
    client, _ = ide
    ref = _connect(client, dict(DATABASES[dialect]), scope="global")
    _exercise(client, ref, dialect)
    status = client.get(f"{API}/status").json()[ref]
    assert status["connected"] and status["version"]


def test_what_oracles_plsql_prints_comes_with_its_result(ide):
    if not _reachable(DATABASES["oracle"]["port"]):
        pytest.skip("no test oracle at 127.0.0.1:51521")
    client, _ = ide
    ref = _connect(client, dict(DATABASES["oracle"]), scope="global")
    script = """BEGIN
  dbms_output.put_line('olá');
  dbms_output.put_line(NULL);
  dbms_output.put_line('fim');
END;
/
SELECT 1 FROM dual;
BEGIN
  FOR i IN 1..1500 LOOP dbms_output.put_line('linha ' || i); END LOOP;
END;
/
BEGIN
  dbms_output.put_line('antes do erro');
  raise_application_error(-20001, 'falhou');
END;
/
"""
    ran = client.post(f"{API}/run", json={"ref": ref, "sql": script, "all": True, "confirmed": True}).json()["results"]
    assert ran[0]["output"] == ["olá", "", "fim"]  # an empty line stays a line
    assert ran[0]["rowcount"] is None  # "Comando executado.", not "Nenhuma linha alterada."
    assert "output" not in ran[1]  # a SELECT doesn't read it (nothing printed anyway)
    assert len(ran[2]["output"]) == 1500 and ran[2]["output"][-1] == "linha 1500"  # more than one chunk
    assert ran[3]["error"].startswith("ORA-20001") and ran[3]["output"] == ["antes do erro"]
    # what was printed is read once: the next run starts empty
    again = client.post(f"{API}/run", json={"ref": ref, "sql": "SELECT 1 FROM dual"}).json()["results"]
    assert "output" not in again[0]
    # Claude Code reads it too
    text, error = _call(client, "bancos_executar", conexao="oracle", sql="BEGIN dbms_output.put_line('para o Claude'); END;")
    assert not error and "DBMS_OUTPUT:\npara o Claude" in text, text



def test_a_sql_server_batch_keeps_its_variables_and_gives_each_result(ide):
    _server("mssql")
    client, _ = ide
    ref = _connect(client, dict(DATABASES["mssql"]), scope="global")
    script = """DECLARE @n int = 2;
PRINT 'começo';
SELECT @n AS n;
SELECT name FROM sys.databases WHERE name = 'loja';
PRINT 'fim';
GO
SELECT 'outro lote' AS x
GO
"""
    ran = client.post(f"{API}/run", json={"ref": ref, "sql": script, "all": True, "confirmed": True}).json()["results"]
    assert [r.get("rows") for r in ran] == [[[2]], [["loja"]], [["outro lote"]]]  # the variable lived
    assert ran[1]["output"] == ["começo", "fim"] and "output" not in ran[2]
    # an error keeps what was printed before it
    bad = client.post(f"{API}/run", json={"ref": ref, "sql": "DECLARE @z int = 0; PRINT 'antes'; SELECT 1/@z",
                                          "confirmed": True}).json()["results"]
    assert bad[0]["error"].startswith("Divide by zero") and bad[0]["output"] == ["antes"]


def test_mysql_routines_between_delimiters_and_reads_that_see_new_rows(ide):
    _server("mysql")
    client, _ = ide
    ref = _connect(client, dict(DATABASES["mysql"]), scope="global")
    script = """DROP PROCEDURE IF EXISTS ce_conta;
DROP TABLE IF EXISTS ce_itens;
CREATE TABLE ce_itens (id int PRIMARY KEY);
DELIMITER $$
CREATE PROCEDURE ce_conta()
BEGIN
  SELECT COUNT(*) AS n FROM ce_itens;
END$$
DELIMITER ;
CALL ce_conta();
"""
    ran = client.post(f"{API}/run", json={"ref": ref, "sql": script, "all": True, "confirmed": True}).json()["results"]
    assert not any("error" in r for r in ran), ran
    assert ran[-1]["rows"] == [[0]]
    client.post(f"{API}/commit", json={"ref": ref})  # a CALL may have written: it waits for Commit
    first = client.post(f"{API}/run", json={"ref": ref, "sql": "SELECT COUNT(*) FROM ce_itens"}).json()
    assert first["results"][0]["rows"] == [[0]]
    # a row another connection commits shows up on the next read (no stale REPEATABLE READ snapshot)
    import pymysql
    info = DATABASES["mysql"]
    with pymysql.connect(host=info["host"], port=info["port"], user=info["user"], password=info["password"],
                         database="loja", autocommit=True) as other, other.cursor() as cur:
        cur.execute("INSERT INTO ce_itens VALUES (1)")
    again = client.post(f"{API}/run", json={"ref": ref, "sql": "SELECT COUNT(*) FROM ce_itens"}).json()
    assert again["results"][0]["rows"] == [[1]] and not again["dirty"]
    client.post(f"{API}/run", json={"ref": ref, "sql": "DROP PROCEDURE ce_conta;\nDROP TABLE ce_itens",
                                     "all": True, "confirmed": True})



def test_stop_on_sqlite_says_cancelled_not_the_drivers_word(ide):
    """SQLite's own word for Stop is "interrupted": the panel says it as for any database, in the
    interface's language — and the next command runs."""
    import threading
    import time
    client, _ = ide
    ref = _connect(client, {"kind": "sqlite", "file": "longa.db"})
    endless = ("WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 100000000) "
               "SELECT count(*) FROM n")
    done = {}
    worker = threading.Thread(target=lambda: done.update(r=client.post(
        f"{API}/run", json={"ref": ref, "sql": endless}, headers={"Accept-Language": "pt-BR"}).json()))
    worker.start()
    for _ in range(50):
        time.sleep(0.1)
        if client.post(f"{API}/cancel", json={"ref": ref}).json()["cancelled"]:
            break
    worker.join(10)
    assert done["r"]["results"][0]["error"] == "Comando cancelado."
    again = client.post(f"{API}/run", json={"ref": ref, "sql": "SELECT 1"}).json()
    assert again["results"][0]["rows"] == [[1]]


@pytest.mark.parametrize("dialect", ["postgres", "mysql", "mssql"])
def test_stop_cuts_a_long_command_short(dialect):
    import threading
    import time
    _server(dialect)
    info = dict(DATABASES[dialect])
    password = info.pop("password")
    session = engines.open_session(info, password, None)
    try:
        sql = {"postgres": "SELECT pg_sleep(20)", "mysql": "SELECT SLEEP(20)", "mssql": "WAITFOR DELAY '00:00:20'"}[dialect]
        st = split(f"{sql};\nSELECT 2", dialect)
        done = {}
        worker = threading.Thread(target=lambda: done.update(r=engines.run(session, st)))
        started = time.monotonic()
        worker.start()
        time.sleep(1)
        assert engines.cancel(session)
        worker.join(10)
        assert not worker.is_alive() and time.monotonic() - started < 8
        # not the driver's own words — MySQL's SLEEP, stopped, ends with 1 instead of an error
        assert done["r"][0].get("error") == engines.t("bancos.cancelled") or done["r"][0]["rows"] == [[1]]
        assert len(done["r"]) == 1  # what came after it didn't run
        # and the session goes on working
        assert engines.run(session, split("SELECT 1", dialect))[0]["rows"] == [[1]]
    finally:
        session.close()


def test_postgres_answers_after_the_time_it_has_to_connect(monkeypatch):
    _server("postgres")
    monkeypatch.setattr(engines, "CONNECT_TIMEOUT", 1)  # the limit is for connecting, not for a command
    info = dict(DATABASES["postgres"])
    session = engines.open_session(info, info.pop("password"), None)
    try:
        slow = engines.run(session, split("SELECT 7 AS n FROM pg_sleep(2)", "postgres"))[0]
        assert slow.get("rows") == [[7]], slow
        assert engines.run(session, split("SELECT 1", "postgres"))[0]["rows"] == [[1]]
    finally:
        session.close()


@pytest.mark.parametrize("dialect", ["mysql", "mssql"])
def test_claude_code_reads_and_plans_on_mysql_and_sql_server(ide, dialect):
    _server(dialect)
    client, _ = ide
    _connect(client, dict(DATABASES[dialect]), scope="global")
    text, failed = _call(client, "bancos_consultar", conexao=dialect, sql="SELECT 1 AS um")
    assert not failed and "| um |" in text, text
    text, failed = _call(client, "bancos_consultar", conexao=dialect, sql="SELECT 1 AS x INTO ce_nunca")
    assert failed and "bancos_executar" in text  # SELECT INTO makes a table (or a variable): not a read
    table = "information_schema.tables"
    text, failed = _call(client, "bancos_plano", conexao=dialect, sql=f"SELECT * FROM {table}")
    assert not failed and text.startswith("Execution plan") and len(text.splitlines()) > 1, text



CARGA = {
    "sqlite": "CREATE TABLE ce_carga (id INTEGER PRIMARY KEY, nome TEXT, valor NUMERIC, quando DATE, ativo INTEGER)",
    "postgres": "CREATE TABLE ce_carga (id int PRIMARY KEY, nome varchar(40), valor numeric(10,2), quando date, ativo boolean)",
    "oracle": "CREATE TABLE ce_carga (id NUMBER PRIMARY KEY, nome VARCHAR2(40), valor NUMBER(10,2), quando DATE, ativo NUMBER(1))",
    "mysql": "CREATE TABLE ce_carga (id int PRIMARY KEY, nome varchar(40), valor decimal(10,2), quando date, ativo tinyint(1))",
    "mssql": "CREATE TABLE ce_carga (id int PRIMARY KEY, nome nvarchar(40), valor decimal(10,2), quando date, ativo bit)",
}


def _csv(rows, bad_line=None, dup_line=None):
    """ID;Nome;Valor;Quando;Ativo;Sobra — Excel's CSV in Portuguese: Windows Latin, ";", 12,5."""
    lines = ["ID;Nome;Valor;Quando;Ativo;Sobra"]
    for i in range(1, rows + 1):
        line = len(lines) + 1
        ident = 1500 if line == dup_line else i
        valor = "doze" if line == bad_line else ("" if i == 2 else f"{i}.{i % 1000},5")
        lines.append(f'{ident};"Cliente {i}; São João";{valor};22/10/2026;{i % 2};x')
    return ("\r\n".join(lines) + "\r\n").encode("cp1252")


@pytest.mark.parametrize("dialect", ["sqlite", "postgres", "oracle", "mysql", "mssql"])
def test_a_csv_loads_into_a_table_all_or_nothing(ide, dialect):
    client, _ = ide
    if dialect == "sqlite":
        ref = _connect(client, {"kind": "sqlite", "file": "carga.db"})
    else:
        _server(dialect)
        ref = _connect(client, dict(DATABASES[dialect]), scope="global")
    drop = "DROP TABLE ce_carga" + (" PURGE" if dialect == "oracle" else "")
    client.post(f"{API}/run", json={"ref": ref, "sql": drop, "confirmed": True})
    assert "error" not in client.post(f"{API}/run", json={"ref": ref, "sql": CARGA[dialect], "confirmed": True}).json()["results"][0]
    client.post(f"{API}/commit", json={"ref": ref})
    schema = client.get(f"{API}/tree", params={"ref": ref}).json()["children"][0]
    group = client.get(f"{API}/tree", params={"ref": ref, "node": schema["id"]}).json()["children"][0]
    node = next(o for o in client.get(f"{API}/tree", params={"ref": ref, "node": group["id"]}).json()["children"]
                if o["label"].lower() == "ce_carga")
    cols = [c["label"] for c in client.get(f"{API}/tree", params={"ref": ref, "node": node["id"]}).json()["children"]]
    mapping = {name: i for i, name in enumerate(cols)}  # id, nome, valor, quando, ativo — the CSV's order

    def upload(data):
        return client.post(f"{API}/csv/upload", content=data).json()["source"]

    def load(source, **extra):
        body = {"ref": ref, "table": node["id"], "source": source, "encoding": "cp1252", "separator": ";",
                "header": True, "decimalComma": True, "mapping": mapping, **extra}
        return client.post(f"{API}/csv/load", json=body)

    source = upload(_csv(2500))
    seen = client.post(f"{API}/csv/preview", json={"source": source}).json()
    assert (seen["encoding"], seen["separator"], seen["decimalComma"]) == ("cp1252", ";", True)
    english = upload(b"code,name,limit,since\n1,Ann,1234.50,2026-10-22\n2,Bob,\"1,234.5\",2026-10-23\n")
    assert client.post(f"{API}/csv/preview", json={"source": english}).json()["decimalComma"] is False
    assert seen["rows"][1][:3] == ["1", "Cliente 1; São João", "1.1,5"]

    done = load(source).json()
    assert "rows" in done, done
    assert done["rows"] == 2500 and done["dirty"] and not done["committed"]  # waits for Commit
    client.post(f"{API}/commit", json={"ref": ref})
    check = "SELECT COUNT(*), SUM(ativo), MIN(quando) FROM ce_carga"
    if dialect in ("postgres", "mssql"):
        check = check.replace("SUM(ativo)", "SUM(CASE WHEN ativo THEN 1 ELSE 0 END)" if dialect == "postgres"
                              else "SUM(CAST(ativo AS int))")
    checked = client.post(f"{API}/run", json={"ref": ref, "sql": check}).json()["results"][0]
    row = checked.get("rows", [checked])[0]
    assert [str(row[0]), str(row[1])] == ["2500", "1250"] and str(row[2]).startswith("2026-10-22")
    one = client.post(f"{API}/run", json={"ref": ref, "sql": "SELECT nome, valor FROM ce_carga WHERE id = 11"}).json()
    assert [str(v) for v in one["results"][0]["rows"][0]] in (["Cliente 11; São João", "1111.50"],
                                                             ["Cliente 11; São João", "1111.5"])
    nulls = client.post(f"{API}/run", json={"ref": ref, "sql": "SELECT valor FROM ce_carga WHERE id = 2"}).json()
    assert nulls["results"][0]["rows"] == [[None]]  # an empty field is NULL

    # a bad value says its line and column; nothing of that load stays
    bad = load(upload(_csv(2500, bad_line=1503)), empty=True)
    assert bad.status_code == 400 and bad.json()["detail"].startswith("Linha 1503, coluna ") and "doze" in bad.json()["detail"]
    # a row the database refuses inside a batch: found again a row at a time
    dup = load(upload(_csv(2500, dup_line=1801)), empty=True)
    assert dup.status_code == 400 and dup.json()["detail"].startswith("Linha 1801: "), dup.json()
    count = client.post(f"{API}/run", json={"ref": ref, "sql": "SELECT COUNT(*) FROM ce_carga"}).json()
    assert str(count["results"][0]["rows"][0][0]) == "2500"  # the earlier load, whole; the empty=True undone

    # pending changes come first: Commit or Rollback
    client.post(f"{API}/run", json={"ref": ref, "sql": "DELETE FROM ce_carga WHERE id = 1", "confirmed": True})
    assert load(upload(_csv(3))).status_code == 409
    client.post(f"{API}/rollback", json={"ref": ref})
    client.post(f"{API}/run", json={"ref": ref, "sql": drop, "confirmed": True})


# --- Claude Code's tools, through the editor's MCP server --------------------------------

def _mcp(client, method, params=None, token=True, mid=1):
    from routers import mcp
    headers = {"Authorization": f"Bearer {mcp.TOKEN}"} if token else {}
    return client.post(mcp.PATH, headers=headers,
                       json={"jsonrpc": "2.0", "id": mid, "method": method, "params": params or {}})


def _call(client, name, **arguments):
    result = _mcp(client, "tools/call", {"name": name, "arguments": arguments}).json()["result"]
    return result["content"][0]["text"], result["isError"]


def test_claude_code_reads_freely_and_changes_only_through_executar(ide):
    client, ws = ide
    assert _mcp(client, "initialize", token=False).status_code == 401  # only the Claude Code this editor starts
    hello = _mcp(client, "initialize", {"protocolVersion": "2025-06-18"}).json()["result"]
    assert hello["protocolVersion"] == "2025-06-18" and "tools" in hello["capabilities"]
    names = [t["name"] for t in _mcp(client, "tools/list").json()["result"]["tools"]]
    assert {"bancos_conexoes", "bancos_estrutura", "bancos_consultar", "bancos_executar", "bancos_plano"} <= set(names)

    client.post(f"{API}/connections", json={"scope": "project", "connection": {"name": "Loja", "kind": "sqlite", "file": "loja.db"}})
    text, failed = _call(client, "bancos_conexoes")
    assert not failed and '"Loja" — SQLite, of the project' in text

    text, failed = _call(client, "bancos_executar", conexao="loja",
                         sql="CREATE TABLE itens (id INTEGER PRIMARY KEY, nome TEXT);\n"
                             "INSERT INTO itens VALUES (1, 'caneta'), (2, 'lápis | grafite');")
    assert not failed and "2 row(s) changed" in text and "commit" in text

    text, failed = _call(client, "bancos_consultar", conexao="Loja", sql="SELECT * FROM itens ORDER BY id")
    assert not failed and "| id | nome |" in text and "| 2 | lápis \\| grafite |" in text

    text, failed = _call(client, "bancos_consultar", conexao="Loja", sql="SELECT 1; DELETE FROM itens")
    assert failed and "bancos_executar" in text
    # even what classify() can't see as a change is stopped by the read-only transaction
    text, failed = _call(client, "bancos_consultar", conexao="Loja", sql="WITH x AS (SELECT 1) SELECT * FROM x")
    assert not failed

    text, failed = _call(client, "bancos_executar", conexao="Loja",
                         sql="INSERT INTO itens VALUES (3, 'borracha'); INSERT INTO nada VALUES (1)")
    assert failed and "rollback" in text
    count, _ = _call(client, "bancos_consultar", conexao="Loja", sql="SELECT COUNT(*) AS n FROM itens")
    assert "| 2 |" in count  # the first insert didn't stay

    text, failed = _call(client, "bancos_estrutura", conexao="Loja", tabela="itens")
    assert not failed and "- id INTEGER (key)" in text and "- nome TEXT" in text
    text, failed = _call(client, "bancos_consultar", conexao="Nenhuma", sql="SELECT 1")
    assert failed and "The connections are: \"Loja\"" in text


@pytest.mark.parametrize("dialect", ["sqlite", "postgres", "oracle"])
def test_the_plan_never_runs_the_command(ide, dialect):
    client, _ = ide
    if dialect == "sqlite":
        connection = {"name": "plano", "kind": "sqlite", "file": "plano.db"}
    else:
        if not _reachable(DATABASES[dialect]["port"]):
            pytest.skip(f"no test {dialect} server running")
        connection = {**DATABASES[dialect], "name": "plano"}
    client.post(f"{API}/connections", json={"scope": "project", "password": connection.pop("password", None), "connection": connection})
    table = "ce_teste_plano"
    _call(client, "bancos_executar", conexao="plano", sql=f"DROP TABLE {table}")  # left over from a failed run
    text, failed = _call(client, "bancos_executar", conexao="plano",
                         sql=f"CREATE TABLE {table} (id INTEGER PRIMARY KEY, nome VARCHAR(20))")
    assert not failed, text
    _call(client, "bancos_executar", conexao="plano", sql=f"INSERT INTO {table} VALUES (1, 'um')")

    text, failed = _call(client, "bancos_plano", conexao="plano", sql=f"SELECT * FROM {table} WHERE id = 1")
    assert not failed and "was not run" in text and len(text.splitlines()) > 1, text
    text, failed = _call(client, "bancos_plano", conexao="plano", sql=f"DELETE FROM {table}")
    assert not failed, text
    count, _ = _call(client, "bancos_consultar", conexao="plano", sql=f"SELECT COUNT(*) AS n FROM {table}")
    assert "| 1 |" in count  # explained, not run
    if dialect == "oracle":  # and PLAN_TABLE keeps nothing
        left, _ = _call(client, "bancos_consultar", conexao="plano", sql="SELECT COUNT(*) AS n FROM plan_table")
        assert "| 0 |" in left

    for sql in (f"ANALYZE DELETE FROM {table}", f"DROP TABLE {table}", f"SELECT 1 FROM {table}; SELECT 2 FROM {table}",
                f"EXPLAIN ANALYZE DELETE FROM {table}"):
        text, failed = _call(client, "bancos_plano", conexao="plano", sql=sql)
        assert failed, sql
    count, _ = _call(client, "bancos_consultar", conexao="plano", sql=f"SELECT COUNT(*) AS n FROM {table}")
    assert "| 1 |" in count
    _call(client, "bancos_executar", conexao="plano", sql=f"DROP TABLE {table}")


def test_the_hook_lets_reading_through_and_asks_before_changing(ide, tmp_path):
    import threading
    from ce_plugins.claude_code import agent as agent_router
    _, ws = ide
    agent = agent_router._Agent(id="t", where=agent_router.Where(folder=ws, seen=str(ws)), spool=tmp_path / "spool")
    allow = agent_router._decide(agent, {"tool_name": "mcp__editor__bancos_consultar", "tool_use_id": "a",
                                         "tool_input": {"conexao": "x", "sql": "select 1"}})
    assert allow["hookSpecificOutput"]["permissionDecision"] == "allow"
    answer = {}
    asking = threading.Thread(target=lambda: answer.update(agent_router._decide(agent, {
        "tool_name": "mcp__editor__bancos_executar", "tool_use_id": "b",
        "tool_input": {"conexao": "x", "sql": "delete from t"}})))
    asking.start()
    for _ in range(100):
        if agent.pending:
            break
        threading.Event().wait(0.02)
    ask = next(e for e in agent.events if e["kind"] == "approval")
    assert ask["name"] == "mcp__editor__bancos_executar" and ask["input"]["sql"] == "delete from t"
    agent.pending["b"].set_result((False, "the user said no"))
    asking.join(5)
    assert answer["hookSpecificOutput"]["permissionDecision"] == "deny"


# --- connections of the company's vault (the core's vault.py) ----------------------------

class _Vault:
    """The editor's vault as these tests need it: the bundles the person's groups get, read
    one side at a time (as Sear Steel gives them), and what its history would have."""

    def __init__(self, monkeypatch, bundles, environment="staging"):
        import vault
        self.bundles, self.environment = bundles, environment
        self.on, self.error, self.reads, self.refuses = True, None, [], set()
        self.rules, self.noted = {}, []  # the company's policy, and what the editor notes for its history
        self.Error = vault.VaultError
        monkeypatch.setattr(vault, "policy", lambda refresh=False: {
            **vault.OPEN, "locked": False, "sources": [], "known": True, **self.rules})
        monkeypatch.setattr(vault, "record", lambda tool, assistant="", **what: self.noted.append((tool, what)))
        monkeypatch.setattr(vault, "connected", lambda: self.on)
        monkeypatch.setattr(vault, "bundles", self.listing)
        monkeypatch.setattr(vault, "read", self.read)

    def listing(self, refresh=False):
        if self.error:
            raise self.Error(self.error)
        return [{"name": name, "description": "", "environment": self.environment, "expired": False,
                 "kind": (entries.get("KIND") or "").lower() or None,
                 "assistant": any(k.startswith("AI_") for k in entries)}
                for name, entries in self.bundles.items()] if self.on else []

    def read(self, name, role="person"):
        if not self.on:
            raise self.Error("Este editor não está conectado ao cofre da empresa.", 401)
        entries = self.bundles.get(name)
        if entries is None:
            raise self.Error("Pacote de credenciais não encontrado.", 404)
        ai = {k[3:]: v for k, v in entries.items() if k.startswith("AI_")}
        if role == "assistant" and (not ai or name in self.refuses):
            raise self.Error("Este pacote não tem conta para o assistente de IA.", 403)
        self.reads.append((name, role))
        if role == "assistant":
            return {**{k: v for k, v in entries.items() if not k.startswith("AI_") and k not in ("USER", "PASSWORD")}, **ai}
        return {k: v for k, v in entries.items() if not k.startswith("AI_")}


def _customers(path, cpf):
    import sqlite3
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE clientes (id INTEGER PRIMARY KEY, nome TEXT, cpf TEXT)")
    db.execute("INSERT INTO clientes VALUES (1, 'Ana', ?)", (cpf,))
    db.commit()
    db.close()


def _sql(client, ref, sql):
    done = client.post(f"{API}/run", json={"ref": ref, "sql": sql})
    assert done.status_code == 200, done.text
    return done.json()["results"][0]


def test_a_vault_connection_opens_each_side_with_its_own_account(ide, monkeypatch, tmp_path):
    client, ws = ide
    _customers(ws / "loja.db", "123.456.789-09")           # what the person's account sees
    _customers(ws / "loja-mascarada.db", "***.***.***-09")  # what the assistants' account sees
    served = _Vault(monkeypatch, {
        "loja-homologacao": {"KIND": "SQLite", "FILE": "loja.db", "AI_FILE": "loja-mascarada.db"},
        "chaves-do-runner": {"WEBHOOK_TOKEN": "tok"},  # not a database: a service's variables
    })

    listed = client.get(f"{API}/connections").json()
    assert listed["vaultError"] is None
    [conn] = listed["connections"]
    assert (conn["ref"], conn["scope"], conn["name"], conn["kind"]) == ("vault:loja-homologacao", "vault", "loja-homologacao", "sqlite")
    assert conn["environment"] == "staging" and conn["assistant"] is True and conn["hasPassword"] is True
    assert "loja.db" not in json.dumps(listed)  # where the database is comes only when it opens
    assert served.reads == []  # listing reads no credential

    # the person: their side, asked of the vault at the moment of connecting
    assert client.post(f"{API}/connect", json={"ref": conn["ref"]}).json()["connected"] is True
    assert served.reads == [("loja-homologacao", "person")]
    assert _sql(client, conn["ref"], "SELECT cpf FROM clientes")["rows"] == [["123.456.789-09"]]

    # the assistant: a session of its own, with its side — the masked data, never the person's
    text, failed = _call(client, "bancos_conexoes")
    assert not failed and '"loja-homologacao" — SQLite, of the company\'s vault, staging' in text and "own account" in text
    text, failed = _call(client, "bancos_consultar", conexao="loja-homologacao", sql="SELECT nome, cpf FROM clientes")
    assert not failed and "***.***.***-09" in text and "123.456.789-09" not in text
    assert served.reads == [("loja-homologacao", "person"), ("loja-homologacao", "assistant")]
    text, _ = _call(client, "bancos_estrutura", conexao="loja-homologacao", tabela="clientes")
    assert "- cpf TEXT" in text
    assert len(served.reads) == 2  # its session stays open: the credential is taken once

    # nothing of it is kept on this computer, and it can't be changed here
    for name in ("bancos.json", "bancos-senhas.json"):
        kept = tmp_path / name
        assert not kept.exists() or "loja" not in kept.read_text()
    assert not (ws / ".fluxa-code" / "bancos.json").exists()
    body = {"scope": "global", "connection": {"name": "minha", "kind": "sqlite", "file": "loja.db"}}
    assert client.put(f"{API}/connections/{conn['ref']}", json=body).status_code == 400
    assert client.delete(f"{API}/connections/{conn['ref']}").status_code == 400
    assert client.get(f"{API}/connections").json()["connections"][0]["connected"] is True  # and stays open


def test_a_vault_connection_with_no_account_for_the_assistant_is_out_of_its_reach(ide, monkeypatch):
    client, ws = ide
    _customers(ws / "folha.db", "123.456.789-09")
    served = _Vault(monkeypatch, {"folha-producao": {"KIND": "sqlite", "FILE": "folha.db"}}, environment="production")
    # the same name in a connection of the person's own, to the same database: on a name both
    # have, the one the company governs is the one the assistant gets
    client.post(f"{API}/connections", json={"scope": "project", "connection": {"name": "folha-producao", "kind": "sqlite", "file": "folha.db"}})

    text, _ = _call(client, "bancos_conexoes")
    assert '"folha-producao" — SQLite, of the company\'s vault, production: NOT open' in text
    for tool, sql in (("bancos_consultar", "SELECT cpf FROM clientes"), ("bancos_executar", "DELETE FROM clientes"),
                      ("bancos_plano", "SELECT * FROM clientes")):
        text, failed = _call(client, tool, conexao="folha-producao", sql=sql)
        assert failed and "not open to" in text and "123.456.789-09" not in text, tool
    text, failed = _call(client, "bancos_estrutura", conexao="folha-producao")
    assert failed and "not open to" in text
    assert served.reads == []  # refused before any credential was asked for

    # the person still works there, with their own account
    assert client.post(f"{API}/connect", json={"ref": "vault:folha-producao"}).json()["connected"] is True
    assert _sql(client, "vault:folha-producao", "SELECT cpf FROM clientes")["rows"] == [["123.456.789-09"]]
    assert served.reads == [("folha-producao", "person")]

    # and the vault has the last word: an account its list announced and it now refuses
    served.bundles["folha-producao"]["AI_FILE"] = "folha.db"
    served.refuses.add("folha-producao")
    text, failed = _call(client, "bancos_consultar", conexao="folha-producao", sql="SELECT cpf FROM clientes")
    assert failed and "not open to" in text


def test_vault_connections_go_when_the_editor_leaves_the_vault(ide, monkeypatch):
    client, ws = ide
    _customers(ws / "loja.db", "123.456.789-09")
    served = _Vault(monkeypatch, {"loja": {"KIND": "sqlite", "FILE": "loja.db", "AI_FILE": "loja.db"}})
    client.post(f"{API}/connect", json={"ref": "vault:loja"})
    _call(client, "bancos_consultar", conexao="loja", sql="SELECT 1")
    assert "vault:loja" in backend.SESSIONS and "vault:loja" in tools.SESSIONS

    # the vault out of reach: its connections can't be listed, and what is open stays open
    served.error = "Não deu para falar com o cofre em https://cofre.test (ConnectError)."
    listed = client.get(f"{API}/connections").json()
    assert listed["connections"] == [] and "cofre.test" in listed["vaultError"]
    assert "vault:loja" in backend.SESSIONS and "vault:loja" in tools.SESSIONS

    # the editor disconnected from the vault (or the person left the group): the sessions close
    served.error, served.on = None, False
    listed = client.get(f"{API}/connections").json()
    assert listed["connections"] == [] and listed["vaultError"] is None
    assert "vault:loja" not in backend.SESSIONS and "vault:loja" not in tools.SESSIONS
    assert client.post(f"{API}/connect", json={"ref": "vault:loja"}).status_code == 401  # the vault's own refusal


def test_a_vault_bundle_that_cant_connect_says_what_it_lacks(ide, monkeypatch):
    client, _ = ide
    served = _Vault(monkeypatch, {"erp": {"KIND": "postgres", "USER": "ana", "PASSWORD": "senha"}})  # no HOST
    assert client.get(f"{API}/connections").json()["connections"][0]["kind"] == "postgres"
    refused = client.post(f"{API}/connect", json={"ref": "vault:erp"})
    assert refused.status_code == 400 and "host" in refused.json()["detail"].lower()
    # the vault changed under the list: a bundle that is no longer a connection, one that is gone
    served.bundles["erp"] = {"WEBHOOK_TOKEN": "tok"}
    no_kind = client.post(f"{API}/connect", json={"ref": "vault:erp"})
    assert no_kind.status_code == 400 and "KIND" in no_kind.json()["detail"]
    assert client.post(f"{API}/connect", json={"ref": "vault:sumiu"}).status_code == 404


def test_the_companys_policy_keeps_the_assistants_to_the_vaults_connections(ide, monkeypatch):
    client, ws = ide
    _customers(ws / "loja.db", "123.456.789-09")
    _customers(ws / "loja-mascarada.db", "***.***.***-09")
    served = _Vault(monkeypatch, {"loja-homologacao": {"KIND": "sqlite", "FILE": "loja.db", "AI_FILE": "loja-mascarada.db"}})
    # a connection of the person's own, to the same database, with what they can see in it
    client.post(f"{API}/connections", json={"scope": "project", "connection": {"name": "minha loja", "kind": "sqlite", "file": "loja.db"}})

    text, failed = _call(client, "bancos_consultar", conexao="minha loja", sql="SELECT cpf FROM clientes")
    assert not failed and "123.456.789-09" in text  # no rule: the assistant uses it, as before the vault

    served.rules = {"assistant_connections": "vault"}
    text, _ = _call(client, "bancos_conexoes")
    assert '"minha loja" — SQLite, of the project: NOT open to AI assistants' in text
    assert '"loja-homologacao" — SQLite, of the company\'s vault' in text and "own account" in text
    for tool, sql in (("bancos_consultar", "SELECT cpf FROM clientes"), ("bancos_executar", "DELETE FROM clientes"),
                      ("bancos_plano", "SELECT * FROM clientes")):
        text, failed = _call(client, tool, conexao="minha loja", sql=sql)
        assert failed and "lets AI assistants reach only the connections of the company's vault" in text and "123.456.789-09" not in text, tool
    text, failed = _call(client, "bancos_estrutura", conexao="minha loja")
    assert failed and "policy lets AI assistants reach only" in text
    text, failed = _call(client, "bancos_consultar", conexao="nao-existe", sql="SELECT 1")
    assert failed and 'The connections are: "loja-homologacao".' in text  # only what it can reach is offered
    text, failed = _call(client, "bancos_consultar", conexao="loja-homologacao", sql="SELECT cpf FROM clientes")
    assert not failed and "***.***.***-09" in text
    # the person's own work in their connection is theirs: the rule is about the assistants
    ref = next(c["ref"] for c in client.get(f"{API}/connections").json()["connections"] if c["name"] == "minha loja")
    assert client.post(f"{API}/connect", json={"ref": ref}).json()["connected"] is True


def test_the_policy_makes_readings_ask_first_and_caps_the_rows(ide, monkeypatch):
    from routers import mcp
    client, ws = ide
    served = _Vault(monkeypatch, {})
    client.post(f"{API}/connections", json={"scope": "project", "connection": {"name": "Loja", "kind": "sqlite", "file": "loja.db"}})
    _call(client, "bancos_executar", conexao="Loja", sql="CREATE TABLE n (i INTEGER); "
          + "INSERT INTO n VALUES " + ", ".join(f"({i})" for i in range(30)))
    reads = lambda name: mcp.tool(f"mcp__editor__{name}")["read_only"]  # noqa: E731 — as the assistants' panels ask it

    for name in ("bancos_estrutura", "bancos_consultar", "bancos_plano"):
        assert reads(name)({"conexao": "Loja"}) is True, name  # only reads: goes ahead, no question
    text, _ = _call(client, "bancos_consultar", conexao="Loja", sql="SELECT i FROM n")
    assert "30 row(s)" in text

    served.rules = {"assistant_reads_ask": True, "assistant_max_rows": 5}
    for name in ("bancos_estrutura", "bancos_consultar", "bancos_plano"):
        assert reads(name)({"conexao": "Loja"}) is False, name  # the panel asks the person first
    assert reads("bancos_conexoes") is True and reads("bancos_executar") is False  # names only; and this one always asked
    text, _ = _call(client, "bancos_consultar", conexao="Loja", sql="SELECT i FROM n")
    assert "5 row(s) (only the first 5" in text
    text, _ = _call(client, "bancos_consultar", conexao="Loja", sql="SELECT i FROM n", linhas=1000)
    assert "5 row(s) (only the first 5" in text  # asking for more doesn't pass the company's limit
    text, _ = _call(client, "bancos_consultar", conexao="Loja", sql="SELECT i FROM n", linhas=2)
    assert "2 row(s)" in text


def test_each_tool_says_what_is_worth_noting_of_the_call_and_never_its_content(ide, monkeypatch):
    client, ws = ide
    _customers(ws / "loja.db", "123.456.789-09")
    _customers(ws / "folha.db", "987.654.321-00")
    served = _Vault(monkeypatch, {"loja": {"KIND": "sqlite", "FILE": "loja.db", "AI_FILE": "loja.db"},
                                  "folha": {"KIND": "sqlite", "FILE": "folha.db"}})

    _call(client, "bancos_consultar", conexao="loja", sql="SELECT cpf FROM clientes; SELECT nome FROM clientes")
    assert served.noted[-1] == ("bancos_consultar", {"ok": True, "facts": {
        "connection": "loja", "scope": "vault", "statements": 2, "rows": 2}})
    _call(client, "bancos_executar", conexao="loja", sql="UPDATE clientes SET nome = 'Ana S.'")
    assert served.noted[-1] == ("bancos_executar", {"ok": True, "facts": {
        "connection": "loja", "scope": "vault", "statements": 1, "committed": True}})
    _call(client, "bancos_consultar", conexao="loja", sql="SELECT nada FROM clientes")  # the database refused
    assert served.noted[-1][1]["ok"] is False and served.noted[-1][1]["blocked"] is False
    assert served.noted[-1][1]["facts"]["connection"] == "loja"

    _call(client, "bancos_consultar", conexao="folha", sql="SELECT cpf FROM clientes")  # no account for the assistant
    assert served.noted[-1] == ("bancos_consultar", {"ok": False, "blocked": True, "facts": {
        "connection": "folha", "scope": "vault", "reason": "no_assistant_account"}})
    client.post(f"{API}/connections", json={"scope": "project", "connection": {"name": "minha", "kind": "sqlite", "file": "loja.db"}})
    served.rules = {"assistant_connections": "vault"}
    _call(client, "bancos_consultar", conexao="minha", sql="SELECT cpf FROM clientes")  # the policy
    assert served.noted[-1] == ("bancos_consultar", {"ok": False, "blocked": True, "facts": {
        "connection": "minha", "scope": "project", "reason": "policy_vault_only"}})

    told = repr(served.noted)
    for content in ("SELECT", "cpf", "123.456.789-09", "Ana"):
        assert content not in told, content  # what was asked and what came back never go


def test_a_rule_that_changes_holds_at_the_next_call_even_with_the_session_open(ide, monkeypatch):
    client, ws = ide
    _customers(ws / "loja.db", "123.456.789-09")
    served = _Vault(monkeypatch, {"loja": {"KIND": "sqlite", "FILE": "loja.db", "AI_FILE": "loja.db"}})
    client.post(f"{API}/connections", json={"scope": "project", "connection": {"name": "minha", "kind": "sqlite", "file": "loja.db"}})
    for name in ("loja", "minha"):  # the assistant's sessions on both are open
        assert not _call(client, "bancos_consultar", conexao=name, sql="SELECT 1")[1]

    del served.bundles["loja"]["AI_FILE"]  # the vault's administrator took the assistants' account away
    text, failed = _call(client, "bancos_consultar", conexao="loja", sql="SELECT cpf FROM clientes")
    assert failed and "not open to" in text and "123.456.789-09" not in text
    served.rules = {"assistant_connections": "vault"}  # and the company's policy changed
    text, failed = _call(client, "bancos_consultar", conexao="minha", sql="SELECT cpf FROM clientes")
    assert failed and "policy lets AI assistants reach only" in text and "123.456.789-09" not in text

    # for the extensions that keep sessions of their own: the same answer, asked at every use
    conns = {c["name"]: c for c in store.all_connections()}
    tools.reachable(conns["loja"]), tools.reachable(conns["minha"])  # the person: nothing in the way
    assert tools.opening(conns["minha"]) == (conns["minha"], None)
    with tools.as_assistant():
        for name, reason in (("loja", "no_assistant_account"), ("minha", "policy_vault_only")):
            with pytest.raises(tools.ToolError) as refused:
                tools.reachable(conns[name])
            assert refused.value.blocked and refused.value.facts["reason"] == reason
            with pytest.raises(tools.ToolError):
                tools.opening(conns[name])
    assert tools.side() == "person"


def test_the_csv_list_does_not_go_into_linked_folders(ide, tmp_path):
    client, ws = ide
    (ws / "dados").mkdir()
    (ws / "dados" / "clientes.csv").write_text("nome\nana\n", encoding="utf-8")
    (tmp_path / "fora").mkdir()
    (tmp_path / "fora" / "outro.csv").write_text("x\n", encoding="utf-8")
    links = {ws / "dados" / "volta": ws, ws / "dados" / "volta2": ws, ws / "para-fora": tmp_path / "fora"}
    for at, target in links.items():
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(target), str(at))
        else:
            at.symlink_to(target)
    assert client.get(f"{API}/csv/files").json() == {"files": ["dados/clientes.csv"]}


def test_a_connection_the_vault_doesnt_give_is_said_to_the_person_in_their_language_and_to_the_assistant_in_english(ide, monkeypatch):
    def refused(ref, role):
        raise HTTPException(502, "timeout")

    monkeypatch.setattr(store, "vault_side", refused)
    conn = {"ref": "vault:loja", "name": "Loja", "kind": "sqlite", "scope": "vault", "assistant": True}
    with pytest.raises(tools.ToolError, match="O cofre da empresa não entregou a conexão \"Loja\": timeout"):
        tools.opening(conn)
    with tools.as_assistant(), pytest.raises(tools.ToolError, match="The company's vault didn't give the connection \"Loja\": timeout"):
        tools.opening(conn)
