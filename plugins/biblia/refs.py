"""Bible references as people write them — "Jo 3:16", "João 3.16-18", "John 3:16", "1Co 13",
"Sl 23", "Gn 1:1-2:3", "Rev 21" — parsed into (book id, chapter, verse, verse_to) in either
language. Book names come from the database's `books` table; the abbreviations below are
the usual ones in Portuguese and English.
"""

import re
import unicodedata

# USFM id → the abbreviations people use (Portuguese first, then English)
ABBREVIATIONS = {
    "GEN": "gn gen ge", "EXO": "ex êx exo exod", "LEV": "lv lev le", "NUM": "nm num nu", "DEU": "dt deu deut de",
    "JOS": "js jos josh", "JDG": "jz jdg judg jud", "RUT": "rt rut ruth ru", "1SA": "1sm 1sa 1sam", "2SA": "2sm 2sa 2sam",
    "1KI": "1rs 1ki 1kgs 1kin", "2KI": "2rs 2ki 2kgs 2kin", "1CH": "1cr 1ch 1chr", "2CH": "2cr 2ch 2chr",
    "EZR": "ed ezr ezra", "NEH": "ne neh", "EST": "et est esth", "JOB": "job jb", "PSA": "sl sal psa ps psalm psalms pss",
    "PRO": "pv pro prov pr", "ECC": "ec ecl ecc eccl qoh", "SNG": "ct cnt sng song sos cant", "ISA": "is isa", "JER": "jr jer",
    "LAM": "lm lam", "EZK": "ez ezk ezek eze", "DAN": "dn dan da", "HOS": "os hos ho", "JOL": "jl jol joel",
    "AMO": "am amo amos", "OBA": "ob oba obad", "JON": "jn jon jonah", "MIC": "mq mic", "NAM": "na nam nah",
    "HAB": "hc hab", "ZEP": "sf zep zeph", "HAG": "ag hag hg", "ZEC": "zc zec zech", "MAL": "ml mal",
    "MAT": "mt mat matt", "MRK": "mc mr mrk mark mk", "LUK": "lc luk luke lk", "JHN": "jo jhn john jn joh",
    "ACT": "at atos act acts ac", "ROM": "rm rom ro", "1CO": "1co 1cor", "2CO": "2co 2cor", "GAL": "gl gal ga",
    "EPH": "ef eph", "PHP": "fp fl php phil", "COL": "cl col", "1TH": "1ts 1th 1thess 1thes", "2TH": "2ts 2th 2thess 2thes",
    "1TI": "1tm 1ti 1tim", "2TI": "2tm 2ti 2tim", "TIT": "tt tit titus", "PHM": "fm fmn phm phlm philem",
    "HEB": "hb heb", "JAS": "tg jas jam james", "1PE": "1pe 1pet", "2PE": "2pe 2pet", "1JN": "1jo 1jn 1john 1joh",
    "2JN": "2jo 2jn 2john 2joh", "3JN": "3jo 3jn 3john 3joh", "JUD": "jd jud jude", "REV": "ap apc rev re apoc",
}
# "Jo" is John in Portuguese and "Jó" is Job: the accent decides, so it survives normalisation
_KEEP_ACCENT = {"jó": "JOB"}


def normalize(name: str) -> str:
    """"1 Coríntios" → "1corintios": lower case, no accents, no spaces or dots."""
    text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[\s.\-_]+", "", text)


class Books:
    """The books by every name: the ids, the English and Portuguese names (from the
    database) and the abbreviations."""

    def __init__(self, rows):
        # rows: [(id, name_en, name_pt, chapters)]
        self.order = [r[0] for r in rows]
        self.info = {r[0]: {"id": r[0], "name_en": r[1], "name_pt": r[2], "chapters": r[3]} for r in rows}
        self.lookup: dict[str, str] = {}
        self.full: list[tuple[str, str]] = []  # (normalised full name, id) for prefix matches
        for book_id, name_en, name_pt, _ in rows:
            for name in (name_en, name_pt):
                key = normalize(name)
                self.lookup[key] = book_id
                self.full.append((key, book_id))
            self.lookup[book_id.lower()] = book_id
            for abbr in ABBREVIATIONS.get(book_id, "").split():
                self.lookup.setdefault(normalize(abbr), book_id)
        for key, book_id in _KEEP_ACCENT.items():
            self.lookup[key] = book_id  # checked before normalising
        self.lookup["jo"] = "JHN"  # "Jo" is João; Job is "Jó" (above) or "Job"

    def find(self, name: str) -> str | None:
        raw = name.strip().lower()
        if raw in _KEEP_ACCENT:
            return _KEEP_ACCENT[raw]
        key = normalize(name)
        if not key:
            return None
        if key in self.lookup:
            return self.lookup[key]
        # "Gênes", "Corinth" → the one full name that starts with it
        hits = {book_id for full, book_id in self.full if full.startswith(key)}
        return hits.pop() if len(hits) == 1 else None

    def name(self, book_id: str, lang: str) -> str:
        info = self.info.get(book_id)
        if not info:
            return book_id
        return info["name_pt"] if lang.startswith("pt") else info["name_en"]


_REF = re.compile(r"""^\s*
    (?P<book>[1-3]?\s*[A-Za-zÀ-ÿ]+(?:\s+(?:of|de|dos|das|do|the)?\s*[A-Za-zÀ-ÿ]+)*)\.?\s*
    (?:(?P<chapter>\d+)
       (?:\s*[:.,]\s*(?P<verse>\d+)
          (?:\s*[-–—]\s*(?:(?P<chapter_to>\d+)\s*[:.]\s*)?(?P<verse_to>\d+))?
        |\s*[-–—]\s*(?P<span_to>\d+)
       )?
    )?\s*$""", re.X)


def parse(text: str, books: Books) -> dict | None:
    """"Jo 3:16-18" → {book, chapter, verse, verse_to}; a chapter alone has verse None;
    a book alone has chapter None. None when it isn't a reference."""
    m = _REF.match(text or "")
    if not m:
        return None
    book = books.find(m.group("book"))
    if not book:
        return None
    chapter = int(m.group("chapter")) if m.group("chapter") else None
    verse = int(m.group("verse")) if m.group("verse") else None
    verse_to = int(m.group("verse_to")) if m.group("verse_to") else verse
    chapter_to = int(m.group("chapter_to")) if m.group("chapter_to") else None
    span_to = int(m.group("span_to")) if m.group("span_to") else None
    if books.info.get(book, {}).get("chapters") == 1 and chapter is not None and verse is None \
            and (chapter > 1 or span_to):
        # a book of one chapter is cited by its verses: "Judas 3", "Filemom 10-12", "Jude 1-4"
        chapter, verse, verse_to, span_to = 1, chapter, span_to or chapter, None
    if span_to and span_to != chapter:
        chapter_to = span_to  # "Gn 1-3": whole chapters; the plugin reads the first
    if chapter_to and chapter_to != chapter:
        # "Gn 1:1-2:3": the plugin reads whole chapters; keep the span's start chapter to its end
        verse_to = None
    if verse is not None and verse_to is not None and verse_to < verse:
        verse_to = verse
    return {"book": book, "chapter": chapter, "verse": verse, "verse_to": verse_to, "chapter_to": chapter_to}


def beyond(ref: dict, books: Books) -> int | None:
    """The book's number of chapters when `ref` asks for one it doesn't have ("Jo 99"); else
    None."""
    chapters = books.info.get(ref["book"], {}).get("chapters")
    chapter = ref.get("chapter")
    return chapters if chapters and chapter is not None and not 1 <= chapter <= chapters else None


def format_ref(ref: dict, books: Books, lang: str = "pt-BR") -> str:
    name = books.name(ref["book"], lang)
    if ref.get("chapter") is None:
        return name
    out = f"{name} {ref['chapter']}"
    if ref.get("verse") is not None:
        out += f":{ref['verse']}"
        if ref.get("verse_to") and ref["verse_to"] != ref["verse"]:
            out += f"-{ref['verse_to']}"
    return out


# What looks like a reference inside running text ("veja Jo 3:16 e Rm 8:28-30"): a book name
# or abbreviation followed by chapter:verse. Used by the editor to find references in a note.
IN_TEXT = re.compile(r"\b([1-3]?\s?[A-Za-zÀ-ÿ]{2,20}\.?)\s+(\d{1,3})\s*[:.]\s*(\d{1,3})(?:\s*[-–]\s*(\d{1,3}))?\b")
