"""The Documentos plugin's endpoints (backend.py): images, and .docx in and out."""

import pytest
from fastapi.testclient import TestClient

import config_store
from main import app  # loads the plugins
from ce_plugins.documentos import docx_io  # noqa: E402 — after main loaded the plugins

API = "/api/plugins/documentos"
PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
       b"\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82")


@pytest.fixture
def ide(tmp_path, monkeypatch):
    monkeypatch.setattr(config_store, "CONFIG_PATH", tmp_path / "config.json")
    workspace = tmp_path / "ws"
    workspace.mkdir()
    config_store.save_config({"workspaceRoot": str(workspace)})
    with TestClient(app) as client:
        yield client, workspace


def doc(*blocks):
    return {"type": "doc", "content": list(blocks)}


def para(*inline):
    return {"type": "paragraph", "attrs": {"align": None}, "content": list(inline)}


def text(t, *marks):
    node = {"type": "text", "text": t}
    if marks:
        node["marks"] = [{"type": m} for m in marks]
    return node


def test_images_are_saved_with_unique_names_in_the_folder_asked(ide):
    client, ws = ide
    first = client.put(f"{API}/asset?name=Foto da Praia.PNG&folder=notas/imagens", content=b"png-1").json()["path"]
    second = client.put(f"{API}/asset?name=Foto da Praia.PNG&folder=notas/imagens", content=b"png-2").json()["path"]

    assert (first, second) == ("notas/imagens/foto-da-praia.png", "notas/imagens/foto-da-praia-2.png")
    assert client.get(f"{API}/asset?path={second}").content == b"png-2"
    assert client.put(f"{API}/asset?name=script.js", content=b"x").status_code == 400
    assert client.put(f"{API}/asset?name=a.png&folder=../fora", content=b"x").status_code == 400
    assert client.get(f"{API}/asset?path=../config.json").status_code == 400


def test_a_docx_in_the_workspace_becomes_a_document_beside_it(ide):
    client, ws = ide
    (ws / "cartas").mkdir()
    original = docx_io.write_document(doc(
        {"type": "heading", "attrs": {"level": 1}, "content": [text("Carta a Maria")]},
        para(text("Querida "), text("Maria", "em"), text(",")),
        {"type": "heading", "attrs": {"level": 1}, "content": [text("Segunda parte")]},
        para(text("Fim.")),
    ), lambda _: None)
    (ws / "cartas" / "Carta.docx").write_bytes(original)

    out = client.post(f"{API}/import-docx?source=cartas/Carta.docx").json()

    assert out["path"] == "cartas/Carta.md"
    blocks = out["doc"]["content"]
    # the whole text, as written: both headings, no chapter splitting, no title page
    assert [b["type"] for b in blocks] == ["heading", "paragraph", "heading", "paragraph"]
    assert "Maria" in str(blocks[1]) and "'em'" in str(blocks[1])
    assert (ws / "cartas" / "Carta.docx").read_bytes() == original  # never touched

    (ws / "cartas" / "Carta.md").write_text("já existe", encoding="utf-8")
    again = client.post(f"{API}/import-docx?source=cartas/Carta.docx").json()
    assert again["path"] == "cartas/Carta (2).md"


def test_a_docx_from_the_computer_goes_to_the_folder_given(ide):
    client, ws = ide
    data = docx_io.write_document(doc(para(text("Olá."))), lambda _: None)
    out = client.post(f"{API}/import-docx?filename=Relatório.docx&folder=docs", content=data).json()
    assert out["path"] == "docs/Relatório.md"
    assert client.post(f"{API}/import-docx?filename=x.docx", content=b"not a zip").status_code == 400


def test_export_writes_a_docx_beside_and_asks_before_replacing(ide):
    client, ws = ide
    (ws / "docs" / "imagens").mkdir(parents=True)
    (ws / "docs" / "imagens" / "a.png").write_bytes(PNG)
    body = {"path": "docs/Nota.md", "doc": doc(
        para(text("Com "), text("negrito", "strong"), text(".")),
        para({"type": "image", "attrs": {"src": "imagens/a.png", "alt": "Um ponto"}}),
    )}
    (ws / "docs" / "Nota.md").write_text("x", encoding="utf-8")

    assert client.post(f"{API}/export-docx", json=body).json() == {"path": "docs/Nota.docx"}
    data = (ws / "docs" / "Nota.docx").read_bytes()
    back = docx_io.read_document(data, "Nota.docx")
    assert "negrito" in str(back["doc"]) and len(back["images"]) == 1  # the image went in

    conflict = client.post(f"{API}/export-docx", json=body)
    assert conflict.status_code == 409 and conflict.json()["detail"] == "docs/Nota.docx"
    assert client.post(f"{API}/export-docx", json={**body, "overwrite": True}).status_code == 200


def test_a_plain_document_has_no_book_settings():
    data = docx_io.write_document(doc(para(text("Oi."))), lambda _: None)
    import zipfile, io  # noqa: E401
    settings = zipfile.ZipFile(io.BytesIO(data)).read("word/settings.xml").decode()
    assert "mirrorMargins" not in settings and "updateFields" not in settings


def test_highlighter_marks_become_words_highlights_and_come_back():
    marked = {"type": "text", "text": "rever isto", "marks": [{"type": "highlight", "attrs": {"color": "rosa"}}]}
    data = docx_io.write_document(doc(para(text("Antes "), marked, text("."))), lambda _: None)
    import zipfile, io  # noqa: E401
    body = zipfile.ZipFile(io.BytesIO(data)).read("word/document.xml").decode()
    assert '<w:highlight w:val="magenta"/>' in body

    back = docx_io.read_document(data, "x.docx")["doc"]["content"][0]["content"]
    assert {"type": "highlight", "attrs": {"color": "rosa"}} in next(n for n in back if n["text"] == "rever isto")["marks"]


def test_a_books_word_file_leaves_the_highlighter_out():
    marked = {"type": "text", "text": "rever", "marks": [{"type": "highlight", "attrs": {"color": "amarelo"}}]}
    data = docx_io.write_docx({"manifest": {"titulo": "Livro"}, "sections": [
        {"kind": "capitulo", "path": "capitulos/01.md", "doc": doc(para(marked))}]}, lambda _: None)
    import zipfile, io  # noqa: E401
    assert "w:highlight" not in zipfile.ZipFile(io.BytesIO(data)).read("word/document.xml").decode()


def test_font_spans_print_in_word_and_come_back():
    caveat = {"type": "font", "attrs": {"name": "Caveat"}}
    data = docx_io.write_document(doc(
        para(text("Um texto comprido o bastante para ser o do documento, e então: "),
             {"type": "text", "text": "Querida Ana", "marks": [caveat]},
             {"type": "text", "text": "x()", "marks": [caveat, {"type": "code"}]},
             {"type": "text", "text": "!", "marks": [{"type": "font", "attrs": {"name": 'A & "B" <C>'}}]}),
    ), lambda _: None)
    import zipfile, io, xml.etree.ElementTree as ET  # noqa: E401
    body = zipfile.ZipFile(io.BytesIO(data)).read("word/document.xml").decode()
    ET.fromstring(body)  # the odd name is escaped
    assert '<w:rFonts w:ascii="Caveat" w:hAnsi="Caveat" w:cs="Caveat" w:eastAsia="Caveat"/>' in body
    assert 'w:ascii="A &amp; &quot;B&quot; &lt;C&gt;"' in body
    assert body.count("<w:rFonts") == 2  # code keeps its monospace font

    back = docx_io.read_document(data, "x.docx")["doc"]["content"][0]["content"]
    assert {"type": "text", "text": "Querida Ana", "marks": [caveat]} in back
    assert {"type": "text", "text": "!", "marks": [{"type": "font", "attrs": {"name": "A B C"}}]} in back


def test_a_books_word_file_keeps_font_spans():
    letter = {"type": "text", "text": "volto logo",
              "marks": [{"type": "highlight", "attrs": {"color": "verde"}},
                        {"type": "font", "attrs": {"name": "Gloria Hallelujah"}}]}
    data = docx_io.write_docx({"manifest": {"titulo": "Livro"}, "sections": [
        {"kind": "capitulo", "path": "capitulos/01.md", "doc": doc(para(text("O bilhete: "), letter))}]},
        lambda _: None)
    import zipfile, io  # noqa: E401
    body = zipfile.ZipFile(io.BytesIO(data)).read("word/document.xml").decode()
    assert 'w:ascii="Gloria Hallelujah"' in body and "w:highlight" not in body
