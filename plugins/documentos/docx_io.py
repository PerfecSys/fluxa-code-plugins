"""Word (.docx) import and export, for documents and books.

The editor shows Markdown as ProseMirror documents (format.js). read_document turns a
.docx into one such document and write_document writes one back; for a book (the
Livro plugin) read_docx splits a manuscript into chapters and write_docx renders the
whole book — title page, contents, chapter labels. The files open cleanly in Word and
LibreOffice.

Standard library only (the app ships as a PyInstaller exe): zipfile and
ElementTree to read, hand-written XML strings to write.
"""

import copy
import datetime
import io
import posixpath
import re
import struct
import unicodedata
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile
from xml.sax.saxutils import escape

NS = {
    "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "wp": "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "pic": "http://schemas.openxmlformats.org/drawingml/2006/picture",
    "v": "urn:schemas-microsoft-com:vml",
    "o": "urn:schemas-microsoft-com:office:office",
    "mc": "http://schemas.openxmlformats.org/markup-compatibility/2006",
    "pr": "http://schemas.openxmlformats.org/package/2006/relationships",
    "dc": "http://purl.org/dc/elements/1.1/",
}

# Strict OOXML (ISO 29500 strict) uses other namespace URIs for the same
# vocabulary; mapping them back lets one parser read both flavours.
_STRICT_NS = {
    b"http://purl.oclc.org/ooxml/wordprocessingml/main": NS["w"].encode(),
    b"http://purl.oclc.org/ooxml/officeDocument/relationships": NS["r"].encode(),
    b"http://purl.oclc.org/ooxml/drawingml/main": NS["a"].encode(),
    b"http://purl.oclc.org/ooxml/drawingml/wordprocessingDrawing": NS["wp"].encode(),
    b"http://purl.oclc.org/ooxml/drawingml/picture": NS["pic"].encode(),
}


def _tag(prefix: str, local: str) -> str:
    return f"{{{NS[prefix]}}}{local}"


def _w(local: str) -> str:
    return _tag("w", local)


W_VAL = _w("val")
W_P, W_R, W_T, W_PPR, W_RPR = _w("p"), _w("r"), _w("t"), _w("pPr"), _w("rPr")
W_HYPERLINK, W_SDT, W_SDTCONTENT = _w("hyperlink"), _w("sdt"), _w("sdtContent")
W_TXBX = _w("txbxContent")
W_TBL, W_TR, W_TC = _w("tbl"), _w("tr"), _w("tc")
MC_ALT, MC_CHOICE, MC_FALLBACK = _tag("mc", "AlternateContent"), _tag("mc", "Choice"), _tag("mc", "Fallback")
R_ID, R_EMBED = _tag("r", "id"), _tag("r", "embed")

# Wrappers whose children are read as if they sat in the parent.
_INLINE_WRAPPERS = {_w(t) for t in ("ins", "moveTo", "smartTag", "customXml", "dir", "bdo")}
_BLOCK_WRAPPERS = {_w(t) for t in ("tr", "tc", "ins", "moveTo", "customXml")}

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".svg"}
MONO_FONTS = ("courier", "consolas", "mono", "menlo", "monaco", "lucida console", "source code",
              "fira code", "inconsolata")
PICTO_FONTS = ("wingdings", "webdings", "symbol")

SCENE_RE = re.compile(r"^(?:[*∗]{1,3}|#{1,3}|⁂|~{1,3}|§)$")
FALLBACK_HEADING_RE = re.compile(
    r"^(cap[ií]tulo|parte|pr[oó]logo|ep[ií]logo|introdu[cç][aã]o|pref[aá]cio)\b", re.I)
LABEL_RE = re.compile(r"^(cap[ií]tulo|chapter)\s+([0-9]+|[ivxlcdm]+|\w+)\.?$", re.I)
FRONT_RE = re.compile(r"^(dedicat[oó]ria|ep[ií]grafe|pref[aá]cio|apresenta[cç][aã]o)\b", re.I)
BACK_RE = re.compile(r"^(agradecimentos?|sobre (o|a) autora?|sobre os autores|posf[aá]cio|"
                     r"nota (do|da) autora?|notas)\b", re.I)
NUMBERED_TITLE_RE = re.compile(r"^(cap[ií]tulo|chapter)\b|^\d+\s*([.):\-–—]|$|\s)", re.I)
ROMAN_TITLE_RE = re.compile(r"^[IVXLCDM]+\s*([.):\-–—]|$)")

_QUOTE_NAMES = {"quote", "intense quote", "quotations", "block text", "block quote", "blockquote",
                "citação", "citacao", "citação intensa", "citações"}
_CODE_NAMES = {"code", "source code", "html preformatted", "preformatted text", "código", "codigo"}
_CODE_CHAR_NAMES = {"code char", "html code", "verbatim char", "source text", "código char"}
_EMPHASIS_NAMES = {"emphasis", "subtle emphasis", "intense emphasis", "ênfase"}
_STRONG_NAMES = {"strong", "forte", "intense emphasis"}
# Styles written by write_docx, so a re-import recovers what they meant.
_OWN_CLASSES = {
    "chapter label": ("label", 0),
    "front matter heading": ("front", 1),
    "back matter heading": ("back", 1),
    "scene break": ("scene", 0),
    "figure": ("figure", 0),
    "book author": ("author", 0),
}

ALIGN_FROM_JC = {"center": "center", "right": "right", "end": "right"}


# --------------------------------------------------------------------------- helpers

def _int(value, default=None):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _val(parent, local):
    """w:val of the w:<local> child, or None."""
    if parent is None:
        return None
    el = parent.find(_w(local))
    return None if el is None else el.get(W_VAL)


def _flag(parent, local):
    """An on/off property (<w:b/>, <w:b w:val="0"/>): None when absent."""
    if parent is None:
        return None
    el = parent.find(_w(local))
    if el is None:
        return None
    return (el.get(W_VAL) or "true").lower() not in ("0", "false", "off", "none")


def _mono(rpr) -> bool:
    fonts = rpr.find(_w("rFonts")) if rpr is not None else None
    if fonts is None:
        return False
    name = (fonts.get(_w("ascii")) or fonts.get(_w("hAnsi")) or "").lower()
    return any(m in name for m in MONO_FONTS)


def _font(rpr):
    """The font rPr sets for Latin text, or None — also for a theme font (+Body,
    +Headings), which overrides the name and is the document's own anyway."""
    fonts = rpr.find(_w("rFonts")) if rpr is not None else None
    if fonts is None or fonts.get(_w("asciiTheme")) or fonts.get(_w("hAnsiTheme")):
        return None
    return (fonts.get(_w("ascii")) or fonts.get(_w("hAnsi")) or "").strip() or None


def _font_name(name: str) -> str:
    """A font name as the book's Markdown can hold it ([trecho]{fonte="…"}): letters,
    digits, spaces, '-', '_' and '.' only."""
    return " ".join(re.sub(r"[^\w .-]", "", name).split())


def _slug(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def _filename_stem(filename: str) -> str:
    base = posixpath.basename((filename or "").replace("\\", "/"))
    stem = base.rsplit(".", 1)[0] if "." in base else base
    return re.sub(r"\s+", " ", stem.replace("_", " ")).strip()


def _text_node(text: str, marks: list) -> dict:
    node = {"type": "text", "text": text}
    if marks:
        node["marks"] = marks
    return node


# Word's highlight colors ↔ the highlighter's ([trecho]{.amarelo}).
WORD_HIGHLIGHTS = {"amarelo": "yellow", "verde": "green", "rosa": "magenta", "azul": "cyan"}
_HIGHLIGHT_OF_WORD = {
    "yellow": "amarelo", "darkYellow": "amarelo",
    "green": "verde", "darkGreen": "verde",
    "magenta": "rosa", "darkMagenta": "rosa", "red": "rosa", "darkRed": "rosa",
    "cyan": "azul", "darkCyan": "azul", "blue": "azul", "darkBlue": "azul",
}


def _marks(italic, bold, link, code, highlight=None, font=None) -> list:
    """Marks in the schema's order (highlight, font, em, strong, link, code)."""
    marks = []
    if highlight:
        marks.append({"type": "highlight", "attrs": {"color": highlight}})
    if font:
        marks.append({"type": "font", "attrs": {"name": font}})
    if italic:
        marks.append({"type": "em"})
    if bold:
        marks.append({"type": "strong"})
    if link:
        marks.append(link)
    if code:
        marks.append({"type": "code"})
    return marks


def _merge_text(nodes: list) -> list:
    """Adjacent text nodes with identical marks become one."""
    out = []
    for node in nodes:
        prev = out[-1] if out else None
        if (prev and node["type"] == "text" and prev["type"] == "text"
                and prev.get("marks") == node.get("marks")):
            out[-1] = {**prev, "text": prev["text"] + node["text"]}
        else:
            out.append(node)
    return out


def _clean_inlines(nodes: list) -> list:
    """Tabs → spaces, trim the paragraph's edges (whitespace and line breaks), merge runs."""
    out = []
    for node in nodes:
        if node["type"] == "text":
            text = node["text"].replace("\t", " ")
            if not text:
                continue
            node = {**node, "text": text}
        out.append(node)
    for edge, strip in ((0, str.lstrip), (-1, str.rstrip)):
        while out:
            node = out[edge]
            if node["type"] == "hard_break":
                out.pop(edge)
                continue
            if node["type"] == "text":
                text = strip(node["text"], " \t\u00a0")
                if not text:
                    out.pop(edge)
                    continue
                out[edge] = {**node, "text": text}
            break
    return _merge_text(out)


def _plain(nodes: list) -> str:
    parts = []
    for node in nodes or []:
        if node.get("type") == "text":
            parts.append(node.get("text", ""))
        elif node.get("type") == "hard_break":
            parts.append(" ")
    return re.sub(r"\s+", " ", "".join(parts)).strip()


def _is_scene_marker(nodes: list) -> bool:
    if any(n["type"] not in ("text", "hard_break") for n in nodes):
        return False
    return bool(SCENE_RE.match(re.sub(r"\s+", "", _plain(nodes))))


def _hyperlink_instr(instr: str):
    """URL of a HYPERLINK field instruction (None for internal \\l anchors)."""
    m = re.match(r"\s*HYPERLINK\s+(.*)", instr or "", re.I | re.S)
    if not m or re.search(r"\\l\b", m.group(1)):
        return None
    quoted = re.search(r'"([^"]+)"', m.group(1))
    if quoted:
        return quoted.group(1).strip()
    tokens = m.group(1).split()
    return tokens[0] if tokens and not tokens[0].startswith("\\") else None


def _field_hides_result(instr: str) -> bool:
    """A table of contents/index result repeats the book's text: never import it."""
    words = (instr or "").split()
    return bool(words) and words[0].upper() in ("TOC", "INDEX", "TOA")


# =========================================================================== reading

class _Styles:
    """styles.xml, resolved by style NAME: styleIds are localized ('Ttulo1' is 'heading 1')."""

    def __init__(self, root):
        self.by_id = {}
        self.default_para = None
        self.default_size = 20  # half-points; Word's built-in default is 10pt
        self.default_font = None
        if root is None:
            return
        defaults = root.find(f"{_w('docDefaults')}/{_w('rPrDefault')}/{_w('rPr')}")
        self.default_size = _int(_val(defaults, "sz"), 20)
        self.default_font = _font(defaults)
        for st in root.findall(_w("style")):
            sid = st.get(_w("styleId"))
            ppr, rpr = st.find(W_PPR), st.find(W_RPR)
            numpr = ppr.find(_w("numPr")) if ppr is not None else None
            info = {
                "type": st.get(_w("type")),
                "name": (_val(st, "name") or sid or "").strip().lower(),
                "based": _val(st, "basedOn"),
                "linked": st.find(_w("link")) is not None,
                "jc": _val(ppr, "jc"),
                "outline": _int(_val(ppr, "outlineLvl")),
                "numId": _val(numpr, "numId"),
                "ilvl": _int(_val(numpr, "ilvl")),
                "pbb": _flag(ppr, "pageBreakBefore"),
                "b": _flag(rpr, "b"),
                "i": _flag(rpr, "i"),
                "sz": _int(_val(rpr, "sz")),
                "font": _font(rpr),
                "mono": _mono(rpr),
            }
            self.by_id[sid] = info
            if info["type"] == "paragraph" and (st.get(_w("default")) or "").lower() in ("1", "true", "on"):
                self.default_para = sid

    def chain(self, sid) -> list:
        """The style and its basedOn ancestors, nearest first."""
        out, seen = [], set()
        while sid and sid in self.by_id and sid not in seen:
            seen.add(sid)
            out.append(self.by_id[sid])
            sid = self.by_id[sid]["based"]
        return out

    def prop(self, sid, key):
        for st in self.chain(sid):
            if st[key] is not None:
                return st[key]
        return None

    @property
    def body_size(self) -> int:
        return self.prop(self.default_para, "sz") or self.default_size

    def para_font(self, sid):
        """The font a paragraph style gives its text (or the document default's)."""
        return self.prop(sid, "font") or self.default_font

    @property
    def own(self) -> bool:
        """Was this file written by write_docx?"""
        return any(st["name"] in ("chapter label", "front matter heading") for st in self.by_id.values())

    def para_class(self, sid) -> tuple:
        """(class, heading level) of a paragraph style: by name first, then outline level."""
        chain = self.chain(sid)
        for st in chain:
            found = _class_from_name(st["name"])
            if found:
                return found
        for st in chain:
            if st["outline"] is not None:
                return ("heading", min(st["outline"] + 1, 3)) if st["outline"] < 9 else (None, 0)
        return (None, 0)

    def char_flag(self, sid, key):
        """Bold ('b') / italic ('i') set by a character style (Strong, Emphasis, …)."""
        names = _STRONG_NAMES if key == "b" else _EMPHASIS_NAMES
        for st in self.chain(sid):
            if st["name"] in names:
                return True
            # Linked char styles mirror a paragraph style (e.g. "heading 1 char").
            if st[key] is not None and not st["linked"]:
                return st[key]
        return None

    def char_code(self, sid) -> bool:
        return any(st["name"] in _CODE_CHAR_NAMES or (st["mono"] and not st["linked"])
                   for st in self.chain(sid))

    def char_size(self, sid):
        for st in self.chain(sid):
            if st["sz"] is not None and not st["linked"]:
                return st["sz"]
        return None


def _class_from_name(name: str):
    if name in _OWN_CLASSES:
        return _OWN_CLASSES[name]
    m = re.fullmatch(r"(?:heading|t[ií]tulo)\s*(\d)", name)
    if m:
        return ("heading", max(1, min(int(m.group(1)), 3)))
    if name in ("title", "título principal"):
        return ("title", 1)
    if name in ("subtitle", "subtítulo", "subtitulo"):
        return ("subtitle", 0)
    if name in _QUOTE_NAMES:
        return ("quote", 0)
    if name in _CODE_NAMES:
        return ("code", 0)
    if name in ("toc heading", "contents heading") or re.fullmatch(r"(?:toc|contents)\s*\d", name):
        return ("toc", 0)
    if name in ("list paragraph", "parágrafo da lista") or name.startswith("list continue"):
        return ("listpara", 0)
    if name in ("caption", "legenda"):
        return ("caption", 0)
    return None


class _Numbering:
    """numbering.xml: which list format (bullet or numbered) and start a paragraph's numPr means."""

    def __init__(self, root, styles: _Styles):
        self.styles = styles
        self.abstract = {}  # abstractNumId -> {"levels": {ilvl: (fmt, start)}, "link": styleId}
        self.nums = {}      # numId -> (abstractNumId, {ilvl: (fmt|None, start|None)})
        if root is None:
            return
        for a in root.findall(_w("abstractNum")):
            levels = {}
            for lvl in a.findall(_w("lvl")):
                levels[_int(lvl.get(_w("ilvl")), 0)] = (_val(lvl, "numFmt") or "decimal",
                                                        _int(_val(lvl, "start"), 1))
            self.abstract[a.get(_w("abstractNumId"))] = {"levels": levels, "link": _val(a, "numStyleLink")}
        for n in root.findall(_w("num")):
            overrides = {}
            for o in n.findall(_w("lvlOverride")):
                lvl = o.find(_w("lvl"))
                start = _int(_val(o, "startOverride"))
                if start is None and lvl is not None:
                    start = _int(_val(lvl, "start"))
                overrides[_int(o.get(_w("ilvl")), 0)] = (_val(lvl, "numFmt"), start)
            self.nums[n.get(_w("numId"))] = (_val(n, "abstractNumId"), overrides)

    def level(self, num_id, ilvl: int):
        """(is_bullet, start) for a list paragraph, or None when numId means 'no list'."""
        if not num_id or num_id == "0" or num_id not in self.nums:
            return None
        abs_id, overrides = self.nums[num_id]
        absn = self.abstract.get(abs_id) or {}
        levels = absn.get("levels") or {}
        if not levels and absn.get("link"):  # numStyleLink → the numbering style's own list
            linked = self.styles.prop(absn["link"], "numId")
            if linked in self.nums and linked != num_id:
                levels = (self.abstract.get(self.nums[linked][0]) or {}).get("levels") or {}
        fmt, start = levels.get(ilvl) or levels.get(0) or ("bullet", 1)
        o_fmt, o_start = overrides.get(ilvl, (None, None))
        fmt = o_fmt or fmt
        return (fmt in ("bullet", "none"), start if o_start is None else o_start)


class _Story:
    """Parsing state of one story: the document body, or one foot/endnote."""

    def __init__(self, rels: dict, in_note: bool = False):
        self.rels = rels
        self.in_note = in_note
        self.fields = []  # complex fields being read: [instruction, past "separate"]
        # Set per paragraph (fallback heading detection needs bold/size).
        self.para_bold = None
        self.para_size = 20
        self.para_font = None
        self.stats = []

    def visible(self) -> bool:
        """Outside field instructions, and not inside a TOC/index result."""
        return all(sep and not _field_hides_result(instr) for instr, sep in self.fields)

    def field_link(self):
        for instr, _sep in reversed(self.fields):
            href = _hyperlink_instr(instr)
            if href:
                return {"type": "link", "attrs": {"href": href, "title": None}}
        return None


_PAGE = object()  # page-break sentinel inside a paragraph's inline list


class DocxError(ValueError):
    """A file that isn't a readable .docx. `key` names the message for the interface
    (the Documentos plugin's catalogs); the text is the Portuguese one."""

    def __init__(self, key: str, text: str):
        super().__init__(text)
        self.key = key


class _Reader:
    def __init__(self, data: bytes, filename: str):
        try:
            self.zip = zipfile.ZipFile(io.BytesIO(data))
        except (zipfile.BadZipFile, ValueError, TypeError):
            raise DocxError("doc.notDocx", "O arquivo não é um .docx válido (o formato .doc antigo não é suportado).")
        self.parts = {name.lower(): name for name in self.zip.namelist()}
        self.stem = _filename_stem(filename)
        self.prefix = _slug(self.stem)
        self.images = {}       # output name -> bytes
        self._image_names = {}  # zip part -> output name
        self.notes = {}        # ("f"|"e", id) -> inline content

        package_rels = self._rels("")
        self.main = next((t for typ, t, ext in package_rels.values()
                          if typ.endswith("/officeDocument") and not ext), "word/document.xml")
        self.core = next((t for typ, t, ext in package_rels.values()
                          if typ.endswith("/core-properties") and not ext), "docProps/core.xml")
        self.doc_root = self._xml(self.main)
        if self.doc_root is None or self.doc_root.find(_w("body")) is None:
            raise DocxError("doc.noMainPart", "O .docx não tem o documento principal (word/document.xml).")
        self.doc_rels = self._rels(self.main)
        self.styles = _Styles(self._xml(self._related("styles")))
        self.numbering = _Numbering(self._xml(self._related("numbering")), self.styles)
        self.main_font = self._main_font()
        self._load_notes("f", "footnotes", "footnote")
        self._load_notes("e", "endnotes", "endnote")

    # ---- package -----------------------------------------------------------

    def _read(self, part):
        name = self.parts.get((part or "").lstrip("/").lower())
        return self.zip.read(name) if name else None

    def _xml(self, part):
        data = self._read(part)
        if data is None:
            return None
        for strict, transitional in _STRICT_NS.items():
            data = data.replace(strict, transitional)
        try:
            return ET.fromstring(data)
        except ET.ParseError:
            return None

    def _rels(self, part: str) -> dict:
        """rId -> (type, target, external) of a part ('' = the package)."""
        folder, base = posixpath.split(part)
        root = self._xml(posixpath.join(folder, "_rels", base + ".rels"))
        rels = {}
        if root is None:
            return rels
        for rel in root.findall(_tag("pr", "Relationship")):
            target = rel.get("Target") or ""
            external = (rel.get("TargetMode") or "").lower() == "external"
            if not external:
                target = target.lstrip("/") if target.startswith("/") else \
                    posixpath.normpath(posixpath.join(folder, urllib.parse.unquote(target)))
            rels[rel.get("Id")] = (rel.get("Type") or "", target, external)
        return rels

    def _related(self, kind: str):
        for typ, target, external in self.doc_rels.values():
            if typ.endswith("/" + kind) and not external:
                return target
        return None

    def core_props(self) -> tuple:
        root = self._xml(self.core)
        if root is None:
            return "", ""
        title = root.find(_tag("dc", "title"))
        creator = root.find(_tag("dc", "creator"))
        return ((title.text or "").strip() if title is not None else "",
                (creator.text or "").strip() if creator is not None else "")

    def _load_notes(self, key: str, kind: str, element: str):
        part = self._related(kind)
        root = self._xml(part)
        if root is None:
            return
        story = _Story(self._rels(part), in_note=True)
        for note in root.findall(_w(element)):
            if note.get(_w("type")) in ("separator", "continuationSeparator", "continuationNotice"):
                continue
            items = []
            self._collect(note, story, items)
            content = []
            for item in items:
                if item["t"] == "para" and item["inl"]:
                    if content:
                        content.append({"type": "hard_break"})
                    content.extend(item["inl"])
            if content:
                self.notes[(key, note.get(_w("id")))] = _merge_text(content)

    def _main_font(self) -> str:
        """The font most of the body's text is in (lowercase; "" when unknown)."""
        chars = {}
        for p in self.doc_root.find(_w("body")).iter(W_P):
            para = self.styles.para_font(_val(p.find(W_PPR), "pStyle") or self.styles.default_para)
            for r in _iter_pruned(p, W_R):
                font = (_font(r.find(W_RPR)) or para or "").lower()
                chars[font] = chars.get(font, 0) + sum(len(t.text or "") for t in r.findall(W_T))
        return max(chars, key=chars.get) if chars else ""

    def _span_font(self, rpr, story: _Story):
        """The font of a passage set in another one ([trecho]{fonte="…"}), or None.

        Word files carry fonts everywhere, so only a font set right on the run counts,
        and only when it is neither its paragraph's (the style's or the document
        default) nor the one most of the text is in — a manuscript whose whole text
        was given a font by hand has it on every run — nor pictographic. Code fonts
        never get here (they are the code mark), and a font that comes from a
        character style is ignored."""
        name = _font(rpr)
        key = (name or "").lower()
        if not key or key in ((story.para_font or "").lower(), self.main_font) or key.startswith(PICTO_FONTS):
            return None
        return _font_name(name) or None

    # ---- body → items (paragraph records and page breaks) -------------------

    def _collect(self, container, story: _Story, items: list):
        for el in container:
            tag = el.tag
            if tag == W_P:
                self._paragraph(el, story, items)
            elif tag == W_TBL:
                self._table(el, story, items)
            elif tag in _BLOCK_WRAPPERS:
                self._collect(el, story, items)
            elif tag == W_SDT:
                content = _sdt_content(el)
                if content is not None:
                    self._collect(content, story, items)
            elif tag == MC_ALT:
                choice = el.find(MC_CHOICE)
                if choice is not None:
                    self._collect(choice, story, items)
            # w:del, w:moveFrom, w:sectPr, bookmarks, comments …: nothing to read

    def _paragraph(self, p, story: _Story, items: list):
        ppr = p.find(W_PPR)
        sid = _val(ppr, "pStyle") or self.styles.default_para
        cls, level = self.styles.para_class(sid)
        direct_outline = _int(_val(ppr, "outlineLvl"))
        if direct_outline is not None and direct_outline < 9 and cls in (None, "listpara", "quote", "subtitle"):
            cls, level = "heading", min(direct_outline + 1, 3)

        direct_jc = _val(ppr, "jc")
        align = ALIGN_FROM_JC.get(direct_jc or self.styles.prop(sid, "jc"))
        if cls == "figure":  # write_docx centers images through the style
            align = ALIGN_FROM_JC.get(direct_jc) if direct_jc in ("right", "end") else None

        numpr = ppr.find(_w("numPr")) if ppr is not None else None
        num_id = _val(numpr, "numId") if numpr is not None else None
        ilvl = _int(_val(numpr, "ilvl")) if numpr is not None else None
        if num_id is None:
            num_id = self.styles.prop(sid, "numId")
        if ilvl is None:
            ilvl = self.styles.prop(sid, "ilvl") or 0
        lvl = self.numbering.level(num_id, ilvl)
        num = (num_id, min(max(ilvl, 0), 8), lvl[0], lvl[1]) if lvl else None

        story.para_bold = self.styles.prop(sid, "b")
        story.para_size = self.styles.prop(sid, "sz") or self.styles.body_size
        story.para_font = self.styles.para_font(sid)
        story.stats = []
        out = []
        self._inlines(p, story, out, None)

        page_before = _flag(ppr, "pageBreakBefore")
        if page_before is None:
            page_before = self.styles.prop(sid, "pbb")
        sect = ppr.find(_w("sectPr")) if ppr is not None else None
        sect_break = sect is not None and _val(sect, "type") not in ("continuous", "nextColumn")

        texts = [s for s in story.stats if s[0].strip()]
        bold = bool(texts) and all(b for _t, b, _s in texts)
        large = any(size > self.styles.body_size + 2 for _t, _b, size in texts)

        if page_before and cls not in ("toc", "label"):
            items.append({"t": "page"})
        parts = [[]]
        for node in out:
            if node is _PAGE:
                parts.append([])
            else:
                parts[-1].append(node)
        for k, part in enumerate(parts):
            if k:
                items.append({"t": "page"})
            line = "".join(n.get("text", "") if n["type"] == "text" else "\n"
                           for n in part if n["type"] in ("text", "hard_break"))
            inl = _clean_inlines(part)
            items.append({
                "t": "para", "cls": cls, "level": level, "align": align,
                "num": num if k == 0 else None, "inl": inl, "line": line,
                "text": _plain(inl), "bold": bold, "large": large,
                "empty": not _plain(inl) and not any(n["type"] in ("image", "footnote") for n in inl),
            })
        if sect_break:
            items.append({"t": "page"})

    def _table(self, tbl, story: _Story, items: list):
        """A table → one item with its rows of cells. A cell's paragraphs go on one line
        (a line break between them); gridSpan is its colspan and a vMerge its rowspan."""
        owners: dict[int, dict] = {}  # column → the cell a vMerge continues
        rows = []
        for tr in (el for el in tbl if el.tag == W_TR):
            row, col = [], 0
            for tc in (el for el in tr if el.tag == W_TC):
                tcpr = tc.find(_w("tcPr"))
                span = max(1, _int(_val(tcpr, "gridSpan"), 1) or 1)
                vmerge = tcpr.find(_w("vMerge")) if tcpr is not None else None
                if vmerge is not None and (vmerge.get(W_VAL) or "continue") != "restart":
                    if col in owners:
                        owners[col]["rowspan"] += 1
                    col += span
                    continue
                inner = []
                self._collect(tc, story, inner)
                pieces = [it for it in inner if it["t"] == "para" and not it["empty"]]
                pieces += [c for it in inner if it["t"] == "table" for r in it["rows"] for c in r if c["inl"]]
                inl = []
                for piece in pieces:  # a table inside a cell: its cells' text, in order
                    if inl:
                        inl.append({"type": "hard_break"})
                    inl.extend(piece["inl"])
                cell = {"inl": inl, "colspan": span, "rowspan": 1,
                        "align": pieces[0]["align"] if pieces and pieces[0]["t"] == "para" else None}
                if vmerge is not None:
                    owners[col] = cell
                else:
                    owners.pop(col, None)
                row.append(cell)
                col += span
            if row:
                rows.append(row)
        if rows:  # as the paragraph records are seen by the book's title/label passes
            items.append({"t": "table", "rows": rows, "cls": None, "level": 0, "align": None, "num": None,
                          "text": "", "empty": False, "bold": False, "large": False})

    # ---- inline content ----------------------------------------------------

    def _inlines(self, parent, story: _Story, out: list, link):
        for el in parent:
            tag = el.tag
            if tag == W_R:
                self._run(el, story, out, link)
            elif tag == W_HYPERLINK:
                rel = story.rels.get(el.get(R_ID))
                new_link = link
                if rel and rel[2]:
                    anchor = el.get(_w("anchor"))
                    href = rel[1] + ("#" + anchor if anchor else "")
                    new_link = {"type": "link", "attrs": {"href": href, "title": el.get(_w("tooltip"))}}
                self._inlines(el, story, out, new_link)
            elif tag in _INLINE_WRAPPERS:
                self._inlines(el, story, out, link)
            elif tag == W_SDT:
                content = _sdt_content(el)
                if content is not None:
                    self._inlines(content, story, out, link)
            elif tag == _w("fldSimple"):
                instr = el.get(_w("instr")) or ""
                if not _field_hides_result(instr):
                    href = _hyperlink_instr(instr)
                    self._inlines(el, story, out,
                                  {"type": "link", "attrs": {"href": href, "title": None}} if href else link)
            elif tag == MC_ALT:
                choice = el.find(MC_CHOICE)
                if choice is not None:
                    self._inlines(choice, story, out, link)
            # w:del / w:moveFrom (deleted text), proofErr, bookmarks, comment ranges: skipped

    def _run(self, r, story: _Story, out: list, link):
        rpr = r.find(W_RPR)
        cstyle = _val(rpr, "rStyle")
        bold = _flag(rpr, "b")
        if bold is None:
            bold = self.styles.char_flag(cstyle, "b")
        italic = _flag(rpr, "i")
        if italic is None:
            italic = self.styles.char_flag(cstyle, "i")
        code = _mono(rpr) or self.styles.char_code(cstyle)
        hidden = _flag(rpr, "vanish")
        size = _int(_val(rpr, "sz")) or self.styles.char_size(cstyle) or story.para_size
        effective_bold = story.para_bold if bold is None else bold
        highlight = _HIGHLIGHT_OF_WORD.get(_val(rpr, "highlight"))
        font = None if code else self._span_font(rpr, story)
        self._run_content(r, story, out, link, (italic, bold, code, effective_bold, size, highlight, font), hidden)

    def _run_content(self, run, story, out, link, fmt, hidden):
        italic, bold, code, effective_bold, size, highlight, font = fmt

        def text(value):
            if value:
                marks = _marks(italic, bold, link or story.field_link(), code, highlight, font)
                out.append(_text_node(value, marks))
                story.stats.append((value, effective_bold, size))

        skip_mark = False
        for child in run:
            tag = child.tag
            if tag == _w("fldChar"):
                kind = child.get(_w("fldCharType"))
                if kind == "begin":
                    story.fields.append(["", False])
                elif kind == "separate" and story.fields:
                    story.fields[-1][1] = True
                elif kind == "end" and story.fields:
                    story.fields.pop()
                continue
            if tag == _w("instrText"):
                if story.fields and not story.fields[-1][1]:
                    story.fields[-1][0] += child.text or ""
                continue
            if hidden or not story.visible():
                continue
            if tag == W_T:
                if skip_mark:  # the custom footnote mark that follows the reference
                    skip_mark = False
                    continue
                text(child.text or "")
            elif tag in (_w("tab"), _w("ptab")):
                text("\t")
            elif tag == _w("br"):
                kind = child.get(_w("type"))
                if kind == "page":
                    out.append(_PAGE)
                elif kind in (None, "textWrapping"):
                    out.append({"type": "hard_break"})
            elif tag == _w("cr"):
                out.append({"type": "hard_break"})
            elif tag == _w("noBreakHyphen"):
                text("-")
            elif tag == _w("sym"):
                text(_symbol(child))
            elif tag in (_w("footnoteReference"), _w("endnoteReference")):
                note = self.notes.get(("f" if tag == _w("footnoteReference") else "e", child.get(_w("id"))))
                if note and not story.in_note:
                    out.append({"type": "footnote", "content": copy.deepcopy(note)})
                skip_mark = (child.get(_w("customMarkFollows")) or "").lower() in ("1", "true", "on")
            elif tag == _w("drawing") and not story.in_note:
                out.extend(self._drawing_images(child, story))
            elif tag == _w("pict") and not story.in_note:
                out.extend(self._vml_images(child, story))
            elif tag == MC_ALT:
                choice = child.find(MC_CHOICE)
                if choice is not None:
                    self._run_content(choice, story, out, link, fmt, hidden)
            # lastRenderedPageBreak (layout cache, NOT a break), softHyphen, footnoteRef,
            # commentReference, w:object …: nothing

    # ---- images ------------------------------------------------------------

    def _drawing_images(self, drawing, story) -> list:
        doc_pr = next(_iter_pruned(drawing, _tag("wp", "docPr")), None)
        descr = (doc_pr.get("descr") or "").strip() if doc_pr is not None else ""
        title = (doc_pr.get("title") or "").strip() if doc_pr is not None else ""
        nodes = []
        for blip in _iter_pruned(drawing, _tag("a", "blip")):
            node = self._image(story, blip.get(R_EMBED), descr or title, title if descr else None)
            if node:
                nodes.append(node)
        return nodes

    def _vml_images(self, pict, story) -> list:
        nodes = []
        for data in _iter_pruned(pict, _tag("v", "imagedata")):
            alt = (data.get(_tag("o", "title")) or "").strip()
            node = self._image(story, data.get(R_ID), alt, None)
            if node:
                nodes.append(node)
        return nodes

    def _image(self, story, rid, alt, title):
        rel = story.rels.get(rid)
        if not rel or rel[2]:
            return None
        part = self.parts.get(rel[1].lower())
        if not part:
            return None
        name = self._image_names.get(part)
        if name is None:
            stem, ext = posixpath.splitext(posixpath.basename(part))
            ext = ext.lower()
            if ext not in IMAGE_EXTS:
                return None  # EMF/WMF/TIFF: the editor can't show them
            base = _slug(f"{self.prefix}-{stem}" if self.prefix else stem) or "imagem"
            name, n = base + ext, 2
            while name in self.images:
                name, n = f"{base}-{n}{ext}", n + 1
            self.images[name] = self.zip.read(part)
            self._image_names[part] = name
        return {"type": "image", "attrs": {"src": "../imagens/" + name, "alt": alt or None,
                                           "title": title or None}}

    # ---- items → book ------------------------------------------------------

    def read(self) -> dict:
        core_title, core_author = self.core_props()
        items = []
        self._collect(self.doc_root.find(_w("body")), _Story(self.doc_rels), items)

        block_title, subtitle, block_author = _strip_title_block(items, core_author)
        titulo = core_title or block_title or self.stem
        autor = core_author or block_author

        if not any(_is_h1(it) for it in items):
            _fallback_headings(items)
        labels = _strip_labels(items)
        blocks = self._blocks(items)
        own = self.styles.own
        sections = _split_sections(blocks, self.stem or titulo or "Capítulo 1", titulo, autor)
        _assign_kinds(sections, own)

        chapters = [s["title"] for s in sections if s["kind"] == "capitulo"]
        if labels:
            numerar = True
        elif own or not chapters:
            numerar = not chapters
        else:
            numbered = sum(1 for t in chapters if NUMBERED_TITLE_RE.match(t) or ROMAN_TITLE_RE.match(t))
            numerar = numbered * 2 <= len(chapters)

        return {
            "titulo": titulo,
            "subtitulo": subtitle,
            "autor": autor,
            "numerar_capitulos": numerar,
            "sections": [{"kind": s["kind"], "title": s["title"],
                          "doc": {"type": "doc", "content": s["blocks"]}} for s in sections],
            "images": self.images,
        }

    def read_document(self) -> dict:
        """The whole text as one document, as written: no title page lifted out,
        no chapters, no labels taken away."""
        core_title, _ = self.core_props()
        items = []
        self._collect(self.doc_root.find(_w("body")), _Story(self.doc_rels), items)
        blocks = self._blocks(items)
        for block in blocks:
            block.pop("_hint", None)
        return {"title": core_title or self.stem,
                "doc": {"type": "doc", "content": _tidy_breaks(blocks) or [{"type": "paragraph"}]},
                "images": self.images}

    def _blocks(self, items: list) -> list:
        """Paragraph records → ProseMirror blocks (lists, quotes and code grouped)."""
        blocks = []
        lists = _ListBuilder(blocks)
        quote, code = None, None
        for it in items:
            if it["t"] == "page":
                lists.close()
                quote = code = None
                blocks.append({"type": "page_break"})
                continue
            if it["t"] == "table":
                lists.close()
                quote = code = None
                blocks.append(_table_block(it["rows"]))
                continue
            cls = it["cls"]
            if cls == "code":
                lists.close()
                quote = None
                if code is None:
                    code = []
                    blocks.append({"type": "code_block", "attrs": {"params": ""}, "_lines": code})
                code.append(it["line"])
                continue
            code = None
            if it["empty"] or cls in ("toc", "label"):
                continue  # spacing paragraphs; a skipped TOC / own "Capítulo N" label
            inl = it["inl"]
            if it["level"]:
                lists.close()
                quote = None
                heading = {"type": "heading", "attrs": {"level": it["level"]}, "content": _unbold(inl)}
                if cls in ("front", "back"):
                    heading["_hint"] = "abertura" if cls == "front" else "final"
                blocks.append(heading)
                continue
            if cls == "scene" or _is_scene_marker(inl):
                lists.close()
                quote = None
                blocks.append({"type": "scene_break"})
                continue
            para = {"type": "paragraph", "attrs": {"align": it["align"]}, "content": inl}
            if cls == "caption" and blocks and _caption_of(blocks[-1]) == it["text"]:
                continue  # write_docx's caption under an image repeats its alt text
            if it["num"] and cls in (None, "listpara"):
                quote = None
                lists.add(para, *it["num"])
            elif cls == "listpara" and lists.open:
                lists.continuation(para)
            elif cls == "quote":
                lists.close()
                if quote is None:
                    quote = {"type": "blockquote", "content": []}
                    blocks.append(quote)
                quote["content"].append(para)
            else:
                lists.close()
                quote = None
                blocks.append(para)
        for block in blocks:
            if block["type"] == "code_block":
                text = "\n".join(block.pop("_lines")).strip("\n")
                if text:
                    block["content"] = [{"type": "text", "text": text}]
        return [b for b in blocks if b["type"] != "code_block" or "content" in b]


class _ListBuilder:
    """Nests consecutive list paragraphs by ilvl; a new numId at a level starts a new list."""

    def __init__(self, blocks: list):
        self.blocks = blocks
        self.stack = []   # [{"lvl", "num", "bullet", "node"}]
        self.counts = {}  # (numId, ilvl) -> items so far (Word continues numbering per numId)

    @property
    def open(self) -> bool:
        return bool(self.stack)

    def close(self):
        self.stack = []

    def add(self, para, num_id, ilvl, bullet, start):
        while self.stack and self.stack[-1]["lvl"] > ilvl:
            self.stack.pop()
        top = self.stack[-1] if self.stack else None
        if top and top["lvl"] == ilvl and (top["num"] != num_id or top["bullet"] != bullet):
            self.stack.pop()
        if not self.stack or self.stack[-1]["lvl"] < ilvl:
            if bullet:
                node = {"type": "bullet_list", "attrs": {"tight": True}, "content": []}
            else:
                order = start + self.counts.get((num_id, ilvl), 0)
                node = {"type": "ordered_list", "attrs": {"order": order, "tight": True}, "content": []}
            if self.stack:
                self.stack[-1]["node"]["content"][-1]["content"].append(node)
            else:
                self.blocks.append(node)
            self.stack.append({"lvl": ilvl, "num": num_id, "bullet": bullet, "node": node})
        self.stack[-1]["node"]["content"].append({"type": "list_item", "content": [para]})
        self.counts[(num_id, ilvl)] = self.counts.get((num_id, ilvl), 0) + 1
        for key in [k for k in self.counts if k[0] == num_id and k[1] > ilvl]:
            del self.counts[key]  # deeper levels restart under a new parent item

    def continuation(self, para):
        """A list paragraph without numbering: another paragraph of the last item."""
        para["attrs"]["align"] = None
        self.stack[-1]["node"]["content"][-1]["content"].append(para)


def _table_block(rows: list) -> dict:
    """Rows of cell records → a table node. The first row is the header, as in Markdown —
    bold by its role, so its text comes back without the bold."""
    def cell(c, header):
        node = {"type": "table_header" if header else "table_cell",
                "attrs": {"colspan": c["colspan"], "rowspan": c["rowspan"], "colwidth": None, "align": c["align"]}}
        if c["inl"]:
            node["content"] = _unbold(c["inl"]) if header else c["inl"]
        return node
    return {"type": "table", "content": [
        {"type": "table_row", "content": [cell(c, r == 0) for c in row]} for r, row in enumerate(rows)]}


def _iter_pruned(el, tag):
    """Descendants with `tag`, skipping text boxes and mc:Fallback copies."""
    for child in el:
        if child.tag in (W_TXBX, MC_FALLBACK):
            continue
        if child.tag == tag:
            yield child
        yield from _iter_pruned(child, tag)


def _sdt_content(sdt):
    """A content control's content — None for a table of contents or placeholder text."""
    props = sdt.find(_w("sdtPr"))
    if props is not None:
        gallery = props.find(f"{_w('docPartObj')}/{_w('docPartGallery')}")
        if gallery is not None and "table of contents" in (gallery.get(W_VAL) or "").lower():
            return None
        if _flag(props, "showingPlcHdr"):
            return None
    return sdt.find(W_SDTCONTENT)


def _symbol(sym) -> str:
    """A w:sym character, unless it comes from a pictographic font."""
    font = (sym.get(_w("font")) or "").lower()
    try:
        code = int(sym.get(_w("char")) or "", 16)
    except ValueError:
        return ""
    if font.startswith(PICTO_FONTS):
        return ""
    return chr(code - 0xF000 if code >= 0xF000 else code)


def _unbold(nodes: list) -> list:
    """A heading set entirely in bold, or entirely in one font (typical of headings made
    by hand), loses that mark."""
    texts = [n for n in nodes if n["type"] == "text"]
    drop = [m for m in (texts[0].get("marks") or []) if m["type"] in ("strong", "font")] if texts else []
    drop = [m for m in drop if all(m in (n.get("marks") or []) for n in texts)]
    if not drop:
        return nodes
    out = []
    for node in nodes:
        if node["type"] == "text":
            marks = [m for m in node["marks"] if m not in drop]
            node = _text_node(node["text"], marks)
        out.append(node)
    return _merge_text(out)


def _caption_of(block) -> str | None:
    """Alt text of an image-only paragraph (the caption write_docx puts under it)."""
    content = block.get("content") or []
    if block["type"] == "paragraph" and len(content) == 1 and content[0]["type"] == "image":
        return re.sub(r"\s+", " ", content[0]["attrs"].get("alt") or "").strip() or None
    return None


def _is_h1(it) -> bool:
    return it["t"] == "para" and it["level"] == 1 and not it["empty"] and it["cls"] not in ("toc", "label")


def _strip_title_block(items: list, core_author: str) -> tuple:
    """A lone Title paragraph before the first chapter is the book's title page, not a
    chapter: drop it with the subtitle/author lines under it. → (title, subtitle, author)."""
    titles = [i for i, it in enumerate(items) if it["t"] == "para" and it["cls"] == "title" and not it["empty"]]
    first_h1 = next((i for i, it in enumerate(items) if _is_h1(it) and it["cls"] != "title"), None)
    title = items[titles[0]]["text"] if titles else ""
    subtitle = author = ""
    if len(titles) != 1 or (first_h1 is not None and titles[0] > first_h1):
        return title, subtitle, author
    drop = {titles[0]}
    known_author = core_author.casefold()
    same_page = True
    for j in range(titles[0] + 1, len(items)):
        it = items[j]
        if it["t"] == "page":
            same_page = False
            continue
        if it["empty"]:
            continue
        text = it["text"].casefold()
        name = re.sub(r"^por\s+", "", it["text"], flags=re.I)
        if it["cls"] == "subtitle" and not subtitle:
            subtitle = it["text"]
        elif it["cls"] == "author" or (known_author and text in (known_author, "por " + known_author)):
            author = author or name
        elif (same_page and not author and not it["level"] and it["align"] == "center"
              and len(name) < 60 and not name.endswith((".", "!", "?", ":", ";"))):
            author = name  # the centered line under the title on the title page
        else:
            break
        drop.add(j)
    items[:] = [it for i, it in enumerate(items) if i not in drop]
    return title, subtitle, author


def _fallback_headings(items: list):
    """No level-1 headings: short bold/centered/large 'Capítulo …' lines become chapters;
    failing that, the shallowest heading level is promoted to 1."""
    found = False
    for it in items:
        if (it["t"] == "para" and not it["level"] and it["cls"] in (None, "subtitle") and not it["num"]
                and 0 < len(it["text"]) < 80 and (it["bold"] or it["align"] == "center" or it["large"])
                and FALLBACK_HEADING_RE.match(it["text"])):
            it["cls"], it["level"], found = "heading", 1, True
    if found:
        return
    levels = [it["level"] for it in items if it["t"] == "para" and it["level"] and not it["empty"]]
    if levels:
        shift = min(levels) - 1
        for it in items:
            if it["t"] == "para" and it["level"]:
                it["level"] = max(1, it["level"] - shift)


def _strip_labels(items: list) -> bool:
    """Drop 'Capítulo N' lines that only label the chapter heading after them (write_docx
    adds them back when numerar_capitulos). → whether any was found."""
    found = False
    keep = []
    for i, it in enumerate(items):
        if it["t"] != "para":
            keep.append(it)
            continue
        if it["cls"] == "label":
            found = True
            continue
        nxt = None
        if not it["empty"] and LABEL_RE.match(it["text"]):
            nxt = next((x for x in items[i + 1:] if x["t"] == "para" and not x["empty"]), None)
        if nxt is not None and nxt["level"]:
            if not it["level"] and nxt["level"] == 1:
                found = True
                continue  # plain "Capítulo 3" line above the heading
            if it["level"] == 1 and nxt["level"] in (1, 2) and not LABEL_RE.match(nxt["text"]):
                nxt["level"] = 1  # heading "Capítulo 3" + heading "O título"
                found = True
                continue
        keep.append(it)
    items[:] = keep
    return found


def _split_sections(blocks: list, fallback_title: str, titulo: str, autor: str) -> list:
    """One section per level-1 heading; text before the first one is the 'Abertura'."""
    sections, front = [], []
    for block in blocks:
        if block["type"] == "heading" and block["attrs"]["level"] == 1:
            hint = block.pop("_hint", None)
            sections.append({"title": _plain(block.get("content")), "hint": hint, "kind": None,
                             "blocks": [block]})
        elif sections:
            sections[-1]["blocks"].append(block)
        else:
            front.append(block)

    def heading(text):
        return {"type": "heading", "attrs": {"level": 1}, "content": [{"type": "text", "text": text}]}

    if not sections:
        return [{"title": fallback_title, "hint": None, "kind": "capitulo",
                 "blocks": [heading(fallback_title)] + _tidy_breaks(front)}]
    # A front page that only repeats the book's title/author is not front matter.
    repeats = {t.casefold() for t in (titulo, autor, "por " + autor if autor else "") if t}
    front = _tidy_breaks([b for b in front if not (
        b["type"] == "paragraph" and _plain(b.get("content")).casefold() in repeats)])
    for section in sections:
        section["blocks"] = _tidy_breaks(section["blocks"])
    if front:
        sections.insert(0, {"title": "Abertura", "hint": None, "kind": "abertura",
                            "blocks": [heading("Abertura")] + front})
    return sections


def _tidy_breaks(blocks: list) -> list:
    """Sections start on a new page already: no leading/trailing/doubled page breaks."""
    out = []
    for block in blocks:
        if block["type"] == "page_break" and (not out or out[-1]["type"] == "page_break"):
            continue
        out.append(block)
    while out and out[-1]["type"] == "page_break":
        out.pop()
    return out


def _assign_kinds(sections: list, own: bool):
    """abertura before the first regular chapter, final after the last one."""
    def keyword(title):
        if own:
            return None
        return "front" if FRONT_RE.match(title) else "back" if BACK_RE.match(title) else None

    regular = [i for i, s in enumerate(sections) if not s["kind"] and not s["hint"] and not keyword(s["title"])]
    first = regular[0] if regular else len(sections)
    last = regular[-1] if regular else -1
    for i, s in enumerate(sections):
        if s["kind"]:
            continue
        kw = keyword(s["title"])
        if s["hint"]:
            s["kind"] = s["hint"]
        elif kw and i < first:
            s["kind"] = "abertura"
        elif kw == "back" and i > last:
            s["kind"] = "final"
        else:
            s["kind"] = "capitulo"


def read_docx(data: bytes, filename: str = "") -> dict:
    """A .docx manuscript → {"titulo", "subtitulo", "autor", "numerar_capitulos",
    "sections": [{"kind", "title", "doc"}], "images": {name: bytes}}.

    Image nodes point at "../imagens/<name>" (the chapter's view of the book's
    imagens/ folder); the caller writes `images` there. Raises ValueError (message
    in Portuguese) when the file is not a readable .docx."""
    return _Reader(data, filename).read()


def read_document(data: bytes, filename: str = "") -> dict:
    """A .docx → {"title", "doc": ProseMirror JSON, "images": {name: bytes}}, the text
    whole. Image nodes point at "../imagens/<name>" as in read_docx."""
    return _Reader(data, filename).read_document()


# =========================================================================== writing

W_NS_DECL = (f'xmlns:w="{NS["w"]}" xmlns:r="{NS["r"]}" xmlns:wp="{NS["wp"]}" '
             f'xmlns:a="{NS["a"]}" xmlns:pic="{NS["pic"]}"')
XML_HEADER = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'

REL_BASE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
REL_IMAGE = REL_BASE + "/image"
REL_HYPERLINK = REL_BASE + "/hyperlink"
CT_BASE = "application/vnd.openxmlformats-officedocument.wordprocessingml"

PAGE_SIZES_MM = {"14x21": (140, 210), "16x23": (160, 230), "a5": (148, 210), "a4": (210, 297),
                 "6x9in": (152.4, 228.6)}
# Twips (1/1440 in). Mirrored margins: "left" is the inner (binding) side.
MARGIN_TOP, MARGIN_BOTTOM, MARGIN_INSIDE, MARGIN_OUTSIDE = 1134, 1134, 1304, 1077
LIST_INDENT, LIST_HANGING = 567, 283
EMU_PER_TWIP, EMU_PER_PX = 635, 9525  # px at 96 dpi
CODE_FONT = "Courier New"

_INVALID_XML = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def _esc(value) -> str:
    return escape(_INVALID_XML.sub("", str(value)), {'"': "&quot;"})


def _bool(value, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, str):
        return value.strip().lower() not in ("", "false", "0", "no", "nao", "não", "off")
    return bool(value)


def _page_twips(name) -> tuple:
    key = str(name or "").strip().lower().replace(" ", "").replace("×", "x")
    mm = PAGE_SIZES_MM.get(key)
    if mm is None:
        m = re.fullmatch(r"(\d+(?:[.,]\d+)?)x(\d+(?:[.,]\d+)?)(mm|cm|in)?", key)
        if m:
            factor = {"mm": 1, "cm": 10, "in": 25.4}.get(m.group(3), 10)
            mm = tuple(float(g.replace(",", ".")) * factor for g in m.groups()[:2])
            if not all(50 <= side <= 600 for side in mm):
                mm = None
    mm = mm or PAGE_SIZES_MM["14x21"]
    return round(mm[0] * 1440 / 25.4), round(mm[1] * 1440 / 25.4)


def _half_points(value, default: float = 11) -> int:
    m = re.match(r"\s*(\d+(?:[.,]\d+)?)", str(value or ""))
    pt = float(m.group(1).replace(",", ".")) if m else default
    return round((pt if 6 <= pt <= 30 else default) * 2)


def _image_info(data: bytes) -> tuple:
    """(extension, width px, height px) from the file header; (None, 0, 0) if unsupported."""
    try:
        if data[:8] == b"\x89PNG\r\n\x1a\n":
            w, h = struct.unpack(">II", data[16:24])
            return "png", w, h
        if data[:6] in (b"GIF87a", b"GIF89a"):
            w, h = struct.unpack("<HH", data[6:10])
            return "gif", w, h
        if data[:2] == b"\xff\xd8":
            i = 2
            while i + 9 < len(data):
                if data[i] != 0xFF:
                    i += 1
                    continue
                marker = data[i + 1]
                if marker == 0xFF:
                    i += 1
                    continue
                if marker in (0x01, *range(0xD0, 0xDA)):
                    i += 2
                    continue
                length = struct.unpack(">H", data[i + 2:i + 4])[0]
                if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
                    h, w = struct.unpack(">HH", data[i + 5:i + 9])
                    return "jpeg", w, h
                i += 2 + length
            return "jpeg", 0, 0
    except struct.error:
        pass
    return None, 0, 0


def _text_xml(text: str) -> str:
    parts = []
    for piece in re.split(r"(\t|\n)", text.replace("\r\n", "\n").replace("\r", "\n")):
        if piece == "\t":
            parts.append("<w:tab/>")
        elif piece == "\n":
            parts.append("<w:br/>")
        elif piece:
            parts.append(f'<w:t xml:space="preserve">{_esc(piece)}</w:t>')
    return "".join(parts)


def _run_xml(text: str, marks=(), link: bool = False, highlight: str | None = None,
             font: str | None = None) -> str:
    """highlight: a Word highlight color ("yellow"…); font: a passage's own font. Each
    goes where rPr's sequence wants it (rFonts right after the style, highlight late)."""
    if not text:
        return ""
    rpr = []
    if "code" in marks:
        rpr.append('<w:rStyle w:val="CodeChar"/>')
    elif link:
        rpr.append('<w:rStyle w:val="Hyperlink"/>')
    if font:
        name = _esc(font)
        rpr.append(f'<w:rFonts w:ascii="{name}" w:hAnsi="{name}" w:cs="{name}" w:eastAsia="{name}"/>')
    if "strong" in marks:
        rpr.append("<w:b/><w:bCs/>")
    if "em" in marks:
        rpr.append("<w:i/><w:iCs/>")
    if highlight:
        rpr.append(f'<w:highlight w:val="{highlight}"/>')
    props = f"<w:rPr>{''.join(rpr)}</w:rPr>" if rpr else ""
    return f"<w:r>{props}{_text_xml(text)}</w:r>"


def _span(cell: dict, key: str) -> int:
    return max(1, _int((cell.get("attrs") or {}).get(key), 1) or 1)


def _table_grid(rows: list) -> list:
    """Each row as the cells Word gets, left to right: (cell, colspan, vmerge) — vmerge is
    "restart" where a rowspan starts and "continue" on the placeholder under it (Markdown
    has no merging, but a table pasted from a page may)."""
    pending: dict[int, list] = {}  # column → [rows still covered, colspan]
    grid = []
    for row in rows:
        out, col, cells = [], 0, list(row)
        while cells or any(c >= col for c in pending):
            if col in pending:
                left, span = pending[col]
                out.append((None, span, "continue"))
                if left == 1:
                    del pending[col]
                else:
                    pending[col][0] = left - 1
            elif cells:
                cell = cells.pop(0)
                span, down = _span(cell, "colspan"), _span(cell, "rowspan")
                if down > 1:
                    pending[col] = [down - 1, span]
                out.append((cell, span, "restart" if down > 1 else None))
            else:
                out.append((None, 1, None))  # a gap before a column still covered
                span = 1
            col += span
        grid.append(out)
    return grid


def _with_strong(node: dict) -> dict:
    """A table header's text, bold."""
    if node.get("type") != "text" or any(m.get("type") == "strong" for m in node.get("marks") or []):
        return node
    return {**node, "marks": [*(node.get("marks") or []), {"type": "strong"}]}


def _link_of(node):
    for mark in node.get("marks") or []:
        if mark.get("type") == "link":
            return (mark.get("attrs") or {}).get("href") or None
    return None


def _style(kind, sid, name, *, based=None, nxt=None, default=False, custom=False, ppr="", rpr="",
           extra="") -> str:
    attrs = f' w:type="{kind}"' + (' w:default="1"' if default else "") + (' w:customStyle="1"' if custom else "")
    parts = [f'<w:name w:val="{name}"/>']
    if based:
        parts.append(f'<w:basedOn w:val="{based}"/>')
    if nxt:
        parts.append(f'<w:next w:val="{nxt}"/>')
    parts.append(extra or "<w:qFormat/>")
    if ppr:
        parts.append(f"<w:pPr>{ppr}</w:pPr>")
    if rpr:
        parts.append(f"<w:rPr>{rpr}</w:rPr>")
    return f'<w:style{attrs} w:styleId="{sid}">{"".join(parts)}</w:style>'


class _Writer:
    def __init__(self, manifest: dict, read_asset):
        m = manifest or {}
        self.read_asset = read_asset
        self.title = str(m.get("titulo") or "").strip()
        self.subtitle = str(m.get("subtitulo") or "").strip()
        self.author = str(m.get("autor") or "").strip()
        self.lang = str(m.get("idioma") or "pt-BR").strip() or "pt-BR"
        self.font = str(m.get("fonte") or "Literata").strip() or "Literata"
        self.size = _half_points(m.get("corpo"))
        self.with_toc = _bool(m.get("sumario"), True)
        self.document = _bool(m.get("documento"), False)  # a plain document, not a book
        self.numbered = _bool(m.get("numerar_capitulos"), True)
        self.page_w, self.page_h = _page_twips(m.get("pagina"))
        self.text_w = self.page_w - MARGIN_INSIDE - MARGIN_OUTSIDE
        self.text_h = self.page_h - MARGIN_TOP - MARGIN_BOTTOM

        self.body = []          # <w:p> strings
        self.doc_rels = [       # (id, type, target, external)
            ("rId1", REL_BASE + "/styles", "styles.xml", False),
            ("rId2", REL_BASE + "/settings", "settings.xml", False),
            ("rId3", REL_BASE + "/numbering", "numbering.xml", False),
            ("rId4", REL_BASE + "/footnotes", "footnotes.xml", False),
            ("rId5", REL_BASE + "/footer", "footer1.xml", False),
        ]
        self.note_rels = []
        self.links = {}         # (in_note, href) -> rId
        self.media = {}         # book path -> (rId, w px, h px) | None
        self.media_files = []   # (zip name, bytes)
        self.notes = []         # <w:footnote> strings
        self.list_nums = []     # (numId, ordered, ilvl, start)
        self.toc_entries = []
        self.shape_id = 0
        self.chapter_no = 0
        # per-section state
        self.kind = "capitulo"
        self.section_path = ""
        self.labelled = False
        self.toc_entries_for_section = False
        self.pending_break = False  # the next paragraph starts the section's new page
        self.no_indent = False      # the next body paragraph has no first-line indent

    # ---- paragraphs ----------------------------------------------------------

    def _emit(self, content: str, style=None, *, jc=None, num=None, ind=None, spacing=None,
              keep_next=False, page_break=None):
        if self.pending_break:
            page_break, self.pending_break = True, False
        elif not self.body and style in ("Heading1", "FrontMatterHeading", "BackMatterHeading", "ChapterLabel"):
            page_break = False  # never a blank first page
        ppr = []
        if style:
            ppr.append(f'<w:pStyle w:val="{style}"/>')
        if keep_next:
            ppr.append("<w:keepNext/>")
        if page_break is not None:
            ppr.append("<w:pageBreakBefore/>" if page_break else '<w:pageBreakBefore w:val="0"/>')
        if num:
            ppr.append(f'<w:numPr><w:ilvl w:val="{num[1]}"/><w:numId w:val="{num[0]}"/></w:numPr>')
        if spacing:
            ppr.append(spacing)
        if ind:
            ppr.append(ind)
        if jc:
            ppr.append(f'<w:jc w:val="{jc}"/>')
        props = f"<w:pPr>{''.join(ppr)}</w:pPr>" if ppr else ""
        self.body.append(f"<w:p>{props}{content}</w:p>")

    def _blocks(self, nodes, quote=False):
        for node in nodes or []:
            self._block(node, quote)

    def _block(self, node: dict, quote=False):
        kind = node.get("type")
        if kind == "paragraph":
            self._paragraph(node, "Quote" if quote else None)
        elif kind == "heading":
            self._heading(node)
        elif kind == "blockquote":
            self._blocks(node.get("content"), quote=True)
        elif kind in ("bullet_list", "ordered_list"):
            self._list(node, 0)
        elif kind == "code_block":
            text = "".join(c.get("text", "") for c in node.get("content") or [])
            for line in text.split("\n"):
                self._emit(_run_xml(line), "Code")
            self.no_indent = True
        elif kind in ("scene_break", "horizontal_rule"):
            self._emit(_run_xml("* * *"), "SceneBreak")
            self.no_indent = True
        elif kind == "page_break":
            if not self.pending_break:  # a section's first page is already a new page
                self._emit('<w:r><w:br w:type="page"/></w:r>')
        elif kind == "table":
            self._table(node)
        elif node.get("content"):
            self._blocks(node["content"], quote)

    def _paragraph(self, node: dict, style=None):
        content = node.get("content") or []
        align = (node.get("attrs") or {}).get("align")
        jc = align if align in ("center", "right") else None
        images = [c for c in content if c.get("type") == "image"]
        if images and len(images) == len(content) and style is None:
            caption = None
            if len(images) == 1 and self._resolved(images[0]):
                caption = ((images[0].get("attrs") or {}).get("alt") or "").strip() or None
            self._emit(self._inline_xml(content), "Figure", jc="right" if jc == "right" else None,
                       keep_next=bool(caption))
            if caption:
                self._emit(_run_xml(caption), "Caption")
            return
        ind = None
        if jc or (self.no_indent and style is None):
            ind = '<w:ind w:firstLine="0"/>'
        self._emit(self._inline_xml(content), style, jc=jc, ind=ind)
        if style is None:
            self.no_indent = False

    def _table(self, node: dict):
        """A Markdown table → a Word table across the text width: the first row is the
        header (bold, shaded, repeated on each page); rows don't split across pages."""
        grid = _table_grid([row.get("content") or [] for row in node.get("content") or []])
        cols = max((sum(span for _cell, span, _merge in row) for row in grid), default=0)
        if not cols:
            return
        if self.pending_break:  # the section's new page: an empty paragraph carries it
            self._emit("")
        line = '<w:{} w:val="single" w:sz="4" w:space="0" w:color="999999"/>'
        borders = "".join(line.format(side) for side in ("top", "left", "bottom", "right", "insideH", "insideV"))
        columns = f'<w:gridCol w:w="{self.text_w // cols}"/>' * cols
        out = ['<w:tbl><w:tblPr><w:tblW w:w="5000" w:type="pct"/>'
               f'<w:tblBorders>{borders}</w:tblBorders><w:tblLayout w:type="autofit"/>'
               '<w:tblCellMar><w:left w:w="85" w:type="dxa"/><w:right w:w="85" w:type="dxa"/></w:tblCellMar>'
               f'</w:tblPr><w:tblGrid>{columns}</w:tblGrid>']
        for r, row in enumerate(grid):
            header = r == 0
            cells = []
            for cell, span, merge in row:
                cell = cell or {}
                align = (cell.get("attrs") or {}).get("align")
                tcpr = f'<w:gridSpan w:val="{span}"/>' if span > 1 else ""
                if merge:
                    tcpr += '<w:vMerge w:val="restart"/>' if merge == "restart" else "<w:vMerge/>"
                if header:
                    tcpr += '<w:shd w:val="clear" w:color="auto" w:fill="F2F2F2"/>'
                jc = f'<w:jc w:val="{align}"/>' if align in ("center", "right") else ""
                content = cell.get("content") or []
                if header:
                    content = [_with_strong(n) for n in content]
                cells.append(f'<w:tc><w:tcPr>{tcpr}</w:tcPr><w:p><w:pPr><w:pStyle w:val="TableText"/>{jc}</w:pPr>'
                             f'{self._inline_xml(content)}</w:p></w:tc>')
            trpr = "<w:cantSplit/><w:tblHeader/>" if header else "<w:cantSplit/>"
            out.append(f"<w:tr><w:trPr>{trpr}</w:trPr>{''.join(cells)}</w:tr>")
        out.append("</w:tbl>")
        self.body.append("".join(out))
        # a little room below (and two tables in a row stay two); the reader skips it
        self.body.append('<w:p><w:pPr><w:pStyle w:val="TableText"/></w:pPr></w:p>')
        self.no_indent = True

    def _heading(self, node: dict):
        level = _int((node.get("attrs") or {}).get("level"), 1)
        content = self._inline_xml(node.get("content") or [])
        if level > 1:
            self._emit(content, "Heading2" if level == 2 else "Heading3")
        else:
            style = {"abertura": "FrontMatterHeading", "final": "BackMatterHeading"}.get(self.kind, "Heading1")
            if self._needs_label():
                self._label()
                # The label opened the page; the title follows it on the same page.
                self._emit(content, style, page_break=False, spacing='<w:spacing w:before="0"/>')
            else:
                self._emit(content, style)
            if self.kind != "abertura" and not self.toc_entries_for_section:
                self.toc_entries.append(_plain(node.get("content")))
                self.toc_entries_for_section = True
        self.no_indent = True

    def _needs_label(self) -> bool:
        return self.kind == "capitulo" and self.numbered and not self.labelled

    def _label(self):
        self.labelled = True
        self._emit(_run_xml(f"Capítulo {self.chapter_no}"), "ChapterLabel")

    def _list(self, node: dict, depth: int):
        # Every list gets its own w:num: numbering restarts per list, and two lists
        # that touch stay two lists when the file is read back.
        ilvl = min(depth, 8)
        ordered = node.get("type") == "ordered_list"
        num_id = 1 + len(self.list_nums)
        self.list_nums.append((num_id, ordered, ilvl, _int((node.get("attrs") or {}).get("order"), 1)))
        for item in node.get("content") or []:
            first = True
            for child in item.get("content") or []:
                kind = child.get("type")
                if kind in ("bullet_list", "ordered_list"):
                    self._list(child, depth + 1)
                elif kind == "paragraph":
                    content = self._inline_xml(child.get("content") or [])
                    if first:
                        self._emit(content, "ListParagraph", num=(num_id, ilvl))
                    else:  # a further paragraph of the same item
                        self._emit(content, "ListParagraph",
                                   ind=f'<w:ind w:left="{LIST_INDENT * (ilvl + 1)}" w:firstLine="0"/>')
                else:
                    self._block(child)
                first = False

    # ---- inline content ------------------------------------------------------

    def _inline_xml(self, nodes: list, in_note: bool = False) -> str:
        out, i = [], 0
        while i < len(nodes):
            href = _link_of(nodes[i])
            if not href:
                out.append(self._node_xml(nodes[i], in_note))
                i += 1
                continue
            group = []
            while i < len(nodes) and _link_of(nodes[i]) == href:
                group.append(nodes[i])
                i += 1
            title = next(((m.get("attrs") or {}).get("title") for m in group[0].get("marks") or []
                          if m.get("type") == "link"), None)
            tip = f' w:tooltip="{_esc(title)}"' if title else ""
            runs = "".join(self._node_xml(n, in_note, link=True) for n in group)
            out.append(f'<w:hyperlink r:id="{self._link_rid(href, in_note)}"{tip} w:history="1">{runs}</w:hyperlink>')
        return "".join(out)

    def _node_xml(self, node: dict, in_note: bool, link: bool = False) -> str:
        kind = node.get("type")
        if kind == "text":
            marks = {m.get("type"): m.get("attrs") or {} for m in node.get("marks") or []}  # type → attrs
            # a document keeps its highlighter marks as Word's; a book prints without them
            highlight = WORD_HIGHLIGHTS.get(marks.get("highlight", {}).get("color")) if self.document else None
            # a passage's own font prints in both; code keeps its monospace font (CodeChar)
            font = None if "code" in marks else str(marks.get("font", {}).get("name") or "").strip() or None
            return _run_xml(node.get("text") or "", marks, link, highlight, font)
        if kind == "hard_break":
            return "<w:r><w:br/></w:r>"
        if kind == "image":
            attrs = node.get("attrs") or {}
            if in_note:  # notes carry text only
                return _run_xml(str(attrs.get("alt") or ""))
            return self._image_xml(attrs)
        if kind == "footnote":
            return "" if in_note else self._footnote_xml(node)
        if node.get("content"):
            return self._inline_xml(node["content"], in_note)
        return _run_xml(str(node.get("text") or ""))

    def _link_rid(self, href: str, in_note: bool) -> str:
        key = (in_note, href)
        if key not in self.links:
            rels = self.note_rels if in_note else self.doc_rels
            rid = f"rId{len(rels) + 1}"
            # Relationship targets must be URIs (IRIs): escape spaces and the like.
            target = re.sub(r'[\x00-\x20"<>\\^`{|}\x7f]', lambda m: urllib.parse.quote(m.group()), href.strip())
            rels.append((rid, REL_HYPERLINK, target, True))
            self.links[key] = rid
        return self.links[key]

    def _footnote_xml(self, node: dict) -> str:
        nid = len(self.notes) + 1
        body = self._inline_xml(node.get("content") or [], in_note=True)
        self.notes.append(
            f'<w:footnote w:id="{nid}"><w:p><w:pPr><w:pStyle w:val="FootnoteText"/></w:pPr>'
            '<w:r><w:rPr><w:rStyle w:val="FootnoteReference"/></w:rPr><w:footnoteRef/></w:r>'
            f'<w:r><w:t xml:space="preserve"> </w:t></w:r>{body}</w:p></w:footnote>')
        return f'<w:r><w:rPr><w:rStyle w:val="FootnoteReference"/></w:rPr><w:footnoteReference w:id="{nid}"/></w:r>'

    # ---- images ----------------------------------------------------------------

    def _asset_path(self, src: str):
        """Book-root path of an image src (relative to the chapter); None for URLs."""
        src = (src or "").strip()
        if not src or src.startswith(("/", "//")) or re.match(r"^[a-z][a-z0-9+.-]*:", src, re.I):
            return None
        path = posixpath.normpath(posixpath.join(posixpath.dirname(self.section_path), src))
        return None if path.startswith("..") else path

    def _resolved(self, image: dict):
        return self._media((image.get("attrs") or {}).get("src"))

    def _media(self, src):
        path = self._asset_path(src)
        if path is None:
            return None
        if path not in self.media:
            info = None
            for candidate in dict.fromkeys((path, urllib.parse.unquote(path))):
                try:
                    data = self.read_asset(candidate)
                except Exception:
                    data = None
                if not data:
                    continue
                ext, w, h = _image_info(data)
                if ext:
                    name = f"image{len(self.media_files) + 1}.{ext}"
                    rid = f"rId{len(self.doc_rels) + 1}"
                    self.doc_rels.append((rid, REL_IMAGE, "media/" + name, False))
                    self.media_files.append(("word/media/" + name, data))
                    info = (rid, w, h)
                break
            self.media[path] = info
        return self.media[path]

    def _image_xml(self, attrs: dict) -> str:
        alt = str(attrs.get("alt") or "").strip()
        info = self._media(attrs.get("src"))
        if info is None:
            return _run_xml(alt)  # missing image: keep its description
        rid, w_px, h_px = info
        cx, cy = (w_px or 600) * EMU_PER_PX, (h_px or 400) * EMU_PER_PX
        scale = min(1.0, self.text_w * EMU_PER_TWIP / cx, self.text_h * EMU_PER_TWIP * 0.6 / cy)
        cx, cy = max(1, int(cx * scale)), max(1, int(cy * scale))
        self.shape_id += 1
        sid = self.shape_id
        title = attrs.get("title")
        names = f'id="{sid}" name="Imagem {sid}" descr="{_esc(alt)}"' + (f' title="{_esc(title)}"' if title else "")
        return (
            f'<w:r><w:drawing><wp:inline distT="0" distB="0" distL="0" distR="0">'
            f'<wp:extent cx="{cx}" cy="{cy}"/><wp:effectExtent l="0" t="0" r="0" b="0"/>'
            f'<wp:docPr {names}/>'
            '<wp:cNvGraphicFramePr><a:graphicFrameLocks noChangeAspect="1"/></wp:cNvGraphicFramePr>'
            '<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
            f'<pic:pic><pic:nvPicPr><pic:cNvPr id="{sid}" name="Imagem {sid}" descr="{_esc(alt)}"/>'
            '<pic:cNvPicPr/></pic:nvPicPr>'
            f'<pic:blipFill><a:blip r:embed="{rid}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>'
            f'<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
            '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic>'
            '</a:graphicData></a:graphic></wp:inline></w:drawing></w:r>')

    # ---- document --------------------------------------------------------------

    def build(self, sections: list) -> bytes:
        title_page = bool(self.title or self.subtitle or self.author)
        if self.title:
            self._emit(_run_xml(self.title), "Title")
        if self.subtitle:
            self._emit(_run_xml(self.subtitle), "Subtitle")
        if self.author:
            self._emit(_run_xml(self.author), "BookAuthor")
        toc_at = None
        if self.with_toc:
            self._emit(_run_xml("Sumário"), "TOCHeading", page_break=True if self.body else None)
            toc_at = len(self.body)

        for section in sections or []:
            self.kind = section.get("kind") if section.get("kind") in ("abertura", "final") else "capitulo"
            self.section_path = str(section.get("path") or "")
            self.labelled = False
            self.toc_entries_for_section = False
            self.pending_break = bool(self.body)
            self.no_indent = True
            if self.kind == "capitulo":
                self.chapter_no += 1
            blocks = (section.get("doc") or {}).get("content") or []
            has_h1 = any(b.get("type") == "heading" and _int((b.get("attrs") or {}).get("level"), 1) <= 1
                         for b in blocks)
            if self._needs_label() and not has_h1:
                self._label()
            self._blocks(blocks)
        self.pending_break = False

        if toc_at is not None:
            self.body[toc_at:toc_at] = self._toc_paragraphs()
        if not self.body:
            self.body.append("<w:p/>")
        return self._package(title_page)

    def _toc_paragraphs(self) -> list:
        """The TOC field (Word fills it on open: updateFields), pre-filled with the titles."""
        begin = ('<w:r><w:fldChar w:fldCharType="begin" w:dirty="true"/></w:r>'
                 '<w:r><w:instrText xml:space="preserve"> TOC \\o "1-1" \\h \\z \\u </w:instrText></w:r>'
                 '<w:r><w:fldChar w:fldCharType="separate"/></w:r>')
        end = '<w:r><w:fldChar w:fldCharType="end"/></w:r>'
        style = '<w:pPr><w:pStyle w:val="TOC1"/></w:pPr>'
        entries = self.toc_entries or [""]
        paragraphs = []
        for k, title in enumerate(entries):
            runs = (begin if k == 0 else "") + _run_xml(title) + (end if k == len(entries) - 1 else "")
            paragraphs.append(f"<w:p>{style}{runs}</w:p>")
        return paragraphs

    def _package(self, title_page: bool) -> bytes:
        sect = (
            '<w:sectPr><w:footerReference w:type="default" r:id="rId5"/>'
            f'<w:pgSz w:w="{self.page_w}" w:h="{self.page_h}"/>'
            f'<w:pgMar w:top="{MARGIN_TOP}" w:right="{MARGIN_OUTSIDE}" w:bottom="{MARGIN_BOTTOM}" '
            f'w:left="{MARGIN_INSIDE}" w:header="567" w:footer="567" w:gutter="0"/>'
            '<w:cols w:space="708"/>' + ("<w:titlePg/>" if title_page else "")
            + '<w:docGrid w:linePitch="360"/></w:sectPr>')
        document = (f"{XML_HEADER}<w:document {W_NS_DECL}><w:body>"
                    + "".join(self.body) + sect + "</w:body></w:document>")

        parts = [
            ("[Content_Types].xml", self._content_types()),
            ("_rels/.rels", _rels_xml([
                ("rId1", REL_BASE + "/officeDocument", "word/document.xml", False),
                ("rId2", "http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties",
                 "docProps/core.xml", False),
                ("rId3", REL_BASE + "/extended-properties", "docProps/app.xml", False),
            ])),
            ("docProps/core.xml", self._core_xml()),
            ("docProps/app.xml", f'{XML_HEADER}<Properties xmlns="http://schemas.openxmlformats.org/'
                                 'officeDocument/2006/extended-properties"><Application>Fluxa Code'
                                 '</Application></Properties>'),
            ("word/document.xml", document),
            ("word/styles.xml", self._styles_xml()),
            ("word/settings.xml", self._settings_xml()),
            ("word/numbering.xml", self._numbering_xml()),
            ("word/footnotes.xml", self._footnotes_xml()),
            ("word/footer1.xml", _footer_xml()),
            ("word/_rels/document.xml.rels", _rels_xml(self.doc_rels)),
        ]
        if self.note_rels:
            parts.append(("word/_rels/footnotes.xml.rels", _rels_xml(self.note_rels)))
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for name, xml in parts:
                z.writestr(name, xml.encode("utf-8", "replace"))
            for name, data in self.media_files:
                z.writestr(name, data)
        return buf.getvalue()

    def _content_types(self) -> str:
        overrides = {
            "/word/document.xml": CT_BASE + ".document.main+xml",
            "/word/styles.xml": CT_BASE + ".styles+xml",
            "/word/settings.xml": CT_BASE + ".settings+xml",
            "/word/numbering.xml": CT_BASE + ".numbering+xml",
            "/word/footnotes.xml": CT_BASE + ".footnotes+xml",
            "/word/footer1.xml": CT_BASE + ".footer+xml",
            "/docProps/core.xml": "application/vnd.openxmlformats-package.core-properties+xml",
            "/docProps/app.xml": "application/vnd.openxmlformats-officedocument.extended-properties+xml",
        }
        defaults = {"rels": "application/vnd.openxmlformats-package.relationships+xml",
                    "xml": "application/xml", "png": "image/png", "jpeg": "image/jpeg", "gif": "image/gif"}
        return (f'{XML_HEADER}<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                + "".join(f'<Default Extension="{e}" ContentType="{t}"/>' for e, t in defaults.items())
                + "".join(f'<Override PartName="{p}" ContentType="{t}"/>' for p, t in overrides.items())
                + "</Types>")

    def _core_xml(self) -> str:
        now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        subject = f"<dc:subject>{_esc(self.subtitle)}</dc:subject>" if self.subtitle else ""
        return (f'{XML_HEADER}<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/'
                'metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/" '
                'xmlns:dcterms="http://purl.org/dc/terms/" xmlns:dcmitype="http://purl.org/dc/dcmitype/" '
                'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
                f"<dc:title>{_esc(self.title)}</dc:title>{subject}<dc:creator>{_esc(self.author)}</dc:creator>"
                f"<dc:language>{_esc(self.lang)}</dc:language>"
                f'<dcterms:created xsi:type="dcterms:W3CDTF">{now}</dcterms:created>'
                f'<dcterms:modified xsi:type="dcterms:W3CDTF">{now}</dcterms:modified>'
                "</cp:coreProperties>")

    def _settings_xml(self) -> str:
        decimal, separator = (",", ";") if self.lang.lower().startswith(("pt", "es", "fr", "de", "it")) else (".", ",")
        return (f'{XML_HEADER}<w:settings xmlns:w="{NS["w"]}">'
                + ("" if self.document else "<w:mirrorMargins/>")
                + '<w:defaultTabStop w:val="708"/><w:autoHyphenation/>'
                '<w:characterSpacingControl w:val="doNotCompress"/>'
                + ("" if self.document else '<w:updateFields w:val="true"/>')
                + '<w:footnotePr><w:footnote w:id="-1"/><w:footnote w:id="0"/></w:footnotePr>'
                '<w:compat><w:compatSetting w:name="compatibilityMode" '
                'w:uri="http://schemas.microsoft.com/office/word" w:val="15"/></w:compat>'
                f'<w:themeFontLang w:val="{_esc(self.lang)}"/>'
                f'<w:decimalSymbol w:val="{decimal}"/><w:listSeparator w:val="{separator}"/>'
                "</w:settings>")

    def _numbering_xml(self) -> str:
        def levels(bullet: bool) -> str:
            out = []
            for i in range(9):
                fmt, text = ("bullet", "•◦▪"[i % 3]) if bullet else ("decimal", f"%{i + 1}.")
                out.append(f'<w:lvl w:ilvl="{i}"><w:start w:val="1"/><w:numFmt w:val="{fmt}"/>'
                           f'<w:lvlText w:val="{text}"/><w:lvlJc w:val="left"/>'
                           f'<w:pPr><w:ind w:left="{LIST_INDENT * (i + 1)}" w:hanging="{LIST_HANGING}"/></w:pPr>'
                           "</w:lvl>")
            return "".join(out)

        nums = []
        for num_id, ordered, ilvl, start in self.list_nums:
            override = (f'<w:lvlOverride w:ilvl="{ilvl}"><w:startOverride w:val="{start}"/></w:lvlOverride>'
                        if ordered else "")
            nums.append(f'<w:num w:numId="{num_id}"><w:abstractNumId w:val="{int(ordered)}"/>{override}</w:num>')
        return (f'{XML_HEADER}<w:numbering xmlns:w="{NS["w"]}">'
                + "".join(f'<w:abstractNum w:abstractNumId="{k}"><w:multiLevelType w:val="hybridMultilevel"/>'
                          f"{levels(bullet)}</w:abstractNum>" for k, bullet in ((0, True), (1, False)))
                + "".join(nums) + "</w:numbering>")

    def _footnotes_xml(self) -> str:
        sep = '<w:pPr><w:spacing w:after="0" w:line="240" w:lineRule="auto"/><w:ind w:firstLine="0"/></w:pPr>'
        return (f"{XML_HEADER}<w:footnotes {W_NS_DECL}>"
                f'<w:footnote w:type="separator" w:id="-1"><w:p>{sep}<w:r><w:separator/></w:r></w:p></w:footnote>'
                f'<w:footnote w:type="continuationSeparator" w:id="0"><w:p>{sep}'
                '<w:r><w:continuationSeparator/></w:r></w:p></w:footnote>'
                + "".join(self.notes) + "</w:footnotes>")

    def _styles_xml(self) -> str:
        sz = self.size

        def size(factor: float) -> str:
            half = max(8, round(sz * factor))
            return f'<w:sz w:val="{half}"/><w:szCs w:val="{half}"/>'

        font = _esc(self.font)
        code_font = f'<w:rFonts w:ascii="{CODE_FONT}" w:hAnsi="{CODE_FONT}" w:cs="{CODE_FONT}"/>'
        no_indent = '<w:ind w:firstLine="0"/>'
        hidden = "<w:uiPriority w:val=\"99\"/><w:semiHidden/><w:unhideWhenUsed/>"
        styles = [
            _style("paragraph", "Normal", "Normal", default=True,
                   ppr='<w:widowControl/><w:spacing w:after="0" w:line="312" w:lineRule="auto"/>'
                       '<w:ind w:firstLine="284"/><w:jc w:val="both"/>'),
            _style("character", "DefaultParagraphFont", "Default Paragraph Font", default=True,
                   extra='<w:uiPriority w:val="1"/><w:semiHidden/><w:unhideWhenUsed/>'),
            # a book's chapter title opens a page; a document's is just its biggest heading
            _style("paragraph", "Heading1", "heading 1", based="Normal", nxt="Normal",
                   ppr=('<w:keepNext/><w:keepLines/><w:spacing w:before="480" w:after="240"/>'
                        f'{no_indent}<w:jc w:val="left"/><w:outlineLvl w:val="0"/>') if self.document else
                       ('<w:keepNext/><w:keepLines/><w:pageBreakBefore/><w:spacing w:before="1440" w:after="480"/>'
                        f'{no_indent}<w:jc w:val="center"/><w:outlineLvl w:val="0"/>'),
                   rpr=size(1.6)),
            _style("paragraph", "Heading2", "heading 2", based="Normal", nxt="Normal",
                   ppr=f'<w:keepNext/><w:keepLines/><w:spacing w:before="360" w:after="120"/>{no_indent}'
                       '<w:jc w:val="left"/><w:outlineLvl w:val="1"/>',
                   rpr="<w:b/><w:bCs/>" + size(1.2)),
            _style("paragraph", "Heading3", "heading 3", based="Normal", nxt="Normal",
                   ppr=f'<w:keepNext/><w:keepLines/><w:spacing w:before="240" w:after="120"/>{no_indent}'
                       '<w:jc w:val="left"/><w:outlineLvl w:val="2"/>',
                   rpr="<w:b/><w:bCs/>" + size(1.05)),
            # Front matter titles: chapter-like look, but body-text outline level → not in the TOC.
            _style("paragraph", "FrontMatterHeading", "Front Matter Heading", based="Heading1", nxt="Normal",
                   custom=True, ppr='<w:outlineLvl w:val="9"/>'),
            _style("paragraph", "BackMatterHeading", "Back Matter Heading", based="Heading1", nxt="Normal",
                   custom=True, ppr='<w:outlineLvl w:val="0"/>'),
            _style("paragraph", "ChapterLabel", "Chapter Label", based="Normal", nxt="Heading1", custom=True,
                   ppr=f'<w:keepNext/><w:pageBreakBefore/><w:spacing w:before="1440" w:after="120"/>{no_indent}'
                       '<w:jc w:val="center"/>',
                   rpr='<w:smallCaps/><w:spacing w:val="20"/>' + size(1.0)),
            _style("paragraph", "Title", "Title", based="Normal", nxt="Normal",
                   ppr=f'<w:spacing w:before="2880" w:after="240"/>{no_indent}<w:jc w:val="center"/>',
                   rpr=size(2.4)),
            _style("paragraph", "Subtitle", "Subtitle", based="Normal", nxt="Normal",
                   ppr=f'<w:spacing w:after="240"/>{no_indent}<w:jc w:val="center"/>',
                   rpr="<w:i/><w:iCs/>" + size(1.4)),
            _style("paragraph", "BookAuthor", "Book Author", based="Normal", nxt="Normal", custom=True,
                   ppr=f'<w:spacing w:before="1440"/>{no_indent}<w:jc w:val="center"/>', rpr=size(1.3)),
            _style("paragraph", "SceneBreak", "Scene Break", based="Normal", nxt="Normal", custom=True,
                   ppr=f'<w:spacing w:before="240" w:after="240"/>{no_indent}<w:jc w:val="center"/>'),
            _style("paragraph", "Quote", "Quote", based="Normal", nxt="Normal",
                   ppr='<w:spacing w:before="120" w:after="120"/><w:ind w:left="567" w:right="567" w:firstLine="0"/>'),
            _style("paragraph", "Code", "Code", based="Normal", custom=True,
                   ppr='<w:shd w:val="clear" w:color="auto" w:fill="F2F2F2"/><w:suppressAutoHyphens/>'
                       f'<w:spacing w:after="0" w:line="240" w:lineRule="auto"/>{no_indent}<w:jc w:val="left"/>',
                   rpr=code_font + "<w:noProof/>" + size(0.85)),
            _style("paragraph", "TableText", "Table Text", based="Normal", custom=True,
                   ppr=f'<w:spacing w:before="20" w:after="20" w:line="240" w:lineRule="auto"/>{no_indent}'
                       '<w:jc w:val="left"/>',
                   rpr=size(0.85)),
            _style("character", "CodeChar", "Code Char", custom=True,
                   rpr=code_font + "<w:noProof/>" + size(0.9)),
            _style("paragraph", "Figure", "Figure", based="Normal", nxt="Normal", custom=True,
                   ppr=f'<w:spacing w:before="240" w:after="120"/>{no_indent}<w:jc w:val="center"/>'),
            _style("paragraph", "Caption", "caption", based="Normal", nxt="Normal",
                   ppr=f'<w:spacing w:before="60" w:after="240"/>{no_indent}<w:jc w:val="center"/>',
                   rpr="<w:i/><w:iCs/>" + size(0.9)),
            _style("paragraph", "ListParagraph", "List Paragraph", based="Normal",
                   ppr=f'<w:spacing w:after="60"/><w:ind w:left="{LIST_INDENT}" w:firstLine="0"/>'
                       '<w:contextualSpacing/>'),
            _style("paragraph", "FootnoteText", "footnote text", based="Normal", extra=hidden,
                   ppr=f'<w:spacing w:after="0" w:line="240" w:lineRule="auto"/>{no_indent}',
                   rpr=size(0.8)),
            _style("character", "FootnoteReference", "footnote reference", extra=hidden,
                   rpr='<w:vertAlign w:val="superscript"/>'),
            _style("character", "Hyperlink", "Hyperlink", extra=hidden,
                   rpr='<w:color w:val="1F4E79"/><w:u w:val="single"/>'),
            _style("paragraph", "TOCHeading", "TOC Heading", based="Normal", nxt="Normal",
                   ppr=f'<w:keepNext/><w:spacing w:before="1440" w:after="480"/>{no_indent}<w:jc w:val="center"/>',
                   rpr=size(1.6)),
            _style("paragraph", "TOC1", "toc 1", based="Normal", nxt="Normal", extra=hidden,
                   ppr=f'<w:tabs><w:tab w:val="right" w:leader="dot" w:pos="{self.text_w}"/></w:tabs>'
                       '<w:spacing w:before="60" w:after="60"/><w:ind w:left="0" w:firstLine="0"/>'
                       '<w:jc w:val="left"/>'),
            _style("paragraph", "Footer", "footer", based="Normal", extra=hidden,
                   ppr=f'{no_indent}<w:jc w:val="center"/>', rpr=size(0.85)),
        ]
        return (f'{XML_HEADER}<w:styles xmlns:w="{NS["w"]}">'
                '<w:docDefaults><w:rPrDefault><w:rPr>'
                f'<w:rFonts w:ascii="{font}" w:hAnsi="{font}" w:eastAsia="{font}" w:cs="{font}"/>'
                f'<w:sz w:val="{sz}"/><w:szCs w:val="{sz}"/><w:lang w:val="{_esc(self.lang)}"/>'
                '</w:rPr></w:rPrDefault><w:pPrDefault><w:pPr>'
                '<w:spacing w:after="0" w:line="312" w:lineRule="auto"/>'
                "</w:pPr></w:pPrDefault></w:docDefaults>"
                + "".join(styles) + "</w:styles>")


def _rels_xml(rels: list) -> str:
    items = []
    for rid, typ, target, external in rels:
        mode = ' TargetMode="External"' if external else ""
        items.append(f'<Relationship Id="{rid}" Type="{typ}" Target="{_esc(target)}"{mode}/>')
    return (f'{XML_HEADER}<Relationships xmlns="{NS["pr"]}">' + "".join(items) + "</Relationships>")


def _footer_xml() -> str:
    return (f'{XML_HEADER}<w:ftr {W_NS_DECL}><w:p><w:pPr><w:pStyle w:val="Footer"/></w:pPr>'
            '<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
            '<w:r><w:instrText xml:space="preserve"> PAGE </w:instrText></w:r>'
            '<w:r><w:fldChar w:fldCharType="separate"/></w:r><w:r><w:t>1</w:t></w:r>'
            '<w:r><w:fldChar w:fldCharType="end"/></w:r></w:p></w:ftr>')


def write_docx(book: dict, read_asset) -> bytes:
    """Render a book into .docx bytes.

    book = {"manifest": {...livro.yaml...}, "sections": [{"kind", "path", "doc"}]};
    read_asset(path relative to the book root) -> bytes | None loads images (a missing
    one keeps its alt text)."""
    return _Writer((book or {}).get("manifest") or {}, read_asset).build((book or {}).get("sections") or [])


def write_document(doc: dict, read_asset, *, path: str = "", font: str = "Literata",
                   lang: str = "pt-BR", page: str = "A4") -> bytes:
    """One document (ProseMirror JSON) → .docx bytes: no title page, no contents, no
    chapter labels. Its images are relative to `path` (the document's own, from the
    workspace root); read_asset(workspace path) loads them."""
    manifest = {"fonte": font, "idioma": lang, "pagina": page,
                "sumario": False, "numerar_capitulos": False, "documento": True}
    return _Writer(manifest, read_asset).build([{"kind": "capitulo", "path": path, "doc": doc}])
