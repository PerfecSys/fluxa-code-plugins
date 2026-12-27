"""Bíblia: the backend — the texts, the interlinear, the lexicon, the cross references and the
study notes from one SQLite database (scripts/build_bible_data.py), served to the panel and,
as tools, to Claude Code.

The database ships compressed (data/biblia.sqlite.xz) and is unpacked once into the user's
folder beside config.json; in development data/biblia.sqlite is used as it is.
"""

import lzma
import re
import shutil
import sqlite3
import threading
import unicodedata
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

import config_store
from routers.fs import _resolve_within_root, _workspace_root
from i18n import add_folder, http_error, language, t

from . import refs

add_folder(Path(__file__).resolve().parent / "locales")

router = APIRouter()

DATA_DIR = Path(__file__).resolve().parent / "data"
PACKED = DATA_DIR / "biblia.sqlite.xz"
DEV_DB = DATA_DIR / "biblia.sqlite"
SEARCH_LIMIT = 100
_state: dict[str, Any] = {"preparing": False, "error": None, "db": None}
_lock = threading.Lock()


def _user_db() -> Path:
    return Path(config_store.CONFIG_PATH).parent / "biblia" / "biblia.sqlite"


def database_path() -> Path | None:
    """The database to open, or None while it isn't there yet."""
    override = _state.get("db")
    if override:
        return override
    if DEV_DB.exists():
        return DEV_DB
    user = _user_db()
    if user.exists() and (not PACKED.exists() or user.stat().st_mtime >= PACKED.stat().st_mtime):
        return user
    return None


def _unpack() -> None:
    """data/biblia.sqlite.xz → the user's folder (once; again when the package is newer)."""
    target = _user_db()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    try:
        with lzma.open(PACKED, "rb") as src, tmp.open("wb") as dst:
            shutil.copyfileobj(src, dst, 1 << 20)
        tmp.replace(target)
        _state["error"] = None
    except Exception as err:  # noqa: BLE001 — reported to the panel
        _state["error"] = str(err)
        tmp.unlink(missing_ok=True)
    finally:
        _state["preparing"] = False


def ensure_database() -> dict[str, Any]:
    """{ready, preparing, error}: starts unpacking when needed."""
    if database_path():
        return {"ready": True, "preparing": False, "error": None}
    if not PACKED.exists():
        return {"ready": False, "preparing": False, "error": t("bib.noData")}
    with _lock:
        if not _state["preparing"]:
            _state["preparing"] = True
            threading.Thread(target=_unpack, daemon=True, name="biblia-unpack").start()
    return {"ready": False, "preparing": True, "error": _state["error"]}


_connections = threading.local()


def db() -> sqlite3.Connection:
    path = database_path()
    if not path:
        raise http_error(503, "bib.notReady")
    conn = getattr(_connections, "conn", None)
    if conn is None or getattr(_connections, "path", None) != path:
        conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        _connections.conn = conn
        _connections.path = path
    return conn


_books_cache: dict[str, Any] = {}


def books() -> refs.Books:
    path = database_path()
    cached = _books_cache.get("books")
    if cached and _books_cache.get("path") == path:
        return cached
    rows = db().execute("SELECT id, name_en, name_pt, chapters FROM books ORDER BY num").fetchall()
    found = refs.Books([tuple(r) for r in rows])
    _books_cache.update(books=found, path=path)
    return found


def versions() -> list[dict]:
    return [dict(r) for r in db().execute("SELECT id, lang, name, abbr, license, attribution, verses FROM versions ORDER BY lang, id")]


def default_version(lang: str) -> str:
    ids = [v["id"] for v in versions() if v["lang"].lower().startswith(lang[:2].lower())]
    for wanted in ("bsb", "ulb"):
        if wanted in ids:
            return wanted
    return ids[0] if ids else versions()[0]["id"]


def _version(version: str | None, lang: str) -> str:
    if version and db().execute("SELECT 1 FROM versions WHERE id = ?", (version,)).fetchone():
        return version
    return default_version(lang)


def _lang(lang: str | None) -> str:
    return lang or language() or "pt-BR"


# ---- the panel ---------------------------------------------------------------------------

@router.get("/status")
def status(lang: str | None = None):
    state = ensure_database()
    if not state["ready"]:
        return {**state, "versions": [], "books": []}
    lang = _lang(lang)
    bk = books()
    return {
        **state,
        "versions": versions(),
        "defaultVersion": default_version(lang),
        "books": [{**bk.info[b], "testament": "OT" if i < 39 else "NT"} for i, b in enumerate(bk.order)],
        "sources": [dict(r) for r in db().execute("SELECT id, kind, name, license, attribution, url FROM sources")],
        "built": (db().execute("SELECT value FROM meta WHERE key = 'built'").fetchone() or [""])[0],
    }


def _verses(version: str, book: str, chapter: int, verse: int | None = None, verse_to: int | None = None) -> list[dict]:
    sql = "SELECT verse, text FROM verses WHERE version = ? AND book = ? AND chapter = ?"
    args: list[Any] = [version, book, chapter]
    if verse is not None:
        sql += " AND verse >= ? AND verse <= ?"
        args += [verse, verse_to or verse]
    sql += " ORDER BY verse"
    return [{"verse": r["verse"], "text": r["text"]} for r in db().execute(sql, args)]


@router.get("/chapter")
def chapter(book: str, chapter: int, version: str | None = None, parallel: str | None = None, lang: str | None = None):
    lang = _lang(lang)
    bk = books()
    if book not in bk.info:
        raise http_error(400, "bib.badRef", ref=book)
    version = _version(version, lang)
    out = {
        "book": book, "chapter": chapter, "chapters": bk.info[book]["chapters"], "version": version,
        "name": bk.name(book, lang), "reference": f"{bk.name(book, lang)} {chapter}",
        "verses": _verses(version, book, chapter),
    }
    if parallel and parallel != version:
        parallel = _version(parallel, lang)
        out["parallel"] = parallel
        out["parallelVerses"] = _verses(parallel, book, chapter)
    return out


@router.get("/passage")
def passage(ref: str, version: str | None = None, lang: str | None = None):
    lang = _lang(lang)
    parsed = refs.parse(ref, books())
    if not parsed or parsed["chapter"] is None:
        raise http_error(400, "bib.badRef", ref=ref)
    missing = _missing(parsed, lang)
    if missing:  # a reference, but to nothing: said, instead of an empty page
        raise HTTPException(404, missing)
    version = _version(version, lang)
    verses = _verses(version, parsed["book"], parsed["chapter"], parsed["verse"], parsed["verse_to"])
    return {**parsed, "version": version, "reference": refs.format_ref(parsed, books(), lang), "verses": verses}


def _missing(parsed: dict, lang: str) -> str | None:
    """What a reference asks for that the Bible doesn't have — "João tem 21 capítulos", "Judas tem
    25 versículos" — or None."""
    bk = books()
    name = bk.name(parsed["book"], lang)
    chapters = refs.beyond(parsed, bk)
    if chapters:
        return t("bib.noChapter", book=name, count=chapters)
    if parsed["verse"] is not None:
        last = db().execute("SELECT max(verse) FROM verses WHERE book = ? AND chapter = ?",
                            (parsed["book"], parsed["chapter"])).fetchone()[0]
        if last and parsed["verse"] > last:
            where = name if bk.info[parsed["book"]]["chapters"] == 1 else f"{name} {parsed['chapter']}"
            return t("bib.noVerse", where=where, count=last)
    return None


@router.get("/search")
def search(q: str, version: str | None = None, lang: str | None = None, limit: int = Query(SEARCH_LIMIT, ge=1, le=500)):
    lang = _lang(lang)
    version = _version(version, lang)
    query = _fts_query(q)
    if not query:
        return {"version": version, "total": 0, "hits": []}
    rows = db().execute(
        "SELECT book, chapter, verse, snippet(verses_fts, 0, '[[', ']]', '…', 24) AS snippet "
        "FROM verses_fts WHERE verses_fts MATCH ? AND version = ? ORDER BY rank LIMIT ?",
        (query, version, limit + 1)).fetchall()
    bk = books()
    hits = [{"book": r["book"], "chapter": r["chapter"], "verse": r["verse"], "snippet": r["snippet"],
             "reference": f"{bk.name(r['book'], lang)} {r['chapter']}:{r['verse']}"} for r in rows[:limit]]
    return {"version": version, "total": len(rows), "more": len(rows) > limit, "hits": hits}


def _fts_query(q: str) -> str:
    """Words typed by a person → an FTS5 query: every word must occur; "quoted" phrases stay."""
    q = q.strip()
    if not q:
        return ""
    phrases = re.findall(r'"([^"]+)"', q)
    rest = re.sub(r'"[^"]*"', " ", q)
    words = [w for w in re.split(r"[^\w*]+", rest, flags=re.U) if w]
    parts = [f'"{p}"' for p in phrases] + [f'"{w}"' if not w.endswith("*") else f'"{w[:-1]}"*' for w in words]
    return " ".join(parts)


@router.get("/words")
def words(book: str, chapter: int, verse: int):
    rows = db().execute(
        "SELECT w.pos, w.bsbpos, w.lang, w.orig, w.translit, w.parsing, w.parsing_long, w.strong, w.gloss, "
        "s.lemma, s.definition FROM words w LEFT JOIN strongs s ON s.id = w.strong "
        "WHERE w.book = ? AND w.chapter = ? AND w.verse = ? ORDER BY w.pos", (book, chapter, verse)).fetchall()
    return {"book": book, "chapter": chapter, "verse": verse, "words": [dict(r) for r in rows]}


@router.get("/strongs")
def strongs(id: str, lang: str | None = None, limit: int = Query(30, ge=1, le=200)):
    lang = _lang(lang)
    key = id.strip().upper()
    if not re.fullmatch(r"[HG]\d{1,5}", key):
        raise http_error(400, "bib.badStrong", id=id)
    row = db().execute("SELECT * FROM strongs WHERE id = ?", (key,)).fetchone()
    if not row:
        raise http_error(404, "bib.badStrong", id=id)
    count = db().execute("SELECT count(*) FROM words WHERE strong = ?", (key,)).fetchone()[0]
    bk = books()
    occurrences = [{"book": r["book"], "chapter": r["chapter"], "verse": r["verse"], "orig": r["orig"], "gloss": r["gloss"],
                    "reference": f"{bk.name(r['book'], lang)} {r['chapter']}:{r['verse']}"}
                   for r in db().execute("SELECT book, chapter, verse, orig, gloss FROM words WHERE strong = ? "
                                         "ORDER BY pos LIMIT ?", (key, limit))]
    glosses = [r[0] for r in db().execute("SELECT gloss FROM words WHERE strong = ? AND gloss != '' GROUP BY gloss "
                                          "ORDER BY count(*) DESC LIMIT 12", (key,))]
    return {**dict(row), "count": count, "occurrences": occurrences, "glosses": glosses}


@router.get("/xrefs")
def xrefs(book: str, chapter: int, verse: int, version: str | None = None, lang: str | None = None, limit: int = Query(20, ge=1, le=100)):
    lang = _lang(lang)
    version = _version(version, lang)
    bk = books()
    out = []
    for r in db().execute("SELECT target, votes FROM xrefs WHERE book = ? AND chapter = ? AND verse = ? ORDER BY votes DESC LIMIT ?",
                          (book, chapter, verse, limit)):
        m = re.match(r"^([A-Z0-9]{3}) (\d+):(\d+)(?:-(\d+))?$", r["target"])
        if not m:
            continue
        tb, tc, tv, tv2 = m.group(1), int(m.group(2)), int(m.group(3)), int(m.group(4) or m.group(3))
        text = " ".join(v["text"] for v in _verses(version, tb, tc, tv, tv2))
        out.append({"book": tb, "chapter": tc, "verse": tv, "verse_to": tv2, "votes": r["votes"], "text": text,
                    "reference": refs.format_ref({"book": tb, "chapter": tc, "verse": tv, "verse_to": tv2}, bk, lang)})
    return {"version": version, "xrefs": out}


@router.get("/notes")
def notes(book: str, chapter: int, verse: int = 0, lang: str | None = None):
    """The study notes and questions of a verse (verse 0: the chapter's introduction; chapter 0:
    the book's). Falls back to English when the language has none for the verse."""
    lang = _lang(lang)
    key = "pt-BR" if lang.startswith("pt") else "en"

    def fetch(table, which):
        sql = f"SELECT * FROM {table} WHERE lang = ? AND book = ? AND chapter = ? AND verse <= ? AND verse_to >= ? ORDER BY verse, rowid"
        return [dict(r) for r in db().execute(sql, (which, book, chapter, verse, verse))]

    found = fetch("notes", key)
    fallback = False
    if not found and key != "en":
        found = fetch("notes", "en")
        fallback = bool(found)
    questions = fetch("questions", key) or (fetch("questions", "en") if key != "en" else [])
    return {"lang": key, "fallback": fallback, "notes": found, "questions": questions}


@router.get("/terms")
def terms(q: str = "", id: str | None = None, lang: str | None = None):
    lang = _lang(lang)
    key = "pt-BR" if lang.startswith("pt") else "en"
    if id:
        row = db().execute("SELECT * FROM terms WHERE id = ? AND lang = ?", (id, key)).fetchone() \
            or db().execute("SELECT * FROM terms WHERE id = ? AND lang = 'en'", (id,)).fetchone()
        if not row:
            raise http_error(404, "bib.noTerm", term=id)
        return dict(row)
    query = _fts_query(q)
    if not query:
        return {"terms": []}
    rows = db().execute("SELECT id, lang FROM terms_fts WHERE terms_fts MATCH ? AND lang = ? ORDER BY rank LIMIT 30", (query, key)).fetchall()
    if not rows and key != "en":
        rows = db().execute("SELECT id, lang FROM terms_fts WHERE terms_fts MATCH ? AND lang = 'en' ORDER BY rank LIMIT 30", (query,)).fetchall()
    out = []
    for r in rows:
        term = db().execute("SELECT id, kind, title, substr(body, 1, 200) AS excerpt FROM terms WHERE id = ? AND lang = ?", (r["id"], r["lang"])).fetchone()
        if term:
            out.append(dict(term))
    return {"terms": out}


class StudyBody(BaseModel):
    title: str
    ref: str = ""
    lang: str | None = None


def _slug(text: str) -> str:
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", ascii_text).strip("-")[:60] or "estudo"


@router.post("/study")
def new_study(body: StudyBody):
    """A study file from the template, in estudos/ (studies/ in English), opened by the panel."""
    lang = _lang(body.lang)
    pt = lang.startswith("pt")
    folder = "estudos" if pt else "studies"
    title = body.title.strip() or (body.ref.strip() or ("Estudo" if pt else "Study"))
    root = _workspace_root()
    path = f"{folder}/{_slug(title)}.md"
    target = _resolve_within_root(path)
    n = 2
    while target.exists():
        path = f"{folder}/{_slug(title)}-{n}.md"
        target = _resolve_within_root(path)
        n += 1
    passage_text = ""
    reference = body.ref.strip()
    parsed = refs.parse(reference, books()) if reference else None
    if parsed and parsed["chapter"] is not None:
        version = default_version(lang)
        verses = _verses(version, parsed["book"], parsed["chapter"], parsed["verse"], parsed["verse_to"])
        reference = refs.format_ref(parsed, books(), lang)
        abbr = next((v["abbr"] for v in versions() if v["id"] == version), version.upper())
        if verses:
            passage_text = "\n".join(f"> {v['verse']} {v['text']}" for v in verses) + f"\n>\n> — {reference} ({abbr})\n"
    template = (DATA_DIR.parent / "templates" / ("estudo.md" if pt else "study.md")).read_text(encoding="utf-8")
    content = template.replace("{{title}}", title).replace("{{ref}}", reference).replace("{{passage}}", passage_text)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    del root
    return {"path": path, "reference": reference}


# ---- Claude Code's tools ------------------------------------------------------------------

def _tool_lang(args: dict) -> str:
    lang = (args.get("idioma") or args.get("lang") or "").strip()
    return lang or _lang(None)


def _tool_passage(args: dict) -> str:
    lang = _tool_lang(args)
    parsed = refs.parse(args.get("referencia") or args.get("ref") or "", books())
    if not parsed or parsed["chapter"] is None:
        return t("bib.badRef", ref=args.get("referencia") or "")
    missing = _missing(parsed, lang)
    if missing:
        return missing
    wanted = (args.get("versao") or "").strip().lower() or None
    ids = {v["id"]: v for v in versions()}
    chosen = [wanted] if wanted in ids else [default_version(lang)]
    if args.get("todas"):
        chosen = [v for v in ids if ids[v]["lang"].lower().startswith(lang[:2].lower())] or chosen
    out = [refs.format_ref(parsed, books(), lang)]
    for vid in chosen:
        verses = _verses(vid, parsed["book"], parsed["chapter"], parsed["verse"], parsed["verse_to"])
        if not verses:
            continue
        out.append(f"\n[{ids[vid]['abbr']} — {ids[vid]['name']}]")
        out.extend(f"{v['verse']} {v['text']}" for v in verses)
    if len(out) == 1:
        out.append(t("bib.noText"))
    return "\n".join(out)


def _tool_search(args: dict) -> str:
    lang = _tool_lang(args)
    version = _version((args.get("versao") or "").lower() or None, lang)
    limit = max(1, min(int(args.get("limite") or 30), 200))
    found = search(args.get("texto") or "", version, lang, limit)
    if not found["hits"]:
        return t("bib.noHits")
    lines = [f"{h['reference']}: {h['snippet'].replace('[[', '**').replace(']]', '**')}" for h in found["hits"]]
    if found["more"]:
        lines.append("…")
    return f"[{version}] " + "\n".join(lines)


def _tool_original(args: dict) -> str:
    lang = _tool_lang(args)
    parsed = refs.parse(args.get("referencia") or "", books())
    if not parsed or parsed["chapter"] is None or parsed["verse"] is None:
        return t("bib.needVerse")
    out = []
    for verse in range(parsed["verse"], (parsed["verse_to"] or parsed["verse"]) + 1):
        data = words(parsed["book"], parsed["chapter"], verse)
        if not data["words"]:
            continue
        out.append(refs.format_ref({**parsed, "verse": verse, "verse_to": verse}, books(), lang))
        out.append("| # | original | transliteration | parsing | Strong | meaning (BSB) |")
        out.append("|---|---|---|---|---|---|")
        for i, w in enumerate(data["words"], 1):
            out.append(f"| {i} | {w['orig']} | {w['translit']} | {w['parsing']} | {w['strong']} | {w['gloss']} |")
        out.append("")
    return "\n".join(out) or t("bib.noText")


def _tool_lexicon(args: dict) -> str:
    key = (args.get("strong") or "").strip().upper()
    try:
        data = strongs(key, _tool_lang(args), 15)
    except Exception:  # noqa: BLE001
        return t("bib.badStrong", id=key)
    lines = [f"{data['id']} {data['lemma']} ({data['translit']}{', ' + data['pron'] if data['pron'] else ''})",
             f"{t('bib.derivation')}: {data['derivation']}" if data["derivation"] else "",
             f"{t('bib.definition')}: {data['definition']}",
             f"KJV: {data['kjv_def']}" if data["kjv_def"] else "",
             f"{t('bib.occurrences')}: {data['count']}; {t('bib.glosses')}: {', '.join(data['glosses'])}",
             *[f"- {o['reference']}: {o['orig']} — {o['gloss']}" for o in data["occurrences"]]]
    return "\n".join(line for line in lines if line)


def _tool_xrefs(args: dict) -> str:
    lang = _tool_lang(args)
    parsed = refs.parse(args.get("referencia") or "", books())
    if not parsed or parsed["chapter"] is None or parsed["verse"] is None:
        return t("bib.needVerse")
    data = xrefs(parsed["book"], parsed["chapter"], parsed["verse"], (args.get("versao") or "").lower() or None, lang, 20)
    if not data["xrefs"]:
        return t("bib.noHits")
    return "\n".join(f"- {x['reference']}: {x['text']}" for x in data["xrefs"])


def _tool_notes(args: dict) -> str:
    lang = _tool_lang(args)
    parsed = refs.parse(args.get("referencia") or "", books())
    if not parsed or parsed["chapter"] is None:
        return t("bib.badRef", ref=args.get("referencia") or "")
    out = []
    first, last = (parsed["verse"] or 0), (parsed["verse_to"] or parsed["verse"] or 0)
    for verse in range(first, last + 1):
        data = notes(parsed["book"], parsed["chapter"], verse, lang)
        for n in data["notes"]:
            if verse and n["verse"] == 0:
                continue
            out.append(f"[{refs.format_ref({**parsed, 'verse': n['verse'] or None, 'verse_to': n['verse_to'] or None}, books(), lang)}] "
                       f"{('**' + n['quote'] + '** — ') if n['quote'] else ''}{n['note']}")
        for q in data["questions"]:
            out.append(f"? {q['question']} — {q['answer']}")
    seen, unique = set(), []
    for line in out:
        if line not in seen:
            seen.add(line)
            unique.append(line)
    return "\n\n".join(unique) or t("bib.noHits")


def _tool_term(args: dict) -> str:
    lang = _tool_lang(args)
    data = terms(args.get("termo") or "", None, lang)
    if not data["terms"]:
        return t("bib.noHits")
    out = []
    for item in data["terms"][:5]:
        full = terms("", item["id"], lang)
        out.append(f"## {full['title']} ({full['kind']})\n{full['body']}")
    return "\n\n".join(out)


REF_ARG = {"type": "string", "description": "The reference, in Portuguese or English: 'Jo 3:16', 'João 3.16-18', 'John 3:16', 'Sl 23', 'Rm 8'."}
LANG_ARG = {"type": "string", "description": "pt-BR or en (default: the interface's language)."}
VERSION_ARG = {"type": "string", "description": "The translation: bsb, web, kjv, ult, ust (English), ulb, blivre (Portuguese). Default: the language's main one."}


def agent_tools() -> list[dict[str, Any]]:
    return [
        {"name": "biblia_passagem", "read_only": True, "run": _tool_passage,
         "description": "The text of a Bible passage in an open translation (BSB, WEB, KJV, ULT, UST in English; "
                        "ULB and Bíblia Livre in Portuguese). ALWAYS quote through this tool, never from memory. "
                        "todas=true brings every translation of the language, side by side.",
         "input": {"type": "object", "required": ["referencia"], "properties": {
             "referencia": REF_ARG, "versao": VERSION_ARG, "idioma": LANG_ARG,
             "todas": {"type": "boolean", "description": "Every translation of the language."}}}},
        {"name": "biblia_buscar", "read_only": True, "run": _tool_search,
         "description": "Finds verses by words (accents don't matter; 'a phrase in quotes' finds the phrase; "
                        "word* its beginning) in one translation. Gives the reference and an excerpt.",
         "input": {"type": "object", "required": ["texto"], "properties": {
             "texto": {"type": "string"}, "versao": VERSION_ARG, "idioma": LANG_ARG,
             "limite": {"type": "integer", "description": "The most results (default 30, up to 200)."}}}},
        {"name": "biblia_original", "read_only": True, "run": _tool_original,
         "description": "The verse in the original (Hebrew/Aramaic or Greek), word by word: form, "
                        "transliteration, morphological parsing, Strong's number and the meaning in the BSB. Use it "
                        "for word studies and to check what the translation says.",
         "input": {"type": "object", "required": ["referencia"], "properties": {"referencia": REF_ARG, "idioma": LANG_ARG}}},
        {"name": "biblia_lexico", "read_only": True, "run": _tool_lexicon,
         "description": "A word's Strong's entry (H1234 Hebrew, G5678 Greek): lemma, pronunciation, "
                        "derivation, definition, how the KJV translates it, how many times it occurs, the most "
                        "common meanings and occurrences.",
         "input": {"type": "object", "required": ["strong"], "properties": {
             "strong": {"type": "string", "description": "H7225, G26…"}, "idioma": LANG_ARG}}},
        {"name": "biblia_referencias", "read_only": True, "run": _tool_xrefs,
         "description": "A verse's cross references (the most voted on OpenBible.info), with their text.",
         "input": {"type": "object", "required": ["referencia"], "properties": {"referencia": REF_ARG, "versao": VERSION_ARG, "idioma": LANG_ARG}}},
        {"name": "biblia_notas", "read_only": True, "run": _tool_notes,
         "description": "unfoldingWord's study notes for a passage (terms, figures of speech, context, "
                        "alternative translations) and the comprehension questions with their answers. In "
                        "Portuguese when there are any; else in English. Verse 0 (or the chapter alone) brings the introduction.",
         "input": {"type": "object", "required": ["referencia"], "properties": {"referencia": REF_ARG, "idioma": LANG_ARG}}},
        {"name": "biblia_termo", "read_only": True, "run": _tool_term,
         "description": "The entry of a biblical key term, name or concept (unfoldingWord's translationWords): "
                        "definition, uses and translation suggestions.",
         "input": {"type": "object", "required": ["termo"], "properties": {
             "termo": {"type": "string", "description": "grace, covenant, Jerusalem… (in Portuguese: graça, aliança, Jerusalém…)"}, "idioma": LANG_ARG}}},
    ]
