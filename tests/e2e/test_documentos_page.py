"""The Documentos plugin in the browser: what the page keeps of a Markdown file it doesn't draw
(the header between --- lines, the task lists), typed on and changed from outside."""

import json

from conftest import reload

HEADER = "---\ntitle: Ata\ntags: [a, b]\nautores:\n- Ana\n- Rui\nresumo: |\n  # não é título\n\n  fim\n---\n\n"
KEPT = {
    "header": f"{HEADER}# Oi\n\nfim\n",
    "header with its blank lines": "---\ntitle: x\n---\n\n\n# Oi\n",
    "header with no blank line after": "---\ntitle: x\n---\n# Oi\n",
    "header with a comment first": "---\n# de quem é\ntitle: x\n\n\"com aspas\": 1\n...\n\nfim\n",
    "empty header": "---\n---\n\nfim\n",
    "header alone": "---\ntitle: x\n---\n",
    "tasks": "- [ ] comprar\n- [x] feito\n- [X] feito também\n\nfim\n",
    "tasks inside": "- [ ] a\n  - [x] b *c*\n    - [ ] [d](e.md)\n\n1. [ ] um\n2. [x] dois\n",
    "tasks apart": "- [ ] a\n\n  mais de a\n\n- [x] b\n",
    "task with no text": "- [ ]\n- [x] b\n",
    "task in a quote": "> - [ ] a\n",
    "brackets that are not a task": "- \\[y\\] a\n- a \\[ \\] b\n- \\[ \\]a\n- \\[x\\]**a**\n\n\\[ \\] a\n\n- a\n\n  ## \\[ \\] a\n",
}
# what reads as scene breaks, not as a header
BREAKS = {
    "---\n\nEla disse: vem.\n\n---\n\nfim\n": "* * *\n\nEla disse: vem.\n\n* * *\n\nfim\n",
    "---\n- Oi.\n---\n\nfim\n": "* * *\n\n- Oi.\n\n* * *\n\nfim\n",
    "um\n\n---\ntitle: x\n---\n": "um\n\n* * *\n\n## title: x\n",
    "---\ntitle: x\n\nsem fim\n": "* * *\n\ntitle: x\n\nsem fim\n",
}
ROUND_TRIP = """async (texts) => {
    const { parseMarkdown, serializeMarkdown, schema } = await import("/plugins/documentos/format.js");
    return texts.map((text) => {
        const doc = parseMarkdown(text);
        doc.check();
        return [serializeMarkdown(doc), serializeMarkdown(schema.nodeFromJSON(JSON.parse(JSON.stringify(doc.toJSON()))))];
    });
}"""
EDITOR = ".ce-editor-group-active .ProseMirror"


def _open(page, name: str) -> None:
    reload(page)
    page.locator(f".ce-sidebar >> text='{name}'").first.click()
    page.wait_for_selector(f".ce-tab:has-text('{name}')")
    if not page.locator(EDITOR).count():
        page.locator("button:text-is('Visual')").click()
    page.wait_for_selector(EDITOR)


def test_the_page_gives_back_what_it_does_not_draw(page, server):
    for name, (text, again) in zip(KEPT, page.evaluate(ROUND_TRIP, list(KEPT.values())), strict=True):
        assert text == again == KEPT[name], name
    for source, (text, _) in zip(BREAKS, page.evaluate(ROUND_TRIP, list(BREAKS)), strict=True):
        assert text == BREAKS[source]


def test_pasted_text_keeps_its_rules_and_tasks(page, server):
    pasted = page.evaluate("""async (text) => {
        const { markdownSlice, schema, serializeMarkdown } = await import("/plugins/documentos/format.js");
        return serializeMarkdown(schema.nodes.doc.create(null, markdownSlice(text).content));
    }""", "---\ntitle: x\n---\n\n- [ ] a\n")
    assert pasted == "* * *\n\n## title: x\n\n- [ ] a\n"  # nothing hidden in the middle of a document


def test_typing_on_the_page_leaves_header_and_tasks_alone(page, server):
    target = server.root / "ata.md"
    target.write_text(f"{HEADER}# Ata\n\n- [ ] comprar\n- [x] feito\n\nfim\n", encoding="utf-8")
    _open(page, "ata.md")
    assert "title: Ata" not in page.inner_text(EDITOR)
    page.locator(f"{EDITOR} p:text-is('fim')").click()
    page.keyboard.press("End")
    page.keyboard.type("!")
    page.keyboard.press("Control+s")
    page.wait_for_function("!document.querySelector('.ce-tab-dirty')")
    assert target.read_text(encoding="utf-8") == f"{HEADER}# Ata\n\n- [ ] comprar\n- [x] feito\n\nfim!\n"

    # the file changes outside, header and all: the page follows, and the next save keeps both
    other = HEADER.replace("Ata", "Outra")
    target.write_text(f"{other}# Outra\n\nfim\n", encoding="utf-8")
    page.evaluate("window.dispatchEvent(new Event('focus'))")
    page.wait_for_selector(f"{EDITOR} h1:text-is('Outra')")
    page.locator(f"{EDITOR} p:text-is('fim')").click()
    page.keyboard.press("End")
    page.keyboard.type("?")
    page.keyboard.press("Control+s")
    page.wait_for_function("!document.querySelector('.ce-tab-dirty')")
    assert target.read_text(encoding="utf-8") == f"{other}# Outra\n\nfim?\n"
    page.keyboard.press("Control+z")  # what came from outside is not undone, its header neither
    page.keyboard.press("Control+s")
    page.wait_for_function("!document.querySelector('.ce-tab-dirty')")
    assert target.read_text(encoding="utf-8") == f"{other}# Outra\n\nfim\n"


# a file written by someone else's hand: what the page would write in another way
BY_HAND = ("Intro com [um link][ref] e *ênfase*.\n\n* um\n* dois\n\nlinha um\nlinha dois\n\n"
           "Termina[^n].\n\n[ref]: https://exemplo.com\n\n[^n]: A nota.\n")
EDIT = """async ([text, at, words]) => {
    // the page's own way: a change to one block, the others the very nodes they were
    const { parseMarkdown, serializeMarkdown, schema } = await import("/plugins/documentos/format.js");
    const base = parseMarkdown(text);
    const kids = [];
    base.content.forEach((n) => kids.push(n));
    if (words === null) kids.splice(at, 1);
    else kids.splice(at, 1, schema.nodes.paragraph.create(null, schema.text(words)));
    const doc = base.type.create(base.attrs, kids);
    return [serializeMarkdown(doc, base), serializeMarkdown(base, base)];
}"""


def test_a_change_on_the_page_rewrites_only_its_block(page, server):
    """Editing one paragraph keeps the rest of the file as it was written: the list with *, the
    paragraph broken in lines, the reference link and its definition, the note."""
    changed, same = page.evaluate(EDIT, [BY_HAND, 2, "linha única"])
    assert same == BY_HAND
    assert changed == BY_HAND.replace("linha um\nlinha dois", "linha única")
    gone, _ = page.evaluate(EDIT, [BY_HAND, 1, None])  # a block taken out
    assert gone == BY_HAND.replace("* um\n* dois\n\n", "")
    # the reference's paragraph changed: its definition stays, for whoever else points at it
    first, _ = page.evaluate(EDIT, [BY_HAND, 0, "Outra intro."])
    assert first == BY_HAND.replace("Intro com [um link][ref] e *ênfase*.", "Outra intro.")
    # a change that touches a note: the file is written whole (the notes numbered together)
    whole, _ = page.evaluate(EDIT, [BY_HAND, 3, "Sem nota."])
    assert "* um" not in whole and "- um" in whole and "[^n]" not in whole


def test_typing_on_the_page_leaves_the_rest_of_the_file_as_written(page, server):
    target = server.root / "escrito.md"
    target.write_text(BY_HAND, encoding="utf-8")
    _open(page, "escrito.md")
    page.locator(f"{EDITOR} p:has-text('linha um')").click()
    page.keyboard.press("End")
    page.keyboard.type("!")
    page.keyboard.press("Control+s")
    page.wait_for_function("!document.querySelector('.ce-tab-dirty')")
    assert target.read_text(encoding="utf-8") == BY_HAND.replace("linha um\nlinha dois", "linha um linha dois!")
    page.keyboard.press("Control+z")  # undone: the file as it was, byte by byte
    page.keyboard.press("Control+s")
    page.wait_for_function("!document.querySelector('.ce-tab-dirty')")
    assert target.read_text(encoding="utf-8") == BY_HAND


def test_a_document_with_a_header_goes_to_word_without_it(page, server):
    (server.root / "word.md").write_text(f"{HEADER}# Word\n\nfim\n", encoding="utf-8")
    doc = page.evaluate("""async (text) => {
        const { parseMarkdown } = await import("/plugins/documentos/format.js");
        return parseMarkdown(text).toJSON();
    }""", f"{HEADER}# Word\n\nfim\n")
    status = page.evaluate("""async (body) => (await fetch("/api/plugins/documentos/export-docx", {
        method: "POST", headers: { "Content-Type": "application/json" }, body,
    })).status""", json.dumps({"path": "word.md", "doc": doc}))
    assert status == 200 and (server.root / "word.docx").exists()


def test_another_extensions_text_goes_where_the_cursor_is(page, server):
    """app.editorInsert with the page on screen (the Bible's "Insert into the document")."""
    target = server.root / "estudo.md"
    target.write_text("# Estudo\n\num\n\n- a\n- b\n\n| x | y |\n|---|---|\n| 1 | 2 |\n\nfim\n", encoding="utf-8")
    _open(page, "estudo.md")
    page.evaluate("""async () => {
        const { contributions } = await import("/plugins.js");
        contributions.editors.push({ plugin: "teste", id: "olha", match: (file, app) => { window.seenApp = app; return 0; } });
    }""")

    def insert(text: str) -> bool:
        page.wait_for_timeout(100)  # the page learns of a click a moment later
        return page.evaluate("(text) => window.seenApp.editorInsert(text)", text)

    def saved() -> str:
        page.keyboard.press("Control+s")  # the page has the focus: the person goes on typing
        page.wait_for_function("!document.querySelector('.ce-tab-dirty')")
        return target.read_text(encoding="utf-8")

    page.locator(f"{EDITOR} p:text-is('um')").click()
    page.keyboard.press("End")
    page.keyboard.type("!")
    page.wait_for_function("!!window.seenApp")
    # blocks go after the one the cursor is in, one after the other, whole
    assert insert("\n> 16 Porque *Deus* amou\n>\n> — João 3:16\n\n") is True
    page.wait_for_selector(".ce-tab-dirty")
    assert insert("\n> 17 Porque Deus enviou\n") is True
    quotes = "> 16 Porque *Deus* amou\n>\n> — João 3:16\n\n> 17 Porque Deus enviou\n\n"
    table = "| x | y |\n|---|---|\n| 1 | 2 |\n\n"
    assert saved() == f"# Estudo\n\num!\n\n{quotes}- a\n- b\n\n{table}fim\n"
    # never inside a list or a table
    page.locator(f"{EDITOR} li p:text-is('a')").click()
    assert insert("## depois da lista\n") is True
    page.locator(f"{EDITOR} td:has-text('1')").click()
    assert insert("> depois da tabela\n") is True
    # a few words are words, in the line
    page.locator(f"{EDITOR} p:text-is('fim')").click()
    page.keyboard.press("End")
    assert insert(" da **ata**") is True
    body = f"# Estudo\n\num!\n\n{quotes}- a\n- b\n\n## depois da lista\n\n{table}> depois da tabela\n\nfim da **ata**\n"
    assert saved() == body
    # one undo takes back one insertion
    page.keyboard.press("Control+z")
    assert saved() == body.replace(" da **ata**", "")
    # an empty line gives its place
    page.keyboard.press("Control+End")
    page.keyboard.press("Enter")
    assert insert("> no fim\n") is True
    assert saved().endswith("\n\nfim\n\n> no fim\n")
