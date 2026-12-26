"""The Leitura plugin: the reading column of a .md, its words and syllables, the ruler and the
preferences that persist. Reading aloud needs the system's voices, so it is not driven here."""

from conftest import reload

TEXT = """# Dislexia e leitura

A **paralelepípedo** é uma palavra longa. O coelho saiu da rainha, *ainda* cedo.

- quando a água corre
- instrução e perspectiva
"""

CASES = {
    "paralelepípedo": "pa-ra-le-le-pí-pe-do",
    "casa": "ca-sa",
    "abraço": "a-bra-ço",
    "carro": "car-ro",
    "passa": "pas-sa",
    "nascer": "nas-cer",
    "porta": "por-ta",
    "coelho": "co-e-lho",
    "saída": "sa-í-da",
    "rainha": "ra-i-nha",
    "quando": "quan-do",
    "água": "á-gua",
    "queijo": "quei-jo",
    "guerra": "guer-ra",
    "instrução": "ins-tru-ção",
    "perspectiva": "pers-pec-ti-va",
    "exceção": "ex-ce-ção",
    "saudade": "sau-da-de",
    "cuidado": "cui-da-do",
    "história": "his-tó-ria",
    "ciência": "ci-ên-cia",
    "pneumático": "pneu-má-ti-co",
    "ideia": "i-dei-a",
    "atleta": "a-tle-ta",
    "ritmo": "rit-mo",
    "país": "pa-ís",
    "pão": "pão",
    "mãe": "mãe",
    "ainda": "ain-da",
    "filho": "fi-lho",
    "chave": "cha-ve",
}


def test_the_syllables_follow_the_grammar(page, server):
    result = page.evaluate("""async (words) => {
      const { syllables } = await import("/plugins/leitura/syllables.js");
      return Object.fromEntries(words.map((w) => [w, syllables(w).join("-")]));
    }""", list(CASES))
    wrong = {w: (got, CASES[w]) for w, got in result.items() if got != CASES[w]}
    assert wrong == {}, wrong


def test_the_reading_column_shows_the_document_with_its_options(page, server):
    (server.root / "texto.md").write_text(TEXT, encoding="utf-8")
    reload(page)
    page.click("text=texto.md")
    page.wait_for_selector(".ce-editor-header")
    page.click('.ce-editor-header button:has-text("Leitura")')
    page.wait_for_selector(".rd-page h1")
    assert page.inner_text(".rd-page h1") == "Dislexia e leitura"
    assert page.locator(".rd-page .rd-w").count() > 10
    assert page.locator(".rd-page strong").inner_text() == "paralelepípedo"
    # the ruler starts on the first line and walks by the keyboard; a click puts it on a line
    page.wait_for_selector(".rd-ruler")
    first = page.evaluate("parseFloat(document.querySelector('.rd-ruler').style.top)")
    page.focus(".rd-scroll")
    page.keyboard.press("ArrowDown")
    page.wait_for_function(f"parseFloat(document.querySelector('.rd-ruler').style.top) > {first}")
    second = page.evaluate("parseFloat(document.querySelector('.rd-ruler').style.top)")
    page.keyboard.press("Space")
    page.wait_for_function(f"parseFloat(document.querySelector('.rd-ruler').style.top) > {second}")
    page.keyboard.press("Home")
    page.wait_for_function(f"parseFloat(document.querySelector('.rd-ruler').style.top) === {first}")
    page.click(".rd-page li >> nth=1")
    page.wait_for_function(f"parseFloat(document.querySelector('.rd-ruler').style.top) > {second}")
    page.mouse.move(5, 5)
    page.wait_for_timeout(200)
    assert page.locator(".rd-ruler").count() == 1  # it stays where it was put
    # settings: syllables on, another font, a wider line — and they persist
    page.click('.rd-tool[title="Fonte, espaçamento, cores…"]')
    page.wait_for_selector(".rd-settings")
    page.locator(".rd-switches .m-switch", has_text="Sílabas").locator("input").check(force=True)
    page.wait_for_selector(".rd-page .rd-s2")
    assert page.locator(".rd-page strong .rd-s").count() == 7
    page.locator(".rd-settings select").first.select_option("OpenDyslexic")
    page.wait_for_function("getComputedStyle(document.querySelector('.rd-page')).fontFamily.includes('OpenDyslexic')")
    page.click('.rd-theme[title="Azul"]')
    page.wait_for_function("getComputedStyle(document.querySelector('.rd-scroll')).backgroundColor === 'rgb(228, 240, 251)'")
    prefs = page.evaluate("JSON.parse(localStorage.getItem('ce-leitura'))")
    assert prefs["syllables"] is True and prefs["font"] == "OpenDyslexic" and prefs["theme"] == "blue"
    # the column follows an edit of the document
    page.evaluate("document.querySelector('.CodeMirror')?.CodeMirror?.setValue('# Novo título\\n\\nOutro texto.\\n')")
    page.wait_for_function("document.querySelector('.rd-page h1')?.innerText === 'Novo título'", timeout=5000)
    # closing and reopening keeps it open per the stored flag
    page.click('.rd-tool[title="Fechar a leitura"]')
    page.wait_for_selector(".rd", state="detached")
    assert page.evaluate("localStorage.getItem('ce-leitura-open')") == "0"


LINKS = """# Links

[na web](https://example.com/a?b=1) e [no projeto](pagina.html), [no editor](/api/fs/raw?path=pagina.html),
[de outro jeito](//{host}/api/fs/raw?path=pagina.html) e uma nota[^1].

[^1]: O texto da nota.
"""


def test_a_link_never_takes_the_window_away_from_the_editor(page, server):
    (server.root / "pagina.html").write_text("<p>uma página do projeto</p>", encoding="utf-8")
    (server.root / "links.md").write_text(LINKS.format(host=server.url.removeprefix("http://")), encoding="utf-8")
    opened = []
    page.route("**/api/config/open-url", lambda r: (opened.append(r.request.post_data_json["url"]), r.fulfill(json={"opened": True})))
    reload(page)
    page.click("text=links.md")
    page.wait_for_selector(".ce-editor-header")
    page.wait_for_timeout(500)  # the column may come open from the test before
    if not page.locator(".rd").count():
        page.click('.ce-editor-header button:has-text("Leitura")')
    page.wait_for_selector(".rd-page h1")
    for text in ("no projeto", "no editor", "de outro jeito", "na web"):
        page.click(f".rd-page a:has-text('{text}')")
        page.wait_for_timeout(200)
        assert page.url == f"{server.url}/" and page.locator(".rd-page").count() == 1, text
    assert opened == ["https://example.com/a?b=1"]  # in the system's browser, and only that one
    page.click(".rd-page .footnote-ref a")  # a note is in the page itself
    assert page.locator(".rd-page").count() == 1 and page.url.startswith(f"{server.url}/#")


# The browser's voices, as Windows' with only its English ones: what each reading asked for is kept.
FAKE_SPEECH = """
window.__voices = [{ name: "Microsoft George", lang: "en-GB" }, { name: "Microsoft Hazel", lang: "en-GB" }];
window.__spoken = [];
const listeners = new Set();
Object.defineProperty(window, "SpeechSynthesisUtterance", { configurable: true, value: class {
  constructor(text) { this.text = text; }
} });
Object.defineProperty(window, "speechSynthesis", { configurable: true, value: {
  getVoices: () => window.__voices,
  speak(u) { window.__spoken.push({ lang: u.lang, voice: u.voice?.name ?? null }); setTimeout(() => u.onend?.(), 0); },
  cancel() {}, pause() {}, resume() {},
  addEventListener: (_, fn) => listeners.add(fn),
  removeEventListener: (_, fn) => listeners.delete(fn),
} });
window.__setVoices = (voices) => { window.__voices = voices; for (const fn of listeners) fn(); };
"""


def test_reading_aloud_speaks_the_chosen_language(page, server):
    page.add_init_script(FAKE_SPEECH)
    (server.root / "voz.md").write_text("# Voz\n\nUm parágrafo em português.\n", encoding="utf-8")
    reload(page)
    page.click("text=voz.md")
    page.wait_for_selector(".ce-editor-header")
    # the column may come open from the test before (the window's storage is the server's)
    page.wait_for_timeout(500)
    if not page.locator(".rd").count():
        page.click('.ce-editor-header button:has-text("Leitura")')
    page.wait_for_selector(".rd-page h1")
    page.click('.rd-tool[title="Fonte, espaçamento, cores…"]')
    # the editor's language by default (pt-BR here); Windows without a Portuguese voice says so
    language = page.get_by_label("Idioma da leitura")
    assert language.input_value() == ""
    page.wait_for_selector(".rd-warning")
    assert "português" in page.inner_text(".rd-warning")
    # with one, it is the voice that reads — not the browser's default, an English one
    page.evaluate('__setVoices([...__voices, { name: "Microsoft Maria", lang: "pt-BR" }])')
    page.wait_for_selector(".rd-warning", state="detached")
    page.click('.rd-tool[title="Ler em voz alta"]')
    page.wait_for_function("__spoken.length >= 2")
    assert page.evaluate("__spoken[0]") == {"lang": "pt-BR", "voice": "Microsoft Maria"}
    # another language: its voice, and the choice stays
    language.select_option("en-GB")
    page.evaluate("__spoken.length = 0")
    page.click('.rd-tool[title="Ler em voz alta"]')
    page.wait_for_function("__spoken.length >= 1")
    assert page.evaluate("__spoken[0]") == {"lang": "en-GB", "voice": "Microsoft George"}
    assert page.evaluate("JSON.parse(localStorage.getItem('ce-leitura')).speechLang") == "en-GB"
