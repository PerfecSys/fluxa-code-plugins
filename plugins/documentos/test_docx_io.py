"""Word import/export of books (backend/docx_io.py): a book survives write → read, the
written .docx is a well-formed package (Word refuses files with dangling ids or
out-of-order properties), and real-world Word quirks — localized style ids, tracked
changes, fields, layout caches — are read the way the author sees the document."""

import io
import re
import shutil
import struct
import subprocess
import zipfile
import zlib
import xml.etree.ElementTree as ET

import pytest

from docx_io import read_docx, read_document, write_document, write_docx

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
EM, STRONG, CODE = {"type": "em"}, {"type": "strong"}, {"type": "code"}


def font(name):
    return {"type": "font", "attrs": {"name": name}}


GLORIA = font("Gloria Hallelujah")


# --------------------------------------------------------------------------- builders

def png(width: int = 40, height: int = 20) -> bytes:
    raw = b"".join(b"\x00" + b"\xff\x80\x00" * width for _ in range(height))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def t(text, *marks):
    node = {"type": "text", "text": text}
    if marks:
        node["marks"] = list(marks)
    return node


def link(href):
    return {"type": "link", "attrs": {"href": href, "title": None}}


def p(*content, align=None):
    node = {"type": "paragraph", "attrs": {"align": align}}
    if content:
        node["content"] = [t(c) if isinstance(c, str) else c for c in content]
    return node


def h(level, text):
    return {"type": "heading", "attrs": {"level": level}, "content": [t(text)]}


def bullets(*items):
    return {"type": "bullet_list", "attrs": {"tight": True}, "content": list(items)}


def ordered(order, *items):
    return {"type": "ordered_list", "attrs": {"order": order, "tight": True}, "content": list(items)}


def li(*blocks):
    return {"type": "list_item", "content": list(blocks)}


def doc(*blocks):
    return {"type": "doc", "content": list(blocks)}


BREAK = {"type": "hard_break"}
SCENE = {"type": "scene_break"}
PAGE = {"type": "page_break"}
PHOTO = png(40, 20)


def rich_book():
    chapter_one = doc(
        h(1, "O início"),
        p(t("Era "), t("uma", EM), t(" vez "), t("forte", STRONG), t(" e "), t("ambos", EM, STRONG),
          t(" com "), t("site", link("https://example.com/a?b=1&c=2")), t(" e "), t("x < 1", CODE), t(".")),
        p(t("Primeiro verso"), BREAK, t("segundo verso"),
          {"type": "footnote", "content": [t("Nota com "), t("itálico", EM), t(".")]}, t(" fim.")),
        SCENE,
        p("Depois da cena."),
        p("À direita", align="right"),
        {"type": "blockquote", "content": [p("Uma citação longa."), p("Segundo parágrafo da citação.")]},
        p({"type": "image", "attrs": {"src": "../imagens/foto.png", "alt": "Uma foto", "title": None}}),
        PAGE,
        p("Na nova página.", align="center"),
    )
    chapter_two = doc(
        h(1, "A travessia"),
        h(2, "Parte um"),
        bullets(li(p("um"), bullets(li(p("um.a")), li(p("um.b")))), li(p("dois"))),
        ordered(3, li(p("três")), li(p("quatro"))),
        p(t("O bilhete dizia: "), t("volto ", GLORIA), t("logo", GLORIA, EM), t(", "),
          t("Ana", GLORIA, link("https://example.com/ana")), t(".")),
        {"type": "code_block", "attrs": {"params": ""}, "content": [t("def f():\n    return 1")]},
        p(t("Fim."), {"type": "footnote", "content": [t("Segunda nota")]}),
    )
    return {
        "manifest": {"titulo": "Meu Livro", "subtitulo": "Um teste", "autor": "Ana Autora",
                     "pagina": "14x21", "fonte": "EB Garamond", "corpo": "12pt"},
        "sections": [
            {"kind": "abertura", "path": "capitulos/00-dedicatoria.md",
             "doc": doc(h(1, "Dedicatória"), p("Para quem lê no escuro.", align="center"))},
            {"kind": "capitulo", "path": "capitulos/01-o-inicio.md", "doc": chapter_one},
            {"kind": "capitulo", "path": "capitulos/02-a-travessia.md", "doc": chapter_two},
            {"kind": "final", "path": "capitulos/99-agradecimentos.md",
             "doc": doc(h(1, "Agradecimentos"), p("Obrigado."))},
        ],
    }


def assets(path):
    return PHOTO if path == "imagens/foto.png" else None


def parts(data: bytes) -> dict:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return {name: z.read(name) for name in z.namelist()}


def document_text(data: bytes) -> str:
    root = ET.fromstring(parts(data)["word/document.xml"])
    return "".join(el.text or "" for el in root.iter(f"{{{W}}}t"))


# --------------------------------------------------------------------------- round trip

def test_round_trip_keeps_the_book():
    book = rich_book()
    result = read_docx(write_docx(book, assets), "meu-livro.docx")

    assert result["titulo"] == "Meu Livro"
    assert result["autor"] == "Ana Autora"
    assert result["subtitulo"] == "Um teste"
    assert result["numerar_capitulos"] is True
    assert [(s["kind"], s["title"]) for s in result["sections"]] == [
        ("abertura", "Dedicatória"), ("capitulo", "O início"),
        ("capitulo", "A travessia"), ("final", "Agradecimentos")]

    [(name, data)] = result["images"].items()
    assert data == PHOTO and name.endswith(".png")

    expected = [s["doc"] for s in book["sections"]]
    expected[1]["content"][7]["content"][0]["attrs"]["src"] = "../imagens/" + name
    assert [s["doc"] for s in result["sections"]] == expected


def test_round_trip_is_stable():
    first = read_docx(write_docx(rich_book(), assets), "a.docx")
    images = first["images"]

    def asset(path):
        return images.get(path.removeprefix("imagens/"))

    book = {"manifest": {"titulo": first["titulo"], "autor": first["autor"]},
            "sections": [{"kind": s["kind"], "path": f"capitulos/{i:02d}.md", "doc": s["doc"]}
                         for i, s in enumerate(first["sections"])]}
    second = read_docx(write_docx(book, asset), "a.docx")
    assert [s["doc"] for s in second["sections"]] == [s["doc"] for s in first["sections"]]
    assert [s["kind"] for s in second["sections"]] == [s["kind"] for s in first["sections"]]


def test_numbering_off_is_remembered():
    book = rich_book()
    book["manifest"]["numerar_capitulos"] = False
    data = write_docx(book, assets)
    assert "Capítulo 1" not in document_text(data)
    assert read_docx(data)["numerar_capitulos"] is False


# --------------------------------------------------------------------------- package validity

PPR_ORDER = ["pStyle", "keepNext", "keepLines", "pageBreakBefore", "framePr", "widowControl", "numPr",
             "suppressLineNumbers", "pBdr", "shd", "tabs", "suppressAutoHyphens", "kinsoku", "wordWrap",
             "overflowPunct", "topLinePunct", "autoSpaceDE", "autoSpaceDN", "bidi", "adjustRightInd",
             "snapToGrid", "spacing", "ind", "contextualSpacing", "mirrorIndents", "suppressOverlap", "jc",
             "textDirection", "textAlignment", "textboxTightWrap", "outlineLvl", "divId", "cnfStyle", "rPr",
             "sectPr", "pPrChange"]
RPR_ORDER = ["rStyle", "rFonts", "b", "bCs", "i", "iCs", "caps", "smallCaps", "strike", "dstrike", "outline",
             "shadow", "emboss", "imprint", "noProof", "snapToGrid", "vanish", "webHidden", "color", "spacing",
             "w", "kern", "position", "sz", "szCs", "highlight", "u", "effect", "bdr", "shd", "fitText",
             "vertAlign", "rtl", "cs", "em", "lang", "eastAsianLayout", "specVanish", "oMath"]
STYLE_ORDER = ["name", "aliases", "basedOn", "next", "link", "autoRedefine", "hidden", "uiPriority",
               "semiHidden", "unhideWhenUsed", "qFormat", "locked", "personal", "rsid", "pPr", "rPr"]
SECT_ORDER = ["headerReference", "footerReference", "footnotePr", "endnotePr", "type", "pgSz", "pgMar",
              "paperSrc", "pgBorders", "lnNumType", "pgNumType", "cols", "formProt", "vAlign", "noEndnote",
              "titlePg", "textDirection", "bidi", "rtlGutter", "docGrid"]
LVL_ORDER = ["start", "numFmt", "lvlRestart", "pStyle", "isLgl", "suff", "lvlText", "lvlPicBulletId",
             "legacy", "lvlJc", "pPr", "rPr"]
SETTINGS_ORDER = ["zoom", "mirrorMargins", "defaultTabStop", "autoHyphenation", "characterSpacingControl",
                  "updateFields", "footnotePr", "endnotePr", "compat", "rsids", "themeFontLang",
                  "decimalSymbol", "listSeparator"]
TBLPR_ORDER = ["tblStyle", "tblpPr", "tblOverlap", "bidiVisual", "tblStyleRowBandSize", "tblStyleColBandSize",
               "tblW", "jc", "tblCellSpacing", "tblInd", "tblBorders", "shd", "tblLayout", "tblCellMar", "tblLook"]
TBLBORDERS_ORDER = ["top", "left", "start", "bottom", "right", "end", "insideH", "insideV"]
TCPR_ORDER = ["cnfStyle", "tcW", "gridSpan", "hMerge", "vMerge", "tcBorders", "shd", "noWrap", "tcMar",
              "textDirection", "tcFitText", "vAlign", "hideMark"]
TBL_ORDER = ["tblPr", "tblGrid", "tr"]
SEQUENCES = {"pPr": PPR_ORDER, "rPr": RPR_ORDER, "style": STYLE_ORDER, "sectPr": SECT_ORDER,
             "lvl": LVL_ORDER, "settings": SETTINGS_ORDER, "tblPr": TBLPR_ORDER, "tblBorders": TBLBORDERS_ORDER,
             "tcPr": TCPR_ORDER, "tbl": TBL_ORDER}


def assert_schema_order(root):
    """Word rejects a file whose properties are out of the schema's sequence."""
    for el in root.iter():
        local = el.tag.split("}")[-1]
        if not el.tag.startswith(f"{{{W}}}") or local not in SEQUENCES:
            continue
        order = SEQUENCES[local]
        names = [child.tag.split("}")[-1] for child in el]
        assert all(n in order for n in names), (local, names)
        assert [order.index(n) for n in names] == sorted(order.index(n) for n in names), (local, names)


def test_written_package_is_consistent():
    data = write_docx(rich_book(), assets)
    files = parts(data)
    roots = {name: ET.fromstring(body) for name, body in files.items() if name.endswith((".xml", ".rels"))}

    types = roots["[Content_Types].xml"]
    ct = "{http://schemas.openxmlformats.org/package/2006/content-types}"
    overrides = {o.get("PartName") for o in types.iter(ct + "Override")}
    defaults = {d.get("Extension") for d in types.iter(ct + "Default")}
    for name in files:
        if name != "[Content_Types].xml":
            assert "/" + name in overrides or name.rsplit(".", 1)[-1] in defaults, name
    for required in ("word/document.xml", "word/styles.xml", "word/settings.xml", "word/numbering.xml",
                     "word/footnotes.xml", "docProps/core.xml", "docProps/app.xml"):
        assert "/" + required in overrides

    def rel_ids(rels_name):
        rels = roots[rels_name]
        out = {}
        for rel in rels:
            out[rel.get("Id")] = rel
            if rel.get("TargetMode") != "External":
                target = ("word/" if rels_name.startswith("word/") else "") + rel.get("Target")
                assert target in files, target
        return out

    for part, rels_name in (("word/document.xml", "word/_rels/document.xml.rels"),
                            ("word/footnotes.xml", "word/_rels/footnotes.xml.rels")):
        known = rel_ids(rels_name) if rels_name in roots else {}
        for el in roots[part].iter():
            for attr in (f"{{{R}}}id", f"{{{R}}}embed"):
                if el.get(attr):
                    assert el.get(attr) in known, (part, el.get(attr))

    notes = {n.get(f"{{{W}}}id") for n in roots["word/footnotes.xml"]}
    assert {"-1", "0"} <= notes
    refs = [r.get(f"{{{W}}}id") for r in roots["word/document.xml"].iter(f"{{{W}}}footnoteReference")]
    assert refs == ["1", "2"] and set(refs) <= notes

    shape_ids = [d.get("id") for d in roots["word/document.xml"].iter(
        "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}docPr")]
    assert len(shape_ids) == len(set(shape_ids)) == 1

    for name in ("word/document.xml", "word/styles.xml", "word/numbering.xml", "word/settings.xml",
                 "word/footnotes.xml"):
        assert_schema_order(roots[name])

    core = roots["docProps/core.xml"]
    assert core.find("{http://purl.org/dc/elements/1.1/}title").text == "Meu Livro"
    assert core.find("{http://purl.org/dc/elements/1.1/}creator").text == "Ana Autora"


def test_written_document_layout():
    data = write_docx(rich_book(), assets)
    files = parts(data)
    document = files["word/document.xml"].decode()
    styles = files["word/styles.xml"].decode()

    # 14x21 cm page, the manifest's font/size/language as defaults
    assert '<w:pgSz w:w="7937" w:h="11906"/>' in document
    assert 'w:ascii="EB Garamond"' in styles and '<w:sz w:val="24"/>' in styles
    assert '<w:lang w:val="pt-BR"/>' in styles
    for name in ("heading 1", "heading 2", "heading 3", "Title", "Subtitle", "Quote", "Chapter Label",
                 "Scene Break", "Code", "footnote text", "footnote reference", "Hyperlink",
                 "List Paragraph", "caption"):
        assert f'<w:name w:val="{name}"/>' in styles
    # front matter titles stay out of the table of contents
    assert re.search(r'w:styleId="FrontMatterHeading">.*?<w:basedOn w:val="Heading1"/>.*?'
                     r'<w:outlineLvl w:val="9"/>', styles)
    assert 'TOC \\o "1-1" \\h \\z \\u' in document
    assert "<w:updateFields" in files["word/settings.xml"].decode()
    assert "PAGE" in files["word/footer1.xml"].decode()

    text = document_text(data)
    order = ["Meu Livro", "Um teste", "Ana Autora", "Sumário", "Dedicatória", "Capítulo 1", "O início",
             "* * *", "Capítulo 2", "A travessia", "Agradecimentos"]
    at = 0
    for piece in order:  # each one after the previous (the TOC repeats the titles first)
        at = text.index(piece, at) + len(piece)
    assert "Capítulo 3" not in text  # abertura/final are not numbered
    # the TOC is pre-filled with chapter and back-matter titles (not front matter)
    toc = re.findall(r'<w:pStyle w:val="TOC1"/></w:pPr>(.*?)</w:p>', document)
    assert [re.sub(r"<[^>]+>", "", x).replace(' TOC \\o "1-1" \\h \\z \\u ', "") for x in toc] == [
        "O início", "A travessia", "Agradecimentos"]

    # a passage in another font carries it on its runs (after the link's style)
    gloria = 'w:ascii="Gloria Hallelujah" w:hAnsi="Gloria Hallelujah" w:cs="Gloria Hallelujah" w:eastAsia="Gloria Hallelujah"'
    assert f'<w:rStyle w:val="Hyperlink"/><w:rFonts {gloria}/>' in document
    assert f'<w:rFonts {gloria}/><w:i/><w:iCs/>' in document

    numbering = files["word/numbering.xml"].decode()
    assert '<w:startOverride w:val="3"/>' in numbering
    assert files["word/media/image1.png"] == PHOTO


def test_images_fit_the_text_block():
    def section(src):
        return {"kind": "capitulo", "path": "capitulos/01.md",
                "doc": doc(h(1, "Fotos"), p({"type": "image", "attrs": {"src": src, "alt": "", "title": None}}))}

    images = {"imagens/largo.png": png(4000, 1000), "imagens/alto.png": png(100, 5000)}
    data = write_docx({"manifest": {"pagina": "A4"}, "sections": [section("../imagens/largo.png"),
                                                                  section("../imagens/alto.png")]},
                      images.get)
    root = ET.fromstring(parts(data)["word/document.xml"])
    extents = [(int(e.get("cx")), int(e.get("cy"))) for e in root.iter(
        "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}extent")]
    text_w = (11906 - 1304 - 1077) * 635
    text_h = (16838 - 1134 - 1134) * 635
    (wide_w, wide_h), (tall_w, tall_h) = extents
    assert wide_w == text_w and abs(wide_w / wide_h - 4) < 0.01
    assert tall_h == int(text_h * 0.6) and abs(tall_h / tall_w - 50) < 0.1
    assert '<w:pgSz w:w="11906" w:h="16838"/>' in parts(data)["word/document.xml"].decode()


def test_missing_and_remote_images_keep_their_alt_text():
    asked = []

    def asset(path):
        asked.append(path)
        return None

    book = {"manifest": {}, "sections": [{"kind": "capitulo", "path": "capitulos/01.md", "doc": doc(
        h(1, "Sem fotos"),
        p({"type": "image", "attrs": {"src": "../imagens/sumiu.png", "alt": "Um farol", "title": None}}),
        p({"type": "image", "attrs": {"src": "https://example.com/x.png", "alt": "Remota", "title": None}}),
    )}]}
    data = write_docx(book, asset)
    assert asked == ["imagens/sumiu.png"]
    assert not any(name.startswith("word/media/") for name in parts(data))
    text = document_text(data)
    assert "Um farol" in text and "Remota" in text


def table(*rows, aligns=()):
    """A Markdown table as format.js parses it: the first row is the header."""
    def cell(kind, value, col):
        attrs = {"colspan": 1, "rowspan": 1, "colwidth": None, "align": aligns[col] if col < len(aligns) else None}
        return {"type": kind, "attrs": attrs, "content": [t(value)] if value else []}
    return {"type": "table", "content": [
        {"type": "table_row", "content": [cell("table_header" if r == 0 else "table_cell", v, c) for c, v in enumerate(row)]}
        for r, row in enumerate(rows)]}


def test_tables_become_word_tables():
    data = write_document(doc(p("Antes."), table(["Coluna", "Tipo"], ["ID", "NUMBER(19)"], ["NOME", ""],
                                                 aligns=(None, "center")), p("Depois.")), assets)
    root = ET.fromstring(parts(data)["word/document.xml"])
    assert_schema_order(root)
    tbl = root.find(f".//{{{W}}}tbl")
    rows = tbl.findall(f"{{{W}}}tr")
    texts = [["".join(x.text or "" for x in tc.iter(f"{{{W}}}t")) for tc in tr.findall(f"{{{W}}}tc")] for tr in rows]
    assert texts == [["Coluna", "Tipo"], ["ID", "NUMBER(19)"], ["NOME", ""]]
    assert len(tbl.findall(f"{{{W}}}tblGrid/{{{W}}}gridCol")) == 2
    # the header: bold, and repeated at the top of each page
    assert rows[0].find(f"{{{W}}}trPr/{{{W}}}tblHeader") is not None
    assert rows[0].find(f".//{{{W}}}b") is not None and rows[1].find(f".//{{{W}}}b") is None
    assert [el.get(f"{{{W}}}val") for el in rows[1].iter(f"{{{W}}}jc")] == ["center"]
    # Word refuses a cell without a paragraph — the empty one has its own
    assert all(tc.find(f"{{{W}}}p") is not None for tc in tbl.iter(f"{{{W}}}tc"))
    assert '<w:name w:val="Table Text"/>' in parts(data)["word/styles.xml"].decode()
    # read back, the table is one again: header row, cells and alignment; the header's
    # bold was its role, not a mark; the room left below the table is not a paragraph
    blocks = read_document(data)["doc"]["content"]
    assert [b["type"] for b in blocks] == ["paragraph", "table", "paragraph"]
    assert cells_of(blocks[1]) == [[("Coluna", "table_header"), ("Tipo", "table_header")],
                                   [("ID", "table_cell"), ("NUMBER(19)", "table_cell")],
                                   [("NOME", "table_cell"), ("", "table_cell")]]
    assert all("marks" not in n for c in blocks[1]["content"][0]["content"] for n in c["content"])
    assert blocks[1]["content"][1]["content"][1]["attrs"]["align"] == "center"


def cells_of(block, attr="type"):
    """A table block's rows as (text, cell type or an attr) pairs."""
    return [[("".join(n.get("text", "") for n in c.get("content", [])), c[attr] if attr == "type" else c["attrs"][attr])
             for c in row["content"]] for row in block["content"]]


def test_a_cell_spanning_rows_keeps_the_cells_under_it_in_their_columns():
    # pasted from a web page: Markdown has no merging, but the .docx keeps it as vMerge
    spanning = table(["A", "B", "C"], ["1", "2", "3"], ["4", "5"])
    spanning["content"][1]["content"][0]["attrs"]["rowspan"] = 2
    data = write_document(doc(spanning), assets)
    root = ET.fromstring(parts(data)["word/document.xml"])
    assert_schema_order(root)
    rows = root.findall(f".//{{{W}}}tbl/{{{W}}}tr")
    texts = [["".join(x.text or "" for x in tc.iter(f"{{{W}}}t")) for tc in tr.findall(f"{{{W}}}tc")] for tr in rows]
    assert texts == [["A", "B", "C"], ["1", "2", "3"], ["", "4", "5"]]  # a placeholder under the span

    def merge(tc):
        el = tc.find(f"{{{W}}}tcPr/{{{W}}}vMerge")
        return None if el is None else el.get(f"{{{W}}}val") or "continue"
    assert [[merge(tc) for tc in tr.findall(f"{{{W}}}tc")] for tr in rows] == [
        [None, None, None], ["restart", None, None], ["continue", None, None]]
    back = read_document(data)["doc"]["content"][0]
    assert cells_of(back, "rowspan") == [[("A", 1), ("B", 1), ("C", 1)], [("1", 2), ("2", 1), ("3", 1)], [("4", 1), ("5", 1)]]


def test_empty_book_still_opens():
    data = write_docx({"manifest": {}, "sections": []}, lambda _p: None)
    files = parts(data)
    ET.fromstring(files["word/document.xml"])
    assert read_docx(data)["sections"][0]["kind"] == "capitulo"


# --------------------------------------------------------------------------- reading real Word files

NS_DECL = (f'xmlns:w="{W}" xmlns:r="{R}" '
           'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
           'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
           'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
           'xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape"')
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def make_docx(body: str, styles: str | None = None, numbering: str | None = None,
              footnotes: str | None = None, extra_rels: str = "", core: str | None = None) -> bytes:
    """A minimal .docx written the way Word lays its parts out."""
    rels = [f'<Relationship Id="rIdLink" Type="{REL}/hyperlink" Target="https://exemplo.com.br/" '
            'TargetMode="External"/>', extra_rels]
    files = {"word/document.xml": f"<w:document {NS_DECL}><w:body>{body}"
                                  "<w:sectPr><w:pgSz w:w=\"11906\" w:h=\"16838\"/></w:sectPr></w:body></w:document>"}
    if styles is not None:
        files["word/styles.xml"] = f"<w:styles {NS_DECL}>{styles}</w:styles>"
        rels.append(f'<Relationship Id="rIdStyles" Type="{REL}/styles" Target="styles.xml"/>')
    if numbering is not None:
        files["word/numbering.xml"] = f"<w:numbering {NS_DECL}>{numbering}</w:numbering>"
        rels.append(f'<Relationship Id="rIdNum" Type="{REL}/numbering" Target="numbering.xml"/>')
    if footnotes is not None:
        files["word/footnotes.xml"] = f"<w:footnotes {NS_DECL}>{footnotes}</w:footnotes>"
        rels.append(f'<Relationship Id="rIdNotes" Type="{REL}/footnotes" Target="footnotes.xml"/>')
    package_rels = [f'<Relationship Id="rId1" Type="{REL}/officeDocument" Target="word/document.xml"/>']
    if core is not None:
        files["docProps/core.xml"] = core
        package_rels.append('<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/'
                            'relationships/metadata/core-properties" Target="docProps/core.xml"/>')
    pr = 'xmlns="http://schemas.openxmlformats.org/package/2006/relationships"'
    files["word/_rels/document.xml.rels"] = f"<Relationships {pr}>{''.join(rels)}</Relationships>"
    files["_rels/.rels"] = f"<Relationships {pr}>{''.join(package_rels)}</Relationships>"
    files["[Content_Types].xml"] = ('<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                                    '<Default Extension="xml" ContentType="application/xml"/></Types>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    return buf.getvalue()


def para(text: str, style: str | None = None, ppr: str = "") -> str:
    props = (f'<w:pStyle w:val="{style}"/>' if style else "") + ppr
    return (f"<w:p>{f'<w:pPr>{props}</w:pPr>' if props else ''}"
            f'<w:r><w:t xml:space="preserve">{text}</w:t></w:r></w:p>')


PT_STYLES = """
<w:docDefaults><w:rPrDefault><w:rPr><w:sz w:val="24"/></w:rPr></w:rPrDefault></w:docDefaults>
<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>
<w:style w:type="paragraph" w:styleId="Ttulo"><w:name w:val="Title"/><w:basedOn w:val="Normal"/></w:style>
<w:style w:type="paragraph" w:styleId="Ttulo1"><w:name w:val="heading 1"/><w:basedOn w:val="Normal"/>
  <w:link w:val="Ttulo1Char"/><w:pPr><w:keepNext/><w:pageBreakBefore/><w:outlineLvl w:val="0"/></w:pPr>
  <w:rPr><w:b/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Ttulo2"><w:name w:val="heading 2"/><w:basedOn w:val="Normal"/>
  <w:pPr><w:outlineLvl w:val="1"/></w:pPr></w:style>
<w:style w:type="paragraph" w:styleId="MeuCaptulo"><w:name w:val="Meu Capítulo"/><w:basedOn w:val="Ttulo1"/></w:style>
<w:style w:type="paragraph" w:styleId="Citao"><w:name w:val="Quote"/><w:basedOn w:val="Normal"/>
  <w:rPr><w:i/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="PargrafodaLista"><w:name w:val="List Paragraph"/><w:basedOn w:val="Normal"/></w:style>
<w:style w:type="character" w:styleId="Ttulo1Char"><w:name w:val="Título 1 Char"/><w:link w:val="Ttulo1"/><w:rPr><w:b/></w:rPr></w:style>
<w:style w:type="character" w:styleId="Forte"><w:name w:val="Strong"/><w:rPr><w:b/></w:rPr></w:style>
"""

PT_NUMBERING = """
<w:abstractNum w:abstractNumId="0"><w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="bullet"/></w:lvl>
  <w:lvl w:ilvl="1"><w:start w:val="1"/><w:numFmt w:val="bullet"/></w:lvl></w:abstractNum>
<w:abstractNum w:abstractNumId="1"><w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="decimal"/></w:lvl></w:abstractNum>
<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>
<w:num w:numId="2"><w:abstractNumId w:val="1"/></w:num>
"""

PT_FOOTNOTES = """
<w:footnote w:type="separator" w:id="-1"><w:p><w:r><w:separator/></w:r></w:p></w:footnote>
<w:footnote w:type="continuationSeparator" w:id="0"><w:p><w:r><w:continuationSeparator/></w:r></w:p></w:footnote>
<w:footnote w:id="1"><w:p><w:pPr><w:pStyle w:val="Textodenotaderodap"/></w:pPr>
  <w:r><w:rPr><w:rStyle w:val="Refdenotaderodap"/></w:rPr><w:footnoteRef/></w:r>
  <w:r><w:t xml:space="preserve"> Uma nota </w:t></w:r><w:r><w:rPr><w:i/></w:rPr><w:t>importante</w:t></w:r></w:p>
  <w:p><w:r><w:t>Segunda linha.</w:t></w:r></w:p></w:footnote>
"""

LIST = '<w:pPr><w:numPr><w:ilvl w:val="{lvl}"/><w:numId w:val="{num}"/></w:numPr></w:pPr>'

PT_BODY = "".join([
    para("O Livro de Teste", "Ttulo"),
    # a table of contents field spanning paragraphs: its cached result is not book text
    '<w:p><w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText xml:space="preserve"> TOC \\o "1-3" '
    '</w:instrText></w:r><w:r><w:fldChar w:fldCharType="separate"/></w:r><w:r><w:t>O primeiro dia 3</w:t></w:r></w:p>',
    '<w:p><w:r><w:t>Agradecimentos 9</w:t></w:r><w:r><w:fldChar w:fldCharType="end"/></w:r></w:p>',
    para("Para minha avó, que me ensinou a ler.", ppr='<w:jc w:val="center"/>'),
    "<w:p/>",
    '<w:p><w:pPr><w:pStyle w:val="Ttulo1"/></w:pPr><w:r><w:rPr><w:rStyle w:val="Ttulo1Char"/></w:rPr>'
    "<w:t>O primeiro dia</w:t></w:r></w:p>",
    '<w:p><w:r><w:t xml:space="preserve">Era uma vez </w:t></w:r><w:r><w:lastRenderedPageBreak/><w:t>uma casa.</w:t></w:r></w:p>',
    '<w:p><w:r><w:t>Antes da quebra</w:t></w:r><w:r><w:br w:type="page"/></w:r><w:r><w:t>Depois da quebra</w:t></w:r></w:p>',
    '<w:p><w:r><w:t xml:space="preserve">Texto </w:t></w:r><w:del w:id="1" w:author="A"><w:r>'
    '<w:delText xml:space="preserve">apagado </w:delText></w:r></w:del><w:ins w:id="2" w:author="A"><w:r>'
    "<w:t>inserido</w:t></w:r></w:ins><w:r><w:t>.</w:t></w:r></w:p>",
    '<w:p><w:r><w:t xml:space="preserve">Página </w:t></w:r><w:r><w:fldChar w:fldCharType="begin"/></w:r>'
    '<w:r><w:instrText xml:space="preserve"> PAGE </w:instrText></w:r><w:r><w:fldChar w:fldCharType="separate"/></w:r>'
    '<w:r><w:t>7</w:t></w:r><w:r><w:fldChar w:fldCharType="end"/></w:r><w:r><w:t xml:space="preserve"> do livro.</w:t></w:r></w:p>',
    "<w:p><w:pPr><w:jc w:val=\"center\"/></w:pPr><w:r><w:t>* * *</w:t></w:r></w:p>",
    '<w:p><w:r><w:tab/><w:t xml:space="preserve">Um </w:t></w:r><w:r><w:rPr><w:rStyle w:val="Forte"/></w:rPr>'
    '<w:t>forte</w:t></w:r><w:r><w:t xml:space="preserve">, um </w:t></w:r><w:r><w:rPr><w:i/></w:rPr><w:t>itálico</w:t></w:r>'
    '<w:r><w:rPr><w:b w:val="0"/></w:rPr><w:t xml:space="preserve"> e nada</w:t></w:r><w:r><w:t>.</w:t></w:r></w:p>',
    "<w:p><w:r><w:t>guarda</w:t></w:r><w:r><w:noBreakHyphen/><w:t>chuva e pala</w:t></w:r>"
    "<w:r><w:softHyphen/><w:t>vra</w:t></w:r></w:p>",
    '<w:p><w:hyperlink r:id="rIdLink"><w:r><w:rPr><w:rStyle w:val="Hyperlink"/></w:rPr><w:t>um link</w:t></w:r>'
    '</w:hyperlink><w:r><w:rPr><w:rStyle w:val="Refdenotaderodap"/></w:rPr><w:footnoteReference w:id="1"/></w:r></w:p>',
    para("Uma seção", "Ttulo2"),
    para("Uma citação.", "Citao"),
    f'<w:p>{LIST.format(lvl=0, num=1)}<w:r><w:t>item um</w:t></w:r></w:p>',
    f'<w:p>{LIST.format(lvl=1, num=1)}<w:r><w:t>sub item</w:t></w:r></w:p>',
    f'<w:p>{LIST.format(lvl=0, num=2)}<w:r><w:t>primeiro</w:t></w:r></w:p>',
    "<w:tbl><w:tblPr/><w:tr><w:tc><w:tcPr/>" + para("célula A") + "</w:tc><w:tc>" + para("célula B")
    + "</w:tc></w:tr></w:tbl>",
    # a text box (with its VML fallback copy): neither copy is chapter text
    "<w:p><w:r><mc:AlternateContent><mc:Choice Requires=\"wps\"><w:drawing><wp:anchor><wp:docPr id=\"9\" name=\"Caixa\"/>"
    "<a:graphic><a:graphicData><wps:wsp><wps:txbx><w:txbxContent>" + para("caixa") + "</w:txbxContent></wps:txbx>"
    "</wps:wsp></a:graphicData></a:graphic></wp:anchor></w:drawing></mc:Choice><mc:Fallback><w:pict>"
    "<w:txbxContent>" + para("caixa") + "</w:txbxContent></w:pict></mc:Fallback></mc:AlternateContent></w:r>"
    "<w:r><w:t>Texto real.</w:t></w:r></w:p>",
    para("O segundo dia", "MeuCaptulo"),
    para("Primeira página."),
    para("Nova página.", ppr="<w:pageBreakBefore/>"),
    '<w:p><w:r><w:br w:type="page"/></w:r></w:p>',
    para("Agradecimentos", "Ttulo1"),
    para("Obrigado a todos."),
])


def test_reads_portuguese_word_document():
    data = make_docx(PT_BODY, PT_STYLES, PT_NUMBERING, PT_FOOTNOTES)
    result = read_docx(data, "C:\\Users\\ana\\O_Livro.docx")

    assert result["titulo"] == "O Livro de Teste"  # no core.xml: the Title paragraph
    assert result["autor"] == ""
    assert result["numerar_capitulos"] is True
    assert result["images"] == {}
    sections = result["sections"]
    assert [(s["kind"], s["title"]) for s in sections] == [
        ("abertura", "Abertura"), ("capitulo", "O primeiro dia"),
        ("capitulo", "O segundo dia"), ("final", "Agradecimentos")]

    assert sections[0]["doc"] == doc(h(1, "Abertura"), p("Para minha avó, que me ensinou a ler.", align="center"))
    note = {"type": "footnote", "content": [t("Uma nota "), t("importante", EM), BREAK, t("Segunda linha.")]}
    assert sections[1]["doc"]["content"] == [
        h(1, "O primeiro dia"),
        p("Era uma vez uma casa."),  # lastRenderedPageBreak is a layout cache, not a break
        p("Antes da quebra"), PAGE, p("Depois da quebra"),
        p("Texto inserido."),
        p("Página 7 do livro."),
        SCENE,
        p(t("Um "), t("forte", STRONG), t(", um "), t("itálico", EM), t(" e nada.")),
        p("guarda-chuva e palavra"),
        p(t("um link", link("https://exemplo.com.br/")), note),
        h(2, "Uma seção"),
        {"type": "blockquote", "content": [p("Uma citação.")]},
        bullets(li(p("item um"), bullets(li(p("sub item"))))),
        ordered(1, li(p("primeiro"))),
        table(["célula A", "célula B"]),  # one row: the header, as in Markdown
        p("Texto real."),
    ]
    assert sections[2]["doc"]["content"] == [h(1, "O segundo dia"), p("Primeira página."), PAGE, p("Nova página.")]
    assert sections[3]["doc"]["content"] == [h(1, "Agradecimentos"), p("Obrigado a todos.")]


def test_core_properties_win_and_title_page_is_not_a_chapter():
    core = ('<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Título Oficial</dc:title>'
            "<dc:creator>Bia Escritora</dc:creator></cp:coreProperties>")
    body = (para("Capa", "Ttulo") + para("Bia Escritora") + para("Capítulo 1", "Ttulo1")
            + para("Texto.") + para("Capítulo 2", "Ttulo1") + para("Mais."))
    result = read_docx(make_docx(body, PT_STYLES, core=core), "x.docx")
    assert (result["titulo"], result["autor"]) == ("Título Oficial", "Bia Escritora")
    assert [(s["kind"], s["title"]) for s in result["sections"]] == [
        ("capitulo", "Capítulo 1"), ("capitulo", "Capítulo 2")]
    assert result["numerar_capitulos"] is False  # the titles already carry the number


def test_title_page_author_line_but_not_the_dedication():
    centered = '<w:jc w:val="center"/>'
    body = (para("A Casa", "Ttulo") + para("por Carla Lima", ppr=centered)
            + '<w:p><w:r><w:br w:type="page"/></w:r></w:p>'
            + para("Para meu pai", ppr=centered)
            + para("Um", "Ttulo1") + para("Texto."))
    result = read_docx(make_docx(body, PT_STYLES), "x.docx")
    assert (result["titulo"], result["autor"]) == ("A Casa", "Carla Lima")
    assert result["sections"][0]["doc"] == doc(h(1, "Abertura"), p("Para meu pai", align="center"))


def test_bold_chapter_lines_without_heading_styles():
    bold = '<w:p><w:r><w:rPr><w:b/></w:rPr><w:t>{}</w:t></w:r></w:p>'
    body = (para("Um romance sem estilos") + bold.format("Capítulo 1") + para("Texto um.")
            + bold.format("Capítulo 2") + para("Texto dois.")
            + bold.format("Capítulo em que tudo acaba e o texto é longo demais para ser um título de capítulo"))
    result = read_docx(make_docx(body), "meu_romance.docx")  # no styles.xml at all
    assert result["titulo"] == "meu romance"
    assert result["numerar_capitulos"] is False
    assert [(s["kind"], s["title"]) for s in result["sections"]] == [
        ("abertura", "Abertura"), ("capitulo", "Capítulo 1"), ("capitulo", "Capítulo 2")]
    assert result["sections"][1]["doc"]["content"] == [h(1, "Capítulo 1"), p("Texto um.")]
    assert len(result["sections"][2]["doc"]["content"]) == 3


def test_document_without_any_heading_is_one_chapter():
    result = read_docx(make_docx(para("Só texto.") + para("Mais texto.")), "Conto_Curto.docx")
    [section] = result["sections"]
    assert (section["kind"], section["title"]) == ("capitulo", "Conto Curto")
    assert section["doc"]["content"] == [h(1, "Conto Curto"), p("Só texto."), p("Mais texto.")]
    assert result["numerar_capitulos"] is True


def test_chapter_labels_above_titles_are_folded():
    body = (para("Capítulo 1", "Ttulo1") + para("O começo", "Ttulo2") + para("Texto.")
            + para("Capítulo 2") + para("A volta", "Ttulo1") + para("Fim."))
    result = read_docx(make_docx(body, PT_STYLES), "x.docx")
    assert [s["title"] for s in result["sections"]] == ["O começo", "A volta"]
    assert result["numerar_capitulos"] is True
    assert result["sections"][1]["doc"]["content"] == [h(1, "A volta"), p("Fim.")]


def test_front_and_back_matter_by_title():
    body = "".join(para(x, "Ttulo1") + para("texto") for x in (
        "Dedicatória", "Prefácio", "Prólogo", "Um", "Dois", "Epílogo", "Sobre a autora", "Notas"))
    kinds = [(s["title"], s["kind"]) for s in read_docx(make_docx(body, PT_STYLES))["sections"]]
    assert kinds == [("Dedicatória", "abertura"), ("Prefácio", "abertura"), ("Prólogo", "capitulo"),
                     ("Um", "capitulo"), ("Dois", "capitulo"), ("Epílogo", "capitulo"),
                     ("Sobre a autora", "final"), ("Notas", "final")]


def test_images_are_extracted_with_alt_text():
    rels = (f'<Relationship Id="rIdImg" Type="{REL}/image" Target="media/image1.png"/>'
            f'<Relationship Id="rIdVml" Type="{REL}/image" Target="media/foto%20antiga.png"/>')
    drawing = ('<w:p><w:r><w:drawing><wp:inline><wp:extent cx="1" cy="1"/>'
               '<wp:docPr id="1" name="Imagem 1" descr="Um farol à noite"/><a:graphic><a:graphicData>'
               '<pic:pic xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture"><pic:blipFill>'
               '<a:blip r:embed="rIdImg"/></pic:blipFill></pic:pic></a:graphicData></a:graphic></wp:inline>'
               "</w:drawing></w:r></w:p>")
    vml = ('<w:p><w:r><w:pict><v:shape xmlns:v="urn:schemas-microsoft-com:vml"><v:imagedata r:id="rIdVml" '
           'xmlns:o="urn:schemas-microsoft-com:office:office" o:title="Antiga"/></v:shape></w:pict></w:r></w:p>')
    buf = io.BytesIO(make_docx(para("Fotos", "Ttulo1") + drawing + drawing + vml, PT_STYLES, extra_rels=rels))
    with zipfile.ZipFile(buf, "a") as z:
        z.writestr("word/media/image1.png", PHOTO)
        z.writestr("word/media/foto antiga.png", png(3, 3))
    result = read_docx(buf.getvalue(), "Álbum de Família.docx")
    assert sorted(result["images"]) == ["album-de-familia-foto-antiga.png", "album-de-familia-image1.png"]
    assert result["images"]["album-de-familia-image1.png"] == PHOTO
    content = result["sections"][0]["doc"]["content"]
    image = {"type": "image", "attrs": {"src": "../imagens/album-de-familia-image1.png",
                                        "alt": "Um farol à noite", "title": None}}
    assert content[1:] == [
        p(image), p(image),
        p({"type": "image", "attrs": {"src": "../imagens/album-de-familia-foto-antiga.png", "alt": "Antiga",
                                      "title": None}}),
    ]


def test_hyperlink_fields_and_hidden_text():
    body = (para("Links", "Ttulo1")
            + '<w:p><w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText xml:space="preserve"> HYPERLINK '
              '"https://site.com" </w:instrText></w:r><w:r><w:fldChar w:fldCharType="separate"/></w:r>'
              '<w:r><w:t>o site</w:t></w:r><w:r><w:fldChar w:fldCharType="end"/></w:r>'
              '<w:r><w:rPr><w:vanish/></w:rPr><w:t>oculto</w:t></w:r><w:r><w:t xml:space="preserve"> e </w:t></w:r>'
              '<w:fldSimple w:instr=" HYPERLINK &quot;https://b.org&quot; "><w:r><w:t>outro</w:t></w:r></w:fldSimple>'
              '<w:r><w:rPr><w:rFonts w:ascii="Consolas" w:hAnsi="Consolas"/></w:rPr><w:t xml:space="preserve"> x()</w:t></w:r></w:p>')
    content = read_docx(make_docx(body, PT_STYLES))["sections"][0]["doc"]["content"]
    assert content[1] == p(t("o site", link("https://site.com")), t(" e "), t("outro", link("https://b.org")),
                           t(" x()", CODE))


FONT_STYLES = """
<w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:asciiTheme="minorHAnsi" w:hAnsiTheme="minorHAnsi"/>
  </w:rPr></w:rPrDefault></w:docDefaults>
<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/>
  <w:rPr><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Ttulo1"><w:name w:val="heading 1"/><w:basedOn w:val="Normal"/>
  <w:pPr><w:outlineLvl w:val="0"/></w:pPr></w:style>
<w:style w:type="paragraph" w:styleId="Citao"><w:name w:val="Quote"/><w:basedOn w:val="Normal"/>
  <w:rPr><w:rFonts w:ascii="Georgia" w:hAnsi="Georgia"/></w:rPr></w:style>
<w:style w:type="character" w:styleId="Manuscrito"><w:name w:val="Manuscrito"/>
  <w:rPr><w:rFonts w:ascii="Caveat" w:hAnsi="Caveat"/></w:rPr></w:style>
"""


def run(text, face=None, style=None, props=""):
    if style:
        props = f'<w:rStyle w:val="{style}"/>' + props
    if face:
        props += f'<w:rFonts w:ascii="{face}" w:hAnsi="{face}"/>'
    return f'<w:r><w:rPr>{props}</w:rPr><w:t xml:space="preserve">{text}</w:t></w:r>'


def test_only_a_passage_in_another_font_becomes_a_font_span():
    body = (f'<w:p><w:pPr><w:pStyle w:val="Ttulo1"/></w:pPr>{run("Cartas", "Impact")}</w:p>'
            + "<w:p>" + run("Texto comum, ") + run("Calibri à mão, ", "Calibri")
            + run("tema, ", props='<w:rFonts w:asciiTheme="majorHAnsi" w:ascii="Caveat"/>')
            + run("pictograma, ", "Wingdings") + run("estilo de caractere", style="Manuscrito") + run(" e ")
            + run("x()", "Consolas") + run(" e ") + run("Querida Ana", "Caveat") + run(".") + "</w:p>"
            + f'<w:p><w:pPr><w:pStyle w:val="Citao"/></w:pPr>{run("Citação em Georgia.", "Georgia")}</w:p>'
            + para("Mais um parágrafo, comprido o bastante para ser a maior parte do texto do arquivo."))
    content = read_document(make_docx(body, FONT_STYLES))["doc"]["content"]
    assert content[:2] == [
        h(1, "Cartas"),  # a heading set entirely in one font: the font is the heading's look
        p(t("Texto comum, Calibri à mão, tema, pictograma, estilo de caractere e "), t("x()", CODE),
          t(" e "), t("Querida Ana", font("Caveat")), t(".")),
    ]
    assert content[2] == {"type": "blockquote", "content": [p("Citação em Georgia.")]}


def test_a_font_given_to_the_whole_text_by_hand_is_not_a_span():
    times = "Times New Roman"
    body = (f"<w:p>{run('Todo o texto foi posto em Times à mão, como faz quem seleciona tudo.', times)}</w:p>"
            f"<w:p>{run('Menos ', times)}{run('este bilhete', 'Reenie Beanie')}{run('.', times)}</w:p>"
            f"<w:p>{run('Nem esta, de nome &quot;estranho&quot;', 'Fonte {&quot;X&quot;}')}</w:p>")
    content = read_document(make_docx(body, FONT_STYLES))["doc"]["content"]
    assert content == [
        p("Todo o texto foi posto em Times à mão, como faz quem seleciona tudo."),
        p(t("Menos "), t("este bilhete", font("Reenie Beanie")), t(".")),
        p(t('Nem esta, de nome "estranho"', font("Fonte X"))),  # a name the Markdown can hold
    ]


def test_content_controls_and_scene_markers():
    def sdt(props, inner):
        return f"<w:sdt><w:sdtPr>{props}</w:sdtPr><w:sdtContent>{inner}</w:sdtContent></w:sdt>"

    body = (para("Cenas", "Ttulo1")
            + sdt("<w:showingPlcHdr/>", para("[Digite o subtítulo]"))
            + sdt('<w:docPartObj><w:docPartGallery w:val="Table of Contents"/></w:docPartObj>',
                  para("Sumário") + para("Cenas 1"))
            + sdt("", para("Real"))
            + "".join(para(marker) + para(f"depois de {marker}") for marker in ("⁂", "#", "~", "§", "* *", "***")))
    content = read_docx(make_docx(body, PT_STYLES))["sections"][0]["doc"]["content"]
    assert content[:2] == [h(1, "Cenas"), p("Real")]
    assert content[2:] == [x for m in ("⁂", "#", "~", "§", "* *", "***") for x in (SCENE, p(f"depois de {m}"))]


def test_not_a_docx():
    with pytest.raises(ValueError):
        read_docx(b"\xd0\xcf\x11\xe0 old binary .doc", "velho.doc")
    with pytest.raises(ValueError):
        read_docx(make_docx("").replace(b"word/document.xml", b"word/documento.xml"))


@pytest.mark.skipif(not shutil.which("soffice"), reason="LibreOffice (soffice) is not installed")
def test_libreoffice_converts_the_export(tmp_path):
    source = tmp_path / "livro.docx"
    source.write_bytes(write_docx(rich_book(), assets))
    subprocess.run(["soffice", "--headless", "--convert-to", "pdf", "--outdir", str(tmp_path), str(source)],
                   check=True, capture_output=True, timeout=180)
    pdf = tmp_path / "livro.pdf"
    assert pdf.exists() and pdf.read_bytes().startswith(b"%PDF")
