"""The PL/SQL indenter (plsql.js), run in a headless browser — the editor has no node.
Needs Playwright and a browser: its Chromium (`playwright install chromium`) or, on Windows,
Edge; without either, it skips."""

import mimetypes
from pathlib import Path

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

HERE = Path(__file__).resolve().parent
SHELL = next(Path.home().glob(".cache/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell"), None)
OPTS = {"tabWidth": 4, "useTabs": False, "keywordCase": "upper", "functionCase": "preserve",
        "dataTypeCase": "upper", "identifierCase": "preserve"}


def _launch(p):
    """Playwright's Chromium, or the system's Edge (on Windows it is always there); None: neither."""
    for options in ({"executable_path": str(SHELL) if SHELL else None}, {"channel": "msedge"}):
        try:
            return p.chromium.launch(**options)
        except sync_api.Error:
            continue
    return None


@pytest.fixture(scope="module")
def fmt():
    with sync_api.sync_playwright() as p:
        browser = _launch(p)
        if browser is None:
            pytest.skip("no browser: playwright install chromium")
        page = browser.new_page()

        def serve(route):
            path = HERE / route.request.url.split("/bancos/", 1)[1]
            route.fulfill(body=path.read_bytes(), content_type=mimetypes.guess_type(path.name)[0] or "text/javascript")
        page.route("http://editor.test/bancos/**", serve)
        page.route("http://editor.test/", lambda route: route.fulfill(body="<!doctype html>", content_type="text/html"))
        page.goto("http://editor.test/")

        def run(src, **opts):
            return page.evaluate("""async ([src, opts]) => {
                const { formatPlsql } = await import('http://editor.test/bancos/plsql.js');
                return formatPlsql(src, opts); }""", [src, {**OPTS, **opts}])
        yield run
        browser.close()


def test_a_block_with_every_kind_of_section(fmt):
    src = """declare
v_total number := 0;
begin
for r in c loop
if r.id > 10 then
v_total := v_total + 1;
elsif r.id > 5 then
  null;
else
    v_total := v_total - 1;
end if;
end loop;
select count(*)
  into v_total
  from clientes
 where uf = 'SP';
case v_total
when 0 then dbms_output.put_line('nenhum; begin');
else
dbms_output.put_line('vários; e '' aspas');
end case;
x := case when v_total > 1 then 'a' else 'b' end;
loop exit when v_total > 0; v_total := 1; end loop;
exception
when no_data_found then
null;
when others then
raise;
end;"""
    assert fmt(src) == """DECLARE
    v_total NUMBER := 0;
BEGIN
    FOR r IN c LOOP
        IF r.id > 10 THEN
            v_total := v_total + 1;
        ELSIF r.id > 5 THEN
            NULL;
        ELSE
            v_total := v_total - 1;
        END IF;
    END LOOP;
    SELECT count(*)
      INTO v_total
      FROM clientes
     WHERE uf = 'SP';
    CASE v_total
        WHEN 0 THEN dbms_output.put_line('nenhum; begin');
        ELSE
            dbms_output.put_line('vários; e '' aspas');
    END CASE;
    x := CASE WHEN v_total > 1 THEN 'a' ELSE 'b' END;
    LOOP EXIT WHEN v_total > 0; v_total := 1; END LOOP;
EXCEPTION
    WHEN NO_DATA_FOUND THEN
        NULL;
    WHEN OTHERS THEN
        RAISE;
END;"""


def test_a_package_body_nests_its_procedures(fmt):
    src = """create or replace package body pkg as
procedure registrar(p_id in number) is
v_x number;
begin
null;
end registrar;
function total return number is
begin
return 1;
end total;
end pkg;"""
    assert fmt(src) == """CREATE OR REPLACE PACKAGE BODY pkg AS
    PROCEDURE registrar(p_id IN NUMBER) IS
        v_x NUMBER;
    BEGIN
        NULL;
    END registrar;
    FUNCTION total RETURN NUMBER IS
    BEGIN
        RETURN 1;
    END total;
END pkg;"""


def test_a_word_after_an_end_starts_its_own_block(fmt):
    # the END of the line before is no "END LOOP" / "END PROCEDURE"
    src = "create package body p as\nprocedure a is\nbegin\nnull;\nend;\nprocedure b is\nbegin\nx := case when y then 1 end;\nloop\nexit;\nend loop;\nend;\nend p;"
    assert fmt(src) == """CREATE PACKAGE BODY p AS
    PROCEDURE a IS
    BEGIN
        NULL;
    END;
    PROCEDURE b IS
    BEGIN
        x := CASE WHEN y THEN 1 END;
        LOOP
            EXIT;
        END LOOP;
    END;
END p;"""


def test_strings_comments_names_and_binds_are_left_alone(fmt):
    src = """begin
-- begin end if loop
:new.id := q'[it's begin; end;]';
/* um
      comentário */
"Minha Coluna" := 'if x then';
end;"""
    assert fmt(src) == """BEGIN
    -- begin end if loop
    :new.id := q'[it's begin; end;]';
    /* um
      comentário */
    "Minha Coluna" := 'if x then';
END;"""


def test_the_cases_and_tabs_of_the_settings(fmt):
    src = "BEGIN\nIF X THEN\nNULL;\nEND IF;\nEND;"
    assert fmt(src, keywordCase="lower", useTabs=True) == "begin\n\tif X then\n\t\tnull;\n\tend if;\nend;"
    assert fmt(src, keywordCase="preserve", tabWidth=2) == "BEGIN\n  IF X THEN\n    NULL;\n  END IF;\nEND;"


def test_formatting_twice_changes_nothing(fmt):
    src = "create or replace trigger t before insert on c for each row\nbegin\nif :new.id is null then\nselect s.nextval into :new.id from dual;\nend if;\nend;"
    once = fmt(src)
    assert fmt(once) == once
