"""The Bancos plugin in the browser: a .sql file closed with its transaction waiting for a commit."""

import sqlite3

from conftest import api, reload

DIALOG = ".m-dialog:has-text('Alterações sem Commit')"


def _open(page, name: str) -> None:
    page.locator(f".ce-sidebar >> text='{name}'").first.click()
    page.wait_for_selector(f".ce-editor-group-active .ce-tab:has-text('{name}')")
    page.wait_for_selector(".ce-editor-group-active .CodeMirror")


def _change(page, name: str) -> None:
    """Runs the file's UPDATE, which waits for Commit."""
    _open(page, name)
    page.locator(".ce-editor-group-active .CodeMirror").click()
    page.keyboard.press("Control+Enter")
    page.locator(".m-dialog:visible button").last.click()  # "run the changes?"
    page.wait_for_selector(".m-dialog", state="detached")
    page.wait_for_selector(".bd-results button:has-text('Commit')")


def _tab(page, name: str):
    return page.locator(f".ce-tab:has-text('{name}')")


def test_closing_the_last_sql_of_a_connection_asks_about_its_transaction(page, server):
    database = server.root / "loja.db"
    with sqlite3.connect(database) as db:
        db.execute("CREATE TABLE produtos (id INTEGER PRIMARY KEY, preco INTEGER)")
        db.execute("INSERT INTO produtos VALUES (1, 10)")
    db.close()

    def price() -> int:
        other = sqlite3.connect(database, timeout=1)
        try:
            other.execute("UPDATE produtos SET id = id")  # another program writes: the file is not locked
            return other.execute("SELECT preco FROM produtos").fetchone()[0]
        finally:
            other.rollback()
            other.close()

    for name, value in (("muda.sql", 20), ("outro.sql", 30)):
        (server.root / name).write_text(f"UPDATE produtos SET preco = {value};\n", encoding="utf-8")
    api(page, "post", "/api/plugins/bancos/connections",
        data={"scope": "project", "connection": {"name": "Loja", "kind": "sqlite", "file": "loja.db"}})
    reload(page)

    _open(page, "outro.sql")
    _change(page, "muda.sql")
    page.keyboard.press("Alt+w")  # the other file still works on that connection: nothing to ask
    _tab(page, "muda.sql").wait_for(state="detached")
    assert page.locator(DIALOG).count() == 0

    page.keyboard.press("Alt+w")
    page.wait_for_selector(DIALOG)
    page.keyboard.press("Escape")  # giving up keeps the tab and the transaction
    page.wait_for_selector(DIALOG, state="detached")
    assert _tab(page, "outro.sql").count() == 1
    page.keyboard.press("Alt+w")
    page.locator(DIALOG).locator("button:has-text('Rollback')").click()
    _tab(page, "outro.sql").wait_for(state="detached")
    assert price() == 10

    _change(page, "muda.sql")
    page.keyboard.press("Alt+w")
    page.locator(DIALOG).locator("button:has-text('Commit')").click()
    _tab(page, "muda.sql").wait_for(state="detached")
    assert price() == 20


def test_the_formatters_example_speaks_the_interfaces_language(page, server):
    """Settings → SQL: the example follows the interface — in English, no «else 'não'»."""
    def preview():
        page.keyboard.press("Control+,")
        page.wait_for_selector(".ce-settings")
        page.click('.ce-settings-nav button:has-text("SQL")')
        page.wait_for_function("document.querySelector('.bd-fmt-preview')?.textContent.includes('total')")
        return page.inner_text(".bd-fmt-preview")

    page.wait_for_selector('.ce-sidebar-tab:has-text("Bancos")')
    assert "'não'" in preview() and "clientes" in preview()
    api(page, "put", "/api/config", data={"language": "en"})
    try:
        reload(page)
        page.wait_for_selector('.ce-sidebar-tab:has-text("Databases")')
        text = preview()
        assert "'no'" in text and "customers" in text and "orders" in text
        assert not any(word in text for word in ("'não'", "clientes", "pedidos", "nome", "'sim'"))
    finally:
        api(page, "put", "/api/config", data={"language": "pt-BR"})
