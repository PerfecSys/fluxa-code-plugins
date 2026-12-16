"""The Bíblia plugin: references in both languages (refs.py) and the backend's endpoints and
Claude tools over a small database built with the real schema (scripts/build_bible_data.py)."""

import importlib.util
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import config_store
from main import app  # loads the plugins
import ce_plugins.biblia as backend  # noqa: E402 — the plugin's backend (its package), after main loaded it
from ce_plugins.biblia import refs  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
API = "/api/plugins/biblia"

BOOKS = [("GEN", "Genesis", "Gênesis", "Gen", 50), ("PSA", "Psalms", "Salmos", "Ps", 150), ("JHN", "John", "João", "John", 21),
         ("JOB", "Job", "Jó", "Job", 42), ("1CO", "1 Corinthians", "1 Coríntios", "1Cor", 16)]


def build_small_db(path: Path) -> None:
    spec = importlib.util.spec_from_file_location("build_bible_data", ROOT / "scripts" / "build_bible_data.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    db = sqlite3.connect(path)
    db.executescript(module.SCHEMA)
    db.executemany("INSERT INTO books VALUES (?, ?, ?, ?, ?, ?, ?)",
                   [(i + 1, b[0], b[1], b[2], b[3], b[4], "OT" if b[0] in ("GEN", "PSA", "JOB") else "NT") for i, b in enumerate(BOOKS)])
    db.executemany("INSERT INTO versions VALUES (?, ?, ?, ?, ?, ?, ?)", [
        ("bsb", "en", "Berean Standard Bible", "BSB", "Public domain", "BSB", 3),
        ("ulb", "pt-BR", "Bíblia Literal Aberta", "ULB", "CC BY-SA 4.0", "ULB", 3),
    ])
    verses = [
        ("bsb", "JHN", 3, 16, "For God so loved the world that He gave His one and only Son, that everyone who believes in Him shall not perish but have eternal life."),
        ("bsb", "JHN", 3, 17, "For God did not send His Son into the world to condemn the world, but to save the world through Him."),
        ("bsb", "GEN", 1, 1, "In the beginning God created the heavens and the earth."),
        ("ulb", "JHN", 3, 16, "Porque Deus amou o mundo de tal maneira que deu o Seu Filho Unigênito, para que todo aquele que Nele crê não pereça, mas tenha a vida eterna."),
        ("ulb", "JHN", 3, 17, "Pois Deus não enviou o Seu Filho ao mundo para condenar o mundo, mas para que o mundo fosse salvo por meio Dele."),
        ("ulb", "GEN", 1, 1, "No princípio, Deus criou os céus e a terra."),
    ]
    db.executemany("INSERT INTO verses VALUES (?, ?, ?, ?, ?)", verses)
    db.executemany("INSERT INTO verses_fts (text, version, book, chapter, verse) VALUES (?, ?, ?, ?, ?)", [(t, v, b, c, n) for v, b, c, n, t in verses])
    db.executemany("INSERT INTO words VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", [
        ("JHN", 3, 16, 1, 2, "Gre", "Οὕτως", "Houtōs", "Adv", "Adverb", "G3779", "so"),
        ("JHN", 3, 16, 2, 1, "Gre", "γὰρ", "gar", "Conj", "Conjunction", "G1063", "For"),
        ("JHN", 3, 16, 3, 3, "Gre", "ἠγάπησεν", "ēgapēsen", "V-AIA-3S", "Verb - Aorist Indicative Active - 3rd Person Singular", "G25", "loved"),
        ("GEN", 1, 1, 1, 1, "Heb", "בְּרֵאשִׁ֖ית", "bə·rê·šîṯ", "Prep-b | N-fs", "Preposition-b | Noun - feminine singular", "H7225", "In the beginning"),
    ])
    db.executemany("INSERT INTO strongs VALUES (?, ?, ?, ?, ?, ?, ?)", [
        ("G25", "ἀγαπάω", "agapáō", "ag-ap-ah'-o", "perhaps from ἄγαν (much)", "to love (in a social or moral sense)", "(be-)love(-ed)"),
        ("H7225", "רֵאשִׁית", "rêʼshîyth", "ray-sheeth'", "from the same as H7218", "the first, in place, time, order or rank", "beginning, chief(-est), first"),
    ])
    db.executemany("INSERT INTO xrefs VALUES (?, ?, ?, ?, ?)", [("JHN", 3, 16, "JHN 3:17", 50), ("JHN", 3, 16, "GEN 1:1", 10)])
    db.executemany("INSERT INTO notes VALUES (?, ?, ?, ?, ?, ?, ?)", [
        ("en", "JHN", 3, 16, 16, "τὸν κόσμον", "Here, **world** refers to the people who live in it."),
        ("pt-BR", "JHN", 3, 16, 16, "amou", "Esse é o tipo de amor que vem de Deus."),
        ("en", "JHN", 3, 0, 0, "", "# John 3 General Notes"),
        ("en", "GEN", 1, 1, 1, "In the beginning", "This refers to the start of the world."),
    ])
    db.executemany("INSERT INTO questions VALUES (?, ?, ?, ?, ?, ?, ?)", [
        ("pt-BR", "JHN", 3, 16, 16, "Como Deus mostrou que amou o mundo?", "Dando o Seu Filho."),
    ])
    db.executemany("INSERT INTO terms VALUES (?, ?, ?, ?, ?)", [("en", "grace", "kt", "grace, gracious", "Help given to someone who has not earned it."),
                                                               ("pt-BR", "grace", "kt", "Graça, gracioso", "Ajuda dada a quem não a merece.")])
    db.executemany("INSERT INTO terms_fts (title, body, lang, id) VALUES (?, ?, ?, ?)", [("grace, gracious", "Help given to someone who has not earned it.", "en", "grace"),
                                                                                         ("Graça, gracioso", "Ajuda dada a quem não a merece.", "pt-BR", "grace")])
    db.execute("INSERT INTO meta VALUES ('built', '2026-10-26')")
    db.commit()
    db.close()


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config_store, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(config_store, "_pinned_root", None)
    workspace = tmp_path / "ws"
    workspace.mkdir()
    config_store.save_config({"workspaceRoot": str(workspace), "language": "pt-BR"})
    small = tmp_path / "small.sqlite"
    build_small_db(small)
    monkeypatch.setitem(backend._state, "db", small)
    backend._books_cache.clear()
    with TestClient(app) as c:
        yield c, workspace


@pytest.fixture
def books():
    return refs.Books([(b[0], b[1], b[2], b[4]) for b in BOOKS])


def test_references_in_both_languages(books):
    assert refs.parse("Jo 3:16", books) == {"book": "JHN", "chapter": 3, "verse": 16, "verse_to": 16, "chapter_to": None}
    assert refs.parse("João 3.16-18", books)["verse_to"] == 18
    assert refs.parse("John 3:16–18", books)["verse_to"] == 18
    assert refs.parse("Jó 1:1", books)["book"] == "JOB"
    assert refs.parse("Salmo 23", books) == {"book": "PSA", "chapter": 23, "verse": None, "verse_to": None, "chapter_to": None}
    assert refs.parse("Sl 23:1", books)["book"] == "PSA" and refs.parse("Ps 23", books)["book"] == "PSA"
    assert refs.parse("1 Coríntios 13:4", books)["book"] == "1CO" and refs.parse("1Co 13", books)["book"] == "1CO"
    assert refs.parse("1 Cor 13:4-7", books)["verse_to"] == 7
    assert refs.parse("Gênesis", books)["chapter"] is None
    assert refs.parse("Gn 1:1-2:3", books)["verse_to"] is None  # a span across chapters: the chapter
    assert refs.parse("nada disso", books) is None and refs.parse("", books) is None
    assert refs.format_ref(refs.parse("jo 3:16-18", books), books, "pt-BR") == "João 3:16-18"
    assert refs.format_ref(refs.parse("jo 3:16", books), books, "en") == "John 3:16"


def test_a_book_of_one_chapter_is_cited_by_its_verses():
    books = refs.Books([("JHN", "John", "João", 21), ("JUD", "Jude", "Judas", 1), ("PHM", "Philemon", "Filemom", 1),
                        ("GEN", "Genesis", "Gênesis", 50)])
    one = lambda text: {k: v for k, v in refs.parse(text, books).items() if k != "chapter_to"}
    assert one("Judas 3") == {"book": "JUD", "chapter": 1, "verse": 3, "verse_to": 3}
    assert one("Filemom 10-12") == {"book": "PHM", "chapter": 1, "verse": 10, "verse_to": 12}
    assert one("Jude 1-4") == {"book": "JUD", "chapter": 1, "verse": 1, "verse_to": 4}
    assert one("Judas 1") == {"book": "JUD", "chapter": 1, "verse": None, "verse_to": None}  # the whole book
    assert one("Judas 1:3") == {"book": "JUD", "chapter": 1, "verse": 3, "verse_to": 3}
    assert one("Gn 1-3") == {"book": "GEN", "chapter": 1, "verse": None, "verse_to": None}  # whole chapters: the first
    assert refs.beyond(refs.parse("Jo 99:1", books), books) == 21
    assert refs.beyond(refs.parse("Jo 21", books), books) is None and refs.beyond(refs.parse("Jo 0", books), books) == 21


def test_a_chapter_or_verse_the_bible_doesnt_have_is_said(client):
    c, _ = client
    res = c.get(f"{API}/passage", params={"ref": "Jo 99:1"}, headers={"Accept-Language": "pt-BR"})
    assert res.status_code == 404 and res.json()["detail"] == "João tem 21 capítulos."
    res = c.get(f"{API}/passage", params={"ref": "Jo 3:99"}, headers={"Accept-Language": "pt-BR"})
    assert res.status_code == 404 and res.json()["detail"] == "João 3 vai até o versículo 17."
    assert c.get(f"{API}/passage", params={"ref": "Jo 3:16"}).status_code == 200


def test_status_chapter_and_passage(client):
    c, _ = client
    data = c.get(f"{API}/status").json()
    assert data["ready"] is True and data["defaultVersion"] == "ulb"
    assert [v["id"] for v in data["versions"]] == ["bsb", "ulb"] and len(data["books"]) == 5
    chapter = c.get(f"{API}/chapter", params={"book": "JHN", "chapter": 3, "parallel": "bsb"}).json()
    assert chapter["reference"] == "João 3" and [v["verse"] for v in chapter["verses"]] == [16, 17]
    assert chapter["parallel"] == "bsb" and chapter["parallelVerses"][0]["text"].startswith("For God so loved")
    passage = c.get(f"{API}/passage", params={"ref": "John 3:16", "version": "bsb", "lang": "en"}).json()
    assert passage["reference"] == "John 3:16" and len(passage["verses"]) == 1
    assert c.get(f"{API}/passage", params={"ref": "xyz 1:1"}).status_code == 400


def test_search_ignores_accents_and_finds_phrases(client):
    c, _ = client
    hits = c.get(f"{API}/search", params={"q": "principio"}).json()["hits"]
    assert [h["reference"] for h in hits] == ["Gênesis 1:1"] and "[[princípio]]" in hits[0]["snippet"]
    assert c.get(f"{API}/search", params={"q": '"vida eterna"'}).json()["total"] == 1
    assert c.get(f"{API}/search", params={"q": "loved world", "version": "bsb"}).json()["hits"][0]["book"] == "JHN"
    assert c.get(f"{API}/search", params={"q": "  "}).json()["hits"] == []


def test_words_strongs_xrefs_notes_and_terms(client):
    c, _ = client
    words = c.get(f"{API}/words", params={"book": "JHN", "chapter": 3, "verse": 16}).json()["words"]
    assert [w["gloss"] for w in words] == ["so", "For", "loved"] and words[2]["lemma"] == "ἀγαπάω"
    entry = c.get(f"{API}/strongs", params={"id": "g25"}).json()
    assert entry["lemma"] == "ἀγαπάω" and entry["count"] == 1 and entry["occurrences"][0]["reference"] == "João 3:16"
    assert c.get(f"{API}/strongs", params={"id": "X1"}).status_code == 400
    xrefs = c.get(f"{API}/xrefs", params={"book": "JHN", "chapter": 3, "verse": 16}).json()["xrefs"]
    assert [x["reference"] for x in xrefs] == ["João 3:17", "Gênesis 1:1"] and xrefs[1]["text"].startswith("No princípio")
    notes = c.get(f"{API}/notes", params={"book": "JHN", "chapter": 3, "verse": 16}).json()
    assert notes["lang"] == "pt-BR" and notes["notes"][0]["quote"] == "amou" and notes["questions"][0]["answer"] == "Dando o Seu Filho."
    fallback = c.get(f"{API}/notes", params={"book": "GEN", "chapter": 1, "verse": 1}).json()
    assert fallback["fallback"] is True and fallback["notes"][0]["quote"] == "In the beginning"
    assert c.get(f"{API}/terms", params={"q": "graca"}).json()["terms"][0]["title"] == "Graça, gracioso"
    assert c.get(f"{API}/terms", params={"id": "grace", "lang": "en"}).json()["body"].startswith("Help")


def test_a_new_study_comes_from_the_template_with_the_passage(client):
    c, workspace = client
    res = c.post(f"{API}/study", json={"title": "O amor de Deus", "ref": "Jo 3:16-17"})
    assert res.status_code == 200, res.text
    assert res.json()["path"] == "estudos/o-amor-de-deus.md" and res.json()["reference"] == "João 3:16-17"
    text = (workspace / "estudos" / "o-amor-de-deus.md").read_text(encoding="utf-8")
    assert text.startswith("# O amor de Deus") and "> 16 Porque Deus amou" in text and "— João 3:16-17 (ULB)" in text
    assert "## 6. Aplicação" in text
    assert c.post(f"{API}/study", json={"title": "O amor de Deus"}).json()["path"] == "estudos/o-amor-de-deus-2.md"
    en = c.post(f"{API}/study", json={"title": "God's love", "ref": "John 3:16", "lang": "en"}).json()
    assert en["path"] == "studies/god-s-love.md"


def test_the_tools_claude_gets_quote_the_text(client):
    c, _ = client
    tools = {tool["name"]: tool for tool in backend.agent_tools()}
    assert set(tools) == {"biblia_passagem", "biblia_buscar", "biblia_original", "biblia_lexico", "biblia_referencias", "biblia_notas", "biblia_termo"}
    assert all(tool["read_only"] for tool in tools.values())
    out = tools["biblia_passagem"]["run"]({"referencia": "Jo 3:16", "todas": True})
    assert "João 3:16" in out and "[BSB" not in out and "[ULB" in out and "Porque Deus amou" in out
    out = tools["biblia_passagem"]["run"]({"referencia": "John 3:16", "idioma": "en", "todas": True})
    assert "[BSB" in out and "For God so loved" in out
    assert "Gênesis 1:1" in tools["biblia_buscar"]["run"]({"texto": "principio"})
    original = tools["biblia_original"]["run"]({"referencia": "Jo 3:16"})
    assert "| ἠγάπησεν | ēgapēsen | V-AIA-3S | G25 | loved |" in original
    assert "ἀγαπάω" in tools["biblia_lexico"]["run"]({"strong": "G25"})
    assert "João 3:17" in tools["biblia_referencias"]["run"]({"referencia": "Jo 3:16"})
    notes = tools["biblia_notas"]["run"]({"referencia": "Jo 3:16"})
    assert "**amou**" in notes and "? Como Deus mostrou" in notes
    assert "Graça" in tools["biblia_termo"]["run"]({"termo": "graça"})
    assert tools["biblia_passagem"]["run"]({"referencia": "nada"}).startswith("Não entendi")


def test_the_packed_database_is_unpacked_once_into_the_users_folder(tmp_path, monkeypatch):
    import lzma, time
    small = tmp_path / "small.sqlite"
    build_small_db(small)
    packed = tmp_path / "biblia.sqlite.xz"
    with small.open("rb") as src, lzma.open(packed, "wb") as dst:
        dst.write(src.read())
    monkeypatch.setattr(config_store, "CONFIG_PATH", tmp_path / "config" / "config.json")
    monkeypatch.setattr(backend, "DEV_DB", tmp_path / "none.sqlite")
    monkeypatch.setattr(backend, "PACKED", packed)
    monkeypatch.setitem(backend._state, "db", None)
    backend._books_cache.clear()
    state = backend.ensure_database()
    assert state["ready"] is False and state["preparing"] is True
    for _ in range(100):
        if backend.database_path():
            break
        time.sleep(0.05)
    assert backend.database_path() == tmp_path / "config" / "biblia" / "biblia.sqlite"
    assert backend.ensure_database()["ready"] is True
    assert backend.books().find("Jo") == "JHN"


def test_the_plugins_commands_are_among_the_prompts_in_the_interfaces_language(client):
    c, _ = client
    prompts = {p["name"]: p for p in c.get("/api/plugins/claude-code/prompts").json()["prompts"]}
    estudo = prompts["biblia:estudo"]
    assert estudo["source"] == "plugin" and estudo["plugin"] == "biblia" and estudo["pluginName"]["en"] == "Bible"
    assert estudo["description"].startswith("Estudo completo")
    assert prompts["biblia:estudo-biblico"]["description"].startswith("Como fazer estudo")  # the skill
    assert "biblia:study" not in prompts  # written for English
    # the interface in English: the English commands, the skill described in English
    config_store.save_config({**config_store.load_config(), "language": "en"})
    prompts = {p["name"]: p for p in c.get("/api/plugins/claude-code/prompts").json()["prompts"]}
    assert "biblia:estudo" not in prompts and prompts["biblia:study"]["description"].startswith("Full study")
    assert prompts["biblia:estudo-biblico"]["description"].startswith("How to do Bible study")
