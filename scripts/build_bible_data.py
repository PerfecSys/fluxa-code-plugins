#!/usr/bin/env python3
"""Builds the Bíblia plugin's database (plugins/biblia/data/biblia.sqlite) from open sources.

What goes in, and where it comes from (every one free to redistribute — the licenses are
written into the `sources` table and shown by the plugin):

  translations   ebible.org USFX: Berean Standard Bible (public domain), World English Bible
                 (public domain), King James Version (public domain), Bíblia Livre (CC BY 4.0);
                 Door43 USFM: unfoldingWord Literal Text and Simplified Text (CC BY-SA 4.0),
                 Unlocked Literal Bible in Brazilian Portuguese (CC BY-SA 4.0)
  interlinear    the BSB translation tables (bsb_tables.xlsx, public domain): every Hebrew and
                 Greek word with transliteration, parsing, Strong's number and the BSB gloss
  lexicon        Strong's Hebrew and Greek dictionaries, Open Scriptures' JSON (CC BY-SA)
  cross refs     openbible.info cross references (CC BY)
  notes          unfoldingWord translationNotes, translationQuestions and translationWords in
                 English and Brazilian Portuguese (CC BY-SA 4.0)

    uv run python scripts/build_bible_data.py --src <folder with the downloads> [--out file]

The downloads (see SOURCES below for the URLs; --download fetches the ones the folder lacks)
are read as data only — the script never runs anything from them. It takes a few minutes; the result is a single SQLite file with FTS5 for
search. `--small BOOKS` (e.g. JHN,PSA) builds a cut-down database for tests.
"""

import argparse
import csv
import io
import json
import re
import sqlite3
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "plugins" / "biblia" / "data" / "biblia.sqlite"

SOURCES = {
    "engbsb_usfx.zip": "https://ebible.org/Scriptures/engbsb_usfx.zip",
    "engwebp_usfx.zip": "https://ebible.org/Scriptures/engwebp_usfx.zip",
    "engkjv_usfx.zip": "https://ebible.org/Scriptures/eng-kjv2006_usfx.zip",
    "porbr2018_usfx.zip": "https://ebible.org/Scriptures/porbr2018_usfx.zip",
    "bsb_tables.xlsx": "https://bereanbible.com/bsb_tables.xlsx",
    "pt-br_ulb.zip": "https://git.door43.org/Door43-Catalog/pt-br_ulb/archive/master.zip",
    "pt-br_tn.zip": "https://git.door43.org/Door43-Catalog/pt-br_tn/archive/master.zip",
    "pt-br_tw.zip": "https://git.door43.org/Door43-Catalog/pt-br_tw/archive/master.zip",
    "pt-br_tq.zip": "https://git.door43.org/Door43-Catalog/pt-br_tq/archive/master.zip",
    "en_ult.zip": "https://git.door43.org/unfoldingWord/en_ult/archive/master.zip",
    "en_ust.zip": "https://git.door43.org/unfoldingWord/en_ust/archive/master.zip",
    "en_tn.zip": "https://git.door43.org/unfoldingWord/en_tn/archive/master.zip",
    "en_tw.zip": "https://git.door43.org/unfoldingWord/en_tw/archive/master.zip",
    "en_tq.zip": "https://git.door43.org/unfoldingWord/en_tq/archive/master.zip",
    "strongs-hebrew.js": "https://raw.githubusercontent.com/openscriptures/strongs/master/hebrew/strongs-hebrew-dictionary.js",
    "strongs-greek.js": "https://raw.githubusercontent.com/openscriptures/strongs/master/greek/strongs-greek-dictionary.js",
    "cross-references.zip": "https://a.openbible.info/data/cross-references.zip",
}

# The 66 books: USFM id, English name, Portuguese name, OSIS id (the cross references),
# the English name the BSB tables use.
BOOKS = [
    ("GEN", "Genesis", "Gênesis", "Gen"), ("EXO", "Exodus", "Êxodo", "Exod"), ("LEV", "Leviticus", "Levítico", "Lev"),
    ("NUM", "Numbers", "Números", "Num"), ("DEU", "Deuteronomy", "Deuteronômio", "Deut"), ("JOS", "Joshua", "Josué", "Josh"),
    ("JDG", "Judges", "Juízes", "Judg"), ("RUT", "Ruth", "Rute", "Ruth"), ("1SA", "1 Samuel", "1 Samuel", "1Sam"),
    ("2SA", "2 Samuel", "2 Samuel", "2Sam"), ("1KI", "1 Kings", "1 Reis", "1Kgs"), ("2KI", "2 Kings", "2 Reis", "2Kgs"),
    ("1CH", "1 Chronicles", "1 Crônicas", "1Chr"), ("2CH", "2 Chronicles", "2 Crônicas", "2Chr"), ("EZR", "Ezra", "Esdras", "Ezra"),
    ("NEH", "Nehemiah", "Neemias", "Neh"), ("EST", "Esther", "Ester", "Esth"), ("JOB", "Job", "Jó", "Job"),
    ("PSA", "Psalms", "Salmos", "Ps"), ("PRO", "Proverbs", "Provérbios", "Prov"), ("ECC", "Ecclesiastes", "Eclesiastes", "Eccl"),
    ("SNG", "Song of Solomon", "Cântico dos Cânticos", "Song"), ("ISA", "Isaiah", "Isaías", "Isa"), ("JER", "Jeremiah", "Jeremias", "Jer"),
    ("LAM", "Lamentations", "Lamentações", "Lam"), ("EZK", "Ezekiel", "Ezequiel", "Ezek"), ("DAN", "Daniel", "Daniel", "Dan"),
    ("HOS", "Hosea", "Oseias", "Hos"), ("JOL", "Joel", "Joel", "Joel"), ("AMO", "Amos", "Amós", "Amos"),
    ("OBA", "Obadiah", "Obadias", "Obad"), ("JON", "Jonah", "Jonas", "Jonah"), ("MIC", "Micah", "Miqueias", "Mic"),
    ("NAM", "Nahum", "Naum", "Nah"), ("HAB", "Habakkuk", "Habacuque", "Hab"), ("ZEP", "Zephaniah", "Sofonias", "Zeph"),
    ("HAG", "Haggai", "Ageu", "Hag"), ("ZEC", "Zechariah", "Zacarias", "Zech"), ("MAL", "Malachi", "Malaquias", "Mal"),
    ("MAT", "Matthew", "Mateus", "Matt"), ("MRK", "Mark", "Marcos", "Mark"), ("LUK", "Luke", "Lucas", "Luke"),
    ("JHN", "John", "João", "John"), ("ACT", "Acts", "Atos", "Acts"), ("ROM", "Romans", "Romanos", "Rom"),
    ("1CO", "1 Corinthians", "1 Coríntios", "1Cor"), ("2CO", "2 Corinthians", "2 Coríntios", "2Cor"), ("GAL", "Galatians", "Gálatas", "Gal"),
    ("EPH", "Ephesians", "Efésios", "Eph"), ("PHP", "Philippians", "Filipenses", "Phil"), ("COL", "Colossians", "Colossenses", "Col"),
    ("1TH", "1 Thessalonians", "1 Tessalonicenses", "1Thess"), ("2TH", "2 Thessalonians", "2 Tessalonicenses", "2Thess"),
    ("1TI", "1 Timothy", "1 Timóteo", "1Tim"), ("2TI", "2 Timothy", "2 Timóteo", "2Tim"), ("TIT", "Titus", "Tito", "Titus"),
    ("PHM", "Philemon", "Filemom", "Phlm"), ("HEB", "Hebrews", "Hebreus", "Heb"), ("JAS", "James", "Tiago", "Jas"),
    ("1PE", "1 Peter", "1 Pedro", "1Pet"), ("2PE", "2 Peter", "2 Pedro", "2Pet"), ("1JN", "1 John", "1 João", "1John"),
    ("2JN", "2 John", "2 João", "2John"), ("3JN", "3 John", "3 João", "3John"), ("JUD", "Jude", "Judas", "Jude"),
    ("REV", "Revelation", "Apocalipse", "Rev"),
]
BOOK_NUM = {b[0]: i + 1 for i, b in enumerate(BOOKS)}
OSIS_TO_ID = {b[3]: b[0] for b in BOOKS}
EN_NAME_TO_ID = {b[1]: b[0] for b in BOOKS}
EN_NAME_TO_ID.update({"Psalm": "PSA", "Song of Songs": "SNG", "Canticles": "SNG"})
# Door43's lower-case folder names (pt-br_tn/jhn/03/16.md) are the USFM ids
VERSIONS = {
    # id: (language, name, abbreviation, source file, format, license, attribution)
    "bsb": ("en", "Berean Standard Bible", "BSB", "engbsb_usfx.zip", "usfx", "Public domain",
            "The Holy Bible, Berean Standard Bible, BSB — berean.bible. Dedicated to the public domain."),
    "web": ("en", "World English Bible", "WEB", "engwebp_usfx.zip", "usfx", "Public domain",
            "World English Bible — worldenglish.bible. Public domain."),
    "kjv": ("en", "King James Version", "KJV", "engkjv_usfx.zip", "usfx", "Public domain", "King James Version (1769). Public domain."),
    "ult": ("en", "unfoldingWord Literal Text", "ULT", "en_ult.zip", "usfm", "CC BY-SA 4.0",
            "unfoldingWord® Literal Text — unfoldingword.org, CC BY-SA 4.0."),
    "ust": ("en", "unfoldingWord Simplified Text", "UST", "en_ust.zip", "usfm", "CC BY-SA 4.0",
            "unfoldingWord® Simplified Text — unfoldingword.org, CC BY-SA 4.0."),
    "blivre": ("pt-BR", "Bíblia Livre", "BLivre", "porbr2018_usfx.zip", "usfx", "CC BY 4.0",
               "Bíblia Livre (2018), Diego Santos, Mario Sérgio e Marco Teles — CC BY 4.0."),
    "ulb": ("pt-BR", "Bíblia Literal Aberta (ULB)", "ULB", "pt-br_ulb.zip", "usfm", "CC BY-SA 4.0",
            "Unlocked Literal Bible em português do Brasil — Door43, CC BY-SA 4.0."),
}

SCHEMA = """
CREATE TABLE sources (id TEXT PRIMARY KEY, kind TEXT, name TEXT, license TEXT, attribution TEXT, url TEXT);
CREATE TABLE books (num INTEGER PRIMARY KEY, id TEXT UNIQUE, name_en TEXT, name_pt TEXT, osis TEXT, chapters INTEGER, testament TEXT);
CREATE TABLE versions (id TEXT PRIMARY KEY, lang TEXT, name TEXT, abbr TEXT, license TEXT, attribution TEXT, verses INTEGER);
CREATE TABLE verses (version TEXT, book TEXT, chapter INTEGER, verse INTEGER, text TEXT, PRIMARY KEY (version, book, chapter, verse)) WITHOUT ROWID;
CREATE VIRTUAL TABLE verses_fts USING fts5 (text, version UNINDEXED, book UNINDEXED, chapter UNINDEXED, verse UNINDEXED, tokenize = 'unicode61 remove_diacritics 2');
CREATE TABLE words (book TEXT, chapter INTEGER, verse INTEGER, pos INTEGER, bsbpos INTEGER, lang TEXT, orig TEXT, translit TEXT, parsing TEXT, parsing_long TEXT, strong TEXT, gloss TEXT, PRIMARY KEY (book, chapter, verse, pos)) WITHOUT ROWID;
CREATE INDEX words_strong ON words (strong);
CREATE TABLE strongs (id TEXT PRIMARY KEY, lemma TEXT, translit TEXT, pron TEXT, derivation TEXT, definition TEXT, kjv_def TEXT);
CREATE TABLE xrefs (book TEXT, chapter INTEGER, verse INTEGER, target TEXT, votes INTEGER);
CREATE INDEX xrefs_from ON xrefs (book, chapter, verse);
CREATE TABLE notes (lang TEXT, book TEXT, chapter INTEGER, verse INTEGER, verse_to INTEGER, quote TEXT, note TEXT);
CREATE INDEX notes_ref ON notes (lang, book, chapter, verse);
CREATE TABLE questions (lang TEXT, book TEXT, chapter INTEGER, verse INTEGER, verse_to INTEGER, question TEXT, answer TEXT);
CREATE INDEX questions_ref ON questions (lang, book, chapter, verse);
CREATE TABLE terms (lang TEXT, id TEXT, kind TEXT, title TEXT, body TEXT, PRIMARY KEY (lang, id)) WITHOUT ROWID;
CREATE VIRTUAL TABLE terms_fts USING fts5 (title, body, lang UNINDEXED, id UNINDEXED, tokenize = 'unicode61 remove_diacritics 2');
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
"""


def log(msg: str) -> None:
    print(msg, flush=True)


def download(src: Path) -> None:
    """The SOURCES src doesn't have yet, downloaded into it (as data: nothing in them runs)."""
    import urllib.request
    src.mkdir(parents=True, exist_ok=True)
    for name, url in SOURCES.items():
        target = src / name
        if target.is_file():
            continue
        log(f"↓ {url}")
        partial = target.with_name(target.name + ".part")  # an interrupted download never counts
        request = urllib.request.Request(url, headers={"User-Agent": "fluxa-code build_bible_data"})
        with urllib.request.urlopen(request, timeout=300) as res, partial.open("wb") as dst:  # the fixed SOURCES
            while chunk := res.read(1 << 20):
                dst.write(chunk)
        partial.replace(target)


# ---- USFX (ebible.org) ----------------------------------------------------------------

_USFX_BOOK = re.compile(r'<book id="([A-Z0-9]{3})">(.*?)</book>', re.S)
_USFX_CHAPTER = re.compile(r'<c id="(\d+)"')
_USFX_VERSE = re.compile(r'<v id="(\d+)[^"]*"[^>]*/>(.*?)(?=<ve ?/>|<v id=|<c id=|</book>)', re.S)
_DROP = re.compile(r"<(f|x|fe)\b[^>]*>.*?</\1>", re.S)  # footnotes, cross references
_HEADINGS = re.compile(r"<(s|r|d|ms|mr|sp|toc|h|id|rem)\b[^>]*>.*?</\1>", re.S)
_TAGS = re.compile(r"<[^>]+>")


def clean_text(text: str) -> str:
    text = _DROP.sub(" ", text)
    text = _HEADINGS.sub(" ", text)
    text = _TAGS.sub("", text)
    text = text.replace("\u00a0", " ").replace("¶", " ")  # the KJV's paragraph marks
    return re.sub(r"\s+", " ", text).strip()


def read_usfx(path: Path):
    """Yields (book, chapter, verse, text) from an ebible.org USFX zip."""
    with zipfile.ZipFile(path) as zf:
        name = next(n for n in zf.namelist() if n.endswith("_usfx.xml"))
        xml = zf.read(name).decode("utf-8", "replace")
    for book_id, body in _USFX_BOOK.findall(xml):
        if book_id not in BOOK_NUM:
            continue
        # chapters: split the body at <c id="n"/>
        parts = _USFX_CHAPTER.split(body)
        for i in range(1, len(parts), 2):
            chapter = int(parts[i])
            for verse, text in _USFX_VERSE.findall(parts[i + 1]):
                text = clean_text(text)
                if text:
                    yield book_id, chapter, int(verse), text


# ---- USFM (Door43) --------------------------------------------------------------------

_USFM_ALIGN = re.compile(r"\\zaln-s\s*\|[^\\]*\\\*|\\zaln-e\\\*")
_USFM_WORD = re.compile(r"\\w\s+([^|\\]*)(?:\|[^\\]*)?\\w\*")
_USFM_NOTE = re.compile(r"\\(f|x|fe)\s.*?\\\1\*", re.S)
_USFM_CHAR_CLOSE = re.compile(r"\\\+?[a-z]+\d?\*")  # \wj* \add* \qs*
_USFM_MARKER = re.compile(r"\\\+?[a-z]+\d?\s?")


_USFM_HEADING_LINE = re.compile(r"^\\(d|s\d?|sp|r|ms\d?|mr|mt\d?|sr|qa)\b.*$", re.M)


def usfm_text(raw: str) -> str:
    raw = _USFM_HEADING_LINE.sub(" ", raw)  # a psalm's title, section heads: not the verse
    raw = _USFM_NOTE.sub(" ", raw)
    raw = _USFM_ALIGN.sub("", raw)
    raw = _USFM_WORD.sub(r"\1", raw)
    raw = _USFM_CHAR_CLOSE.sub("", raw)
    raw = _USFM_MARKER.sub(" ", raw)
    return re.sub(r"\s+", " ", raw).strip()


def read_usfm_zip(path: Path):
    """Yields (book, chapter, verse, text) from a Door43 repository zip (one USFM per book)."""
    with zipfile.ZipFile(path) as zf:
        for name in sorted(zf.namelist()):
            if not name.endswith(".usfm"):
                continue
            book_id = name.split("/")[-1].split(".")[0].split("-")[-1].upper()
            if book_id not in BOOK_NUM:
                continue
            text = zf.read(name).decode("utf-8", "replace")
            chapter = 0
            for chunk in re.split(r"(?=\\[cv]\s)", text):
                if chunk.startswith("\\c "):
                    m = re.match(r"\\c\s+(\d+)", chunk)
                    if m:
                        chapter = int(m.group(1))
                    continue
                m = re.match(r"\\v\s+(\d+)(?:-(\d+))?\s*(.*)", chunk, re.S)
                if not m or not chapter:
                    continue
                verse = int(m.group(1))
                body = usfm_text(m.group(3))
                # a paragraph marker's text after the verse belongs to it; the next \c or \s ends it
                body = re.split(r"\\s\d?\s", body)[0].strip() if "\\s" in body else body
                if body:
                    yield book_id, chapter, verse, body


# ---- Book names from the texts --------------------------------------------------------

def book_name_usfm(path: Path, book_id: str) -> str | None:
    with zipfile.ZipFile(path) as zf:
        for name in zf.namelist():
            if name.endswith(f"-{book_id}.usfm") or name.endswith(f"{book_id}.usfm"):
                m = re.search(r"\\h\s+(.+)", zf.read(name).decode("utf-8", "replace"))
                return m.group(1).strip() if m else None
    return None


# ---- The interlinear (BSB tables) ------------------------------------------------------

def read_bsb_tables(path: Path):
    """Yields words (book, chapter, verse, pos, bsbpos, lang, orig, translit, parsing,
    parsing_long, strong, gloss) from bsb_tables.xlsx (sheet biblosinterlinear96; the columns
    by position: 0 Heb Sort, 1 Greek Sort, 2 BSB Sort, 3 Verse, 4 Language, 5 original (TR),
    6 original, 7 Translit, 8 Parsing, 9 Parsing (long), 10 Str Heb, 11 Str Grk, 12 VerseId,
    18 BSB gloss)."""
    import openpyxl
    wb = openpyxl.load_workbook(path, read_only=True)
    ws = wb["biblosinterlinear96"]
    header = None
    current = None  # (book, chapter, verse)
    pos = 0
    ref_re = re.compile(r"^(.+?) (\d+):(\d+)$")
    for row in ws.iter_rows(values_only=True):
        if header is None:
            header = [str(c).strip() if c is not None else "" for c in row]
            if header[12] != "VerseId" or not header[18].strip().startswith("BSB"):
                raise SystemExit(f"bsb_tables.xlsx: unexpected columns {header[:20]}")
            continue
        if not row or len(row) < 19 or row[0] is None:
            continue
        verse_id = row[12]
        if verse_id:
            m = ref_re.match(str(verse_id).strip())
            if not m:
                continue
            book = EN_NAME_TO_ID.get(m.group(1))
            if not book:
                continue
            current = (book, int(m.group(2)), int(m.group(3)))
            pos = 0
        if not current:
            continue
        orig = str(row[6] or row[5] or "").strip()
        gloss = str(row[18] or "").strip()
        if gloss in ("vvv", "- -"):
            gloss = ""  # the tables' mark for a word rendered inside another's gloss
        lang = str(row[4] or "")
        if not orig and not gloss:
            continue
        heb, grk = row[10], row[11]
        strong = ""
        if heb not in (None, "", 0) and str(heb).strip().isdigit():
            strong = f"H{int(heb)}"
        elif grk not in (None, "", 0) and str(grk).strip().isdigit():
            strong = f"G{int(grk)}"
        sort_key = row[0] if lang.startswith(("Heb", "Ara")) else row[1]
        pos += 1
        try:
            sort_key = int(sort_key)
        except (TypeError, ValueError):
            sort_key = pos
        try:
            bsb_sort = int(row[2])
        except (TypeError, ValueError):
            bsb_sort = pos
        yield (*current, sort_key, bsb_sort, lang[:3], orig, str(row[7] or "").strip(), str(row[8] or "").strip(),
               str(row[9] or "").strip(), strong, gloss)


# ---- Strong's ---------------------------------------------------------------------------

def read_strongs(path: Path, prefix: str):
    text = path.read_text(encoding="utf-8")
    start = text.index("{")
    end = text.rindex("}")
    data = json.loads(text[start:end + 1])
    for key, entry in data.items():
        if not key.startswith(prefix):
            continue
        yield (key, entry.get("lemma", ""), entry.get("xlit", ""), entry.get("pron", ""), entry.get("derivation", ""),
               entry.get("strongs_def", ""), entry.get("kjv_def", ""))


# ---- Cross references ------------------------------------------------------------------

def osis_ref(ref: str) -> tuple[str, int, int] | None:
    m = re.match(r"^([1-3]?[A-Za-z]+)\.(\d+)\.(\d+)$", ref)
    if not m or m.group(1) not in OSIS_TO_ID:
        return None
    return OSIS_TO_ID[m.group(1)], int(m.group(2)), int(m.group(3))


def read_xrefs(path: Path):
    with zipfile.ZipFile(path) as zf:
        text = zf.read("cross_references.txt").decode("utf-8", "replace")
    for line in text.splitlines()[1:]:
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        src = osis_ref(parts[0])
        if not src:
            continue
        target = parts[1]
        ends = target.split("-")
        first = osis_ref(ends[0])
        if not first:
            continue
        last = osis_ref(ends[1]) if len(ends) > 1 else None
        to = f"{first[0]} {first[1]}:{first[2]}" + (f"-{last[2]}" if last and last[:2] == first[:2] else "")
        try:
            votes = int(parts[2])
        except ValueError:
            votes = 0
        yield (*src, to, votes)


# ---- unfoldingWord notes, questions, words ---------------------------------------------

def tsv_rows(zf: zipfile.ZipFile, name: str):
    text = zf.read(name).decode("utf-8", "replace")
    return csv.DictReader(io.StringIO(text), delimiter="\t", quoting=csv.QUOTE_NONE)


def parse_reference(ref: str) -> tuple[int, int, int] | None:
    """"3:16" → (3, 16, 16); "3:16-18" → (3, 16, 18); "front:intro" → (0, 0, 0); "3:intro" → (3, 0, 0)."""
    ref = ref.strip()
    if ref == "front:intro":
        return (0, 0, 0)
    m = re.match(r"^(\d+):intro$", ref)
    if m:
        return (int(m.group(1)), 0, 0)
    m = re.match(r"^(\d+):(\d+)(?:[-–](?:(\d+):)?(\d+))?$", ref)
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)), int(m.group(4) or m.group(2)))


def read_tn_en(path: Path):
    with zipfile.ZipFile(path) as zf:
        for name in sorted(zf.namelist()):
            m = re.search(r"tn_([A-Z0-9]{3})\.tsv$", name)
            if not m:
                continue
            book = m.group(1)
            for row in tsv_rows(zf, name):
                ref = parse_reference(row.get("Reference", ""))
                note = (row.get("Note") or "").replace("\\n", "\n").strip()
                if not ref or not note:
                    continue
                yield ("en", book, *ref, (row.get("Quote") or "").strip(), note)


def read_tq_en(path: Path):
    with zipfile.ZipFile(path) as zf:
        for name in sorted(zf.namelist()):
            m = re.search(r"tq_([A-Z0-9]{3})\.tsv$", name)
            if not m:
                continue
            book = m.group(1)
            for row in tsv_rows(zf, name):
                ref = parse_reference(row.get("Reference", ""))
                q = (row.get("Question") or "").strip()
                if not ref or not q:
                    continue
                yield ("en", book, *ref, q, (row.get("Response") or "").strip())


def md_sections(text: str):
    """The "# heading\\n\\nbody" pairs of a Door43 Markdown note file."""
    parts = re.split(r"^#\s+", text.strip(), flags=re.M)
    for part in parts:
        if not part.strip():
            continue
        head, _, body = part.partition("\n")
        yield head.strip(), body.strip()


def read_md_notes(path: Path, lang: str):
    """pt-br_tn / pt-br_tq: <book>/<chapter>/<verse>.md, the chapter's intro.md and front/intro.md.
    A file holds a chunk of verses (16.md: 16 up to the next file's verse), so its notes are
    stored for that whole span."""
    with zipfile.ZipFile(path) as zf:
        files = []
        for name in sorted(zf.namelist()):
            m = re.search(r"/([1-3a-z]{3})/(front|\d+)/(intro|\d+)\.md$", name)
            if not m or m.group(1).upper() not in BOOK_NUM:
                continue
            chapter = 0 if m.group(2) == "front" else int(m.group(2))
            verse = 0 if m.group(3) == "intro" else int(m.group(3))
            files.append((m.group(1).upper(), chapter, verse, name))
        files.sort()
        for i, (book, chapter, verse, name) in enumerate(files):
            verse_to = verse
            if verse:
                nxt = files[i + 1] if i + 1 < len(files) else None
                verse_to = nxt[2] - 1 if nxt and nxt[0] == book and nxt[1] == chapter and nxt[2] > verse else 999
            text = zf.read(name).decode("utf-8", "replace")
            for head, body in md_sections(text):
                if head or body:
                    yield (lang, book, chapter, verse, verse_to, head, body)


def read_tw(path: Path, lang: str):
    with zipfile.ZipFile(path) as zf:
        for name in sorted(zf.namelist()):
            m = re.search(r"/bible/(kt|names|other)/([\w-]+)\.md$", name)
            if not m:
                continue
            text = zf.read(name).decode("utf-8", "replace").strip()
            title, _, body = text.partition("\n")
            yield (lang, m.group(2), m.group(1), title.lstrip("# ").strip(), body.strip())


# ---- Build ----------------------------------------------------------------------------

def build(src: Path, out: Path, small: set[str] | None = None) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()
    db = sqlite3.connect(out)
    db.executescript("PRAGMA journal_mode = OFF; PRAGMA synchronous = OFF;")
    db.executescript(SCHEMA)
    keep = (lambda book: True) if not small else (lambda book: book in small)
    started = time.time()

    db.executemany("INSERT INTO sources VALUES (?, ?, ?, ?, ?, ?)", [
        ("bsb-tables", "interlinear", "Berean Standard Bible translation tables (Hebrew/Greek interlinear)", "Public domain",
         "Berean Standard Bible translation tables — bereanbible.com. Dedicated to the public domain.", "https://berean.bible/downloads.htm"),
        ("strongs", "lexicon", "Strong's Hebrew and Greek dictionaries (Open Scriptures JSON)", "CC BY-SA",
         "Strong's Exhaustive Concordance (1890/1894), JSON by Open Scriptures — CC BY-SA.", "https://github.com/openscriptures/strongs"),
        ("openbible-xrefs", "cross-references", "OpenBible.info cross references", "CC BY",
         "Cross references from openbible.info — CC BY.", "https://www.openbible.info/labs/cross-references/"),
        ("uw-notes-en", "notes", "unfoldingWord translationNotes, translationQuestions, translationWords (English)", "CC BY-SA 4.0",
         "unfoldingWord® translationNotes, translationQuestions and translationWords — unfoldingword.org, CC BY-SA 4.0.", "https://git.door43.org/unfoldingWord"),
        ("uw-notes-pt", "notes", "translationNotes, translationQuestions, translationWords em português (Door43)", "CC BY-SA 4.0",
         "translationNotes, translationQuestions e translationWords em português do Brasil — Door43, CC BY-SA 4.0.", "https://git.door43.org/Door43-Catalog"),
    ])

    # books: chapter counts come from the BSB
    chapters: dict[str, int] = {}
    for vid, (lang, name, abbr, file, fmt, license_, attribution) in VERSIONS.items():
        path = src / file
        if not path.exists():
            log(f"!! {file} missing — skipping {name} ({SOURCES.get(file, '')})")
            continue
        log(f"{name} ({file})…")
        reader = read_usfx if fmt == "usfx" else read_usfm_zip
        rows = []
        for book, chapter, verse, text in reader(path):
            if not keep(book):
                continue
            rows.append((vid, book, chapter, verse, text))
            if vid == "bsb":
                chapters[book] = max(chapters.get(book, 0), chapter)
        # a verse may come twice (a range, a repeated marker): the first one stays
        db.executemany("INSERT OR IGNORE INTO verses VALUES (?, ?, ?, ?, ?)", rows)
        db.executemany("INSERT INTO verses_fts (text, version, book, chapter, verse) VALUES (?, ?, ?, ?, ?)",
                       [(t, v, b, c, n) for v, b, c, n, t in rows])
        db.execute("INSERT INTO versions VALUES (?, ?, ?, ?, ?, ?, ?)", (vid, lang, name, abbr, license_, attribution, len(rows)))
        log(f"  {len(rows)} verses")

    pt_names = {}
    if (src / "pt-br_ulb.zip").exists():
        for book_id, *_ in BOOKS:
            pt_names[book_id] = book_name_usfm(src / "pt-br_ulb.zip", book_id)
    db.executemany("INSERT INTO books VALUES (?, ?, ?, ?, ?, ?, ?)", [
        (i + 1, b[0], b[1], pt_names.get(b[0]) or b[2], b[3], chapters.get(b[0], 0), "OT" if i < 39 else "NT")
        for i, b in enumerate(BOOKS)])

    if (src / "bsb_tables.xlsx").exists():
        log("Interlinear (bsb_tables.xlsx)… this one takes a while")
        batch, count = [], 0
        for row in read_bsb_tables(src / "bsb_tables.xlsx"):
            if not keep(row[0]):
                continue
            batch.append(row)
            if len(batch) >= 20000:
                db.executemany("INSERT OR IGNORE INTO words VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", batch)
                count += len(batch)
                batch = []
        db.executemany("INSERT OR IGNORE INTO words VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", batch)
        count += len(batch)
        log(f"  {count} words")

    for file, prefix in (("strongs-hebrew.js", "H"), ("strongs-greek.js", "G")):
        if (src / file).exists():
            rows = list(read_strongs(src / file, prefix))
            db.executemany("INSERT OR REPLACE INTO strongs VALUES (?, ?, ?, ?, ?, ?, ?)", rows)
            log(f"Strong's {prefix}: {len(rows)} entries")

    if (src / "cross-references.zip").exists():
        rows = [r for r in read_xrefs(src / "cross-references.zip") if keep(r[0])]
        db.executemany("INSERT INTO xrefs VALUES (?, ?, ?, ?, ?)", rows)
        log(f"Cross references: {len(rows)}")

    if (src / "en_tn.zip").exists():
        rows = [r for r in read_tn_en(src / "en_tn.zip") if keep(r[1])]
        db.executemany("INSERT INTO notes VALUES (?, ?, ?, ?, ?, ?, ?)", rows)
        log(f"Notes en: {len(rows)}")
    if (src / "pt-br_tn.zip").exists():
        rows = [r for r in read_md_notes(src / "pt-br_tn.zip", "pt-BR") if keep(r[1])]
        db.executemany("INSERT INTO notes VALUES (?, ?, ?, ?, ?, ?, ?)", rows)
        log(f"Notes pt-BR: {len(rows)}")
    if (src / "en_tq.zip").exists():
        rows = [r for r in read_tq_en(src / "en_tq.zip") if keep(r[1])]
        db.executemany("INSERT INTO questions VALUES (?, ?, ?, ?, ?, ?, ?)", rows)
        log(f"Questions en: {len(rows)}")
    if (src / "pt-br_tq.zip").exists():
        rows = [r for r in read_md_notes(src / "pt-br_tq.zip", "pt-BR") if keep(r[1])]
        db.executemany("INSERT INTO questions VALUES (?, ?, ?, ?, ?, ?, ?)", rows)
        log(f"Questions pt-BR: {len(rows)}")
    for file, lang in (("en_tw.zip", "en"), ("pt-br_tw.zip", "pt-BR")):
        if (src / file).exists():
            rows = list(read_tw(src / file, lang))
            db.executemany("INSERT OR REPLACE INTO terms VALUES (?, ?, ?, ?, ?)", rows)
            db.executemany("INSERT INTO terms_fts (title, body, lang, id) VALUES (?, ?, ?, ?)", [(t, b, l, i) for l, i, k, t, b in rows])
            log(f"Terms {lang}: {len(rows)}")

    db.execute("INSERT INTO meta VALUES ('built', ?)", (time.strftime("%Y-%m-%d"),))
    db.execute("INSERT INTO meta VALUES ('schema', '1')")
    db.commit()
    db.execute("VACUUM")
    db.close()
    log(f"✓ {out} ({out.stat().st_size / 1e6:.1f} MB) in {time.time() - started:.0f}s")


def pack(out: Path) -> None:
    """out → out.xz, the file the packages carry (the plugin unpacks it on first use)."""
    import lzma
    packed = out.with_suffix(out.suffix + ".xz")
    with out.open("rb") as src, lzma.open(packed, "wb", preset=6) as dst:
        while chunk := src.read(1 << 20):
            dst.write(chunk)
    log(f"✓ {packed} ({packed.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--src", required=True, help="folder with the downloaded sources")
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--small", help="only these books (USFM ids, comma-separated): a database for tests")
    ap.add_argument("--pack", action="store_true", help="also write the .xz the packages ship")
    ap.add_argument("--download", action="store_true", help="first download the sources --src lacks")
    args = ap.parse_args()
    if args.download:
        download(Path(args.src))
    build(Path(args.src), Path(args.out), set(args.small.upper().split(",")) if args.small else None)
    if args.pack:
        pack(Path(args.out))
    sys.exit(0)
