"""The Bíblia plugin in the browser: a reference opens the reading column, a word opens
Strong's entry, a search lists hits. Needs the full database (scripts/build_bible_data.py)."""

from pathlib import Path

import pytest

from conftest import reload

DATA = Path(__file__).resolve().parents[2] / "plugins" / "biblia" / "data"
pytestmark = pytest.mark.skipif(not (DATA / "biblia.sqlite").exists() and not (DATA / "biblia.sqlite.xz").exists(),
                                reason="the Bible database is not built")


def test_a_reference_opens_the_chapter_with_its_original(page, server):
    page.click('.ce-sidebar-tab:has-text("Bíblia")')
    page.wait_for_selector(".bb-input", timeout=30000)  # the first use may unpack the database
    page.fill(".bb-input", "Jo 3:16")
    page.keyboard.press("Enter")
    page.wait_for_selector(".bb-verse.is-open .bb-word", timeout=30000)
    assert page.inner_text(".bb-bar-title") == "João 3"
    assert "Porque Deus amou o mundo" in page.inner_text(".bb-verse.is-open .bb-verse-text")
    page.click(".bb-verse.is-open .bb-word >> nth=2")
    page.wait_for_selector(".bb-strong-lemma")
    assert "ἀγαπάω" in page.inner_text(".bb-strong-lemma")
    page.click('.bb-tab:has-text("Referências")')
    page.wait_for_selector(".bb-xref")
    assert "Romanos 5:8" in page.inner_text(".bb-xrefs")


def test_words_are_searched_without_accents(page, server):
    page.click('.ce-sidebar-tab:has-text("Bíblia")')
    page.wait_for_selector(".bb-input", timeout=30000)
    page.fill(".bb-input", "amor eterno")
    page.keyboard.press("Enter")
    page.wait_for_selector(".bb-hit", timeout=30000)
    assert "Jeremias 31:3" in page.inner_text(".bb-results")
    page.click(".bb-hit >> nth=0")
    # the hit's verse, not the one the column showed before (the server's state stays between tests)
    page.wait_for_function("document.querySelector('.bb-verse.is-target .bb-verse-text')?.innerText.includes('amor eterno')")
    assert "amor eterno" in page.inner_text(".bb-verse.is-target .bb-verse-text")


def test_a_verse_goes_into_the_document_on_screen(page, server):
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    page.evaluate("navigator.clipboard.writeText('o que estava copiado')")
    target = server.root / "estudo.md"
    target.write_text("# Estudo\n\num\n\ndois\n", encoding="utf-8")
    reload(page)

    def verse(ref: str, chapter: str) -> None:
        page.click('.ce-sidebar-tab:has-text("Bíblia")')
        page.wait_for_selector(".bb-input", timeout=30000)
        page.fill(".bb-input", ref)
        page.keyboard.press("Enter")
        page.wait_for_selector(f".bb-bar-title:text-is('{chapter}')", timeout=30000)
        page.wait_for_selector(f".bb-verse.is-target[data-verse='{ref.split(':')[1]}']", timeout=30000)
        page.click(".bb-verse.is-target button[title='Inserir no documento']")

    def document() -> str:
        page.keyboard.press("Control+s")
        page.wait_for_function("!document.querySelector('.ce-tab-dirty')")
        return target.read_text(encoding="utf-8")

    # with no document open, it goes to the clipboard, and that is what is said
    verse("Jo 3:16", "João 3")
    page.wait_for_selector("text=/foi copiado/")
    assert "— João 3:16" in page.evaluate("navigator.clipboard.readText()")
    page.evaluate("navigator.clipboard.writeText('o que estava copiado')")

    page.click('.ce-sidebar-tab:has-text("Arquivos")')
    page.locator(".ce-sidebar >> text='estudo.md'").first.click()
    page.wait_for_selector(".ce-tab:has-text('estudo.md')")
    if not page.locator(".ce-editor-group-active .ProseMirror").count():
        page.click("button:text-is('Visual')")
    page.locator(".ProseMirror p:text-is('um')").click()
    verse("Jo 3:16", "João 3")
    page.wait_for_selector("text=Versículo inserido no documento.")
    first, rest = document().split("\n\n> 16 ", 1)
    assert first == "# Estudo\n\num" and rest.startswith("Porque Deus amou o mundo") and rest.endswith(")\n\ndois\n")
    # the same in the Markdown
    page.click("button:text-is('Markdown')")
    page.wait_for_selector(".ce-editor-group-active .CodeMirror")
    page.evaluate("document.querySelector('.ce-editor-group-active .CodeMirror').CodeMirror.setCursor(999, 0)")
    verse("Rm 5:8", "Romanos 5")
    page.wait_for_function("document.querySelector('.ce-editor-group-active .CodeMirror').CodeMirror.getValue().includes('Romanos 5:8')")
    assert page.evaluate("navigator.clipboard.readText()") == "o que estava copiado"
