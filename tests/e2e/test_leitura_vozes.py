"""The Leitura's neural voices: backend.py starts the voice program of the machine's environment
(FLUXA_VOZES) and the page reads with it, sentence by sentence, the word being said highlighted.
The program here is a stand-in for vozes/vozes.py — Kokoro and Piper are not installed for the
tests: it answers with silence and when each word begins, and writes down what it was asked."""

import atexit
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

from conftest import reload

VOZES = Path(tempfile.mkdtemp(prefix="fluxa-vozes-"))
atexit.register(shutil.rmtree, VOZES, True)
SERVER_ENV = {"FLUXA_VOZES": str(VOZES)}

FAKE = r'''
import base64, io, json, re, sys, wave
from pathlib import Path

pedidos = Path(__file__).with_name("pedidos.jsonl")
DURA = 0.45

def wav():
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(8000)
        w.writeframes(b"\0\0" * int(8000 * DURA))
    return base64.b64encode(out.getvalue()).decode()

for linha in sys.stdin:
    pedido = json.loads(linha)
    with pedidos.open("a", encoding="utf-8") as f:
        f.write(json.dumps(pedido, ensure_ascii=False) + "\n")
    tipo = pedido["pedido"]
    if tipo == "vozes":
        r = {"vozes": [{"id": "kokoro:pm_alex", "nome": "Kokoro · Alex", "lang": "pt-BR"},
                       {"id": "piper:faber", "nome": "Piper · Faber", "lang": "pt-BR"}]}
    elif tipo == "preparar":
        r = {"ok": True}
    elif "QUEBRA" in pedido["texto"]:
        r = {"erro": "RuntimeError: sem memória"}
    else:
        palavras = [m.start() for m in re.finditer(r"\w[\w'’-]*", pedido["texto"])]
        r = {"wav": wav(), "duracao": DURA,
             "palavras": [[p, round(DURA * i / len(palavras), 3)] for i, p in enumerate(palavras)]}
    sys.stdout.write(json.dumps(r, ensure_ascii=False) + "\n")
    sys.stdout.flush()
'''

(VOZES / "fake.py").write_text(FAKE, encoding="utf-8")
_bin = VOZES / ".venv" / ("Scripts" if os.name == "nt" else "bin")
_bin.mkdir(parents=True)
_python = _bin / "python"  # the environment's Python: here, the fake program whatever script it is given
_python.write_text(f"#!/bin/sh\nexec '{sys.executable}' -u '{VOZES / 'fake.py'}'\n")
_python.chmod(0o755)

# the system's voices: a Portuguese one, so the column would read without the neural ones too
FAKE_SPEECH = """
const voices = [{ name: "Microsoft Maria", lang: "pt-BR" }];
Object.defineProperty(window, "SpeechSynthesisUtterance", { configurable: true, value: class { constructor(text) { this.text = text; } } });
Object.defineProperty(window, "speechSynthesis", { configurable: true, value: {
  getVoices: () => voices, speak(u) { setTimeout(() => u.onend?.(), 0); }, cancel() {}, pause() {}, resume() {},
  addEventListener() {}, removeEventListener() {},
} });
"""

# every word that gets highlighted, in order
WATCH = """
window.__said = [];
new MutationObserver((changes) => {
  for (const c of changes) if (c.target.classList?.contains("rd-current")) window.__said.push(c.target.textContent);
}).observe(document.querySelector(".rd-page"), { subtree: true, attributes: true, attributeFilter: ["class"] });
"""


def pedidos() -> list[dict]:
    f = VOZES / "pedidos.jsonl"
    return [json.loads(line) for line in f.read_text(encoding="utf-8").splitlines()] if f.exists() else []


def open_reading(page, server, name: str, text: str) -> None:
    (server.root / name).write_text(text, encoding="utf-8")
    reload(page)
    page.click(f"text={name}")
    page.wait_for_selector(".ce-editor-header")
    page.wait_for_timeout(500)  # the column may come open from the test before
    if not page.locator(".rd").count():
        page.click('.ce-editor-header button:has-text("Leitura")')
    page.wait_for_selector(".rd-page h1")


def wait_idle(page, timeout=15000) -> None:
    page.wait_for_selector('.rd-tool[title="Ler em voz alta"]', timeout=timeout)
    page.wait_for_selector('.rd-tool[title="Parar"]', state="detached", timeout=timeout)


def test_without_the_voice_program_there_are_only_the_systems_voices(page, server):
    # first: nothing has started the program yet
    shutil.move(VOZES / ".venv", VOZES / ".venv-fora")
    try:
        assert page.request.get("/api/plugins/leitura/vozes").json() == {"vozes": []}
        res = page.request.post("/api/plugins/leitura/falar", data={"voz": "kokoro:pm_alex", "texto": "Olá."})
        assert res.status == 404
        assert str(VOZES) in res.json()["detail"] and "instalar.ps1" in res.json()["detail"]
    finally:
        shutil.move(VOZES / ".venv-fora", VOZES / ".venv")
    assert pedidos() == []


def test_a_neural_voice_reads_sentence_by_sentence_with_the_word_highlighted(page, server):
    page.add_init_script(FAKE_SPEECH)
    open_reading(page, server, "neural.md", "# Voz\n\nPrimeira frase aqui. Segunda frase também!\n\nOutro parágrafo.\n")
    page.click('.rd-tool[title="Fonte, espaçamento, cores…"]')
    voice = page.get_by_label("Voz", exact=True)
    labels = voice.locator("option").all_inner_texts()
    assert "Kokoro · Alex (pt-BR) — voz neural, do computador" in labels
    assert "Microsoft Maria (pt-BR)" in labels
    # chosen, it is loaded before the first ▶
    voice.select_option("neural:kokoro:pm_alex")
    page.wait_for_function("JSON.parse(localStorage.getItem('ce-leitura')).voice === 'neural:kokoro:pm_alex'")
    for _ in range(50):
        if {"pedido": "preparar", "voz": "kokoro:pm_alex"} in pedidos():
            break
        page.wait_for_timeout(100)
    assert {"pedido": "preparar", "voz": "kokoro:pm_alex"} in pedidos()
    page.evaluate(WATCH)
    before = len(pedidos())
    page.click('.rd-tool[title="Ler em voz alta"]')
    # paused and resumed on the way, it still reads to the end
    page.click('.rd-tool[title="Pausar"]')
    page.wait_for_selector('.rd-tool[title="Continuar"]')
    page.wait_for_timeout(700)
    page.click('.rd-tool[title="Continuar"]')
    wait_idle(page)
    spoken = [(p["voz"], p["texto"]) for p in pedidos()[before:] if p["pedido"] == "falar"]
    assert spoken == [("kokoro:pm_alex", t) for t in ("Voz", "Primeira frase aqui.", "Segunda frase também!", "Outro parágrafo.")]
    said = page.evaluate("__said")
    assert [w for w in said if w in ("Voz", "Primeira", "aqui", "Segunda", "também", "Outro", "parágrafo")] == \
        ["Voz", "Primeira", "aqui", "Segunda", "também", "Outro", "parágrafo"], said
    assert page.locator(".rd-current").count() == 0  # nothing highlighted once it's over
    # a double click reads from that paragraph on
    before = len(pedidos())
    page.dblclick(".rd-page p >> nth=1")
    wait_idle(page)
    assert [p["texto"] for p in pedidos()[before:] if p["pedido"] == "falar"] == ["Outro parágrafo."]


def test_a_neural_voice_that_fails_says_why_and_stops(page, server):
    open_reading(page, server, "quebra.md", "# Antes\n\nAqui QUEBRA a voz.\n\nDepois.\n")
    page.click('.rd-tool[title="Fonte, espaçamento, cores…"]')
    page.get_by_label("Voz", exact=True).select_option("neural:kokoro:pm_alex")
    before = len(pedidos())
    page.click('.rd-tool[title="Ler em voz alta"]')
    page.wait_for_selector(".m-toast:has-text('sem memória')")
    wait_idle(page)
    assert [p["texto"] for p in pedidos()[before:] if p["pedido"] == "falar"][-1] == "Aqui QUEBRA a voz."
    assert page.locator(".rd-reading").count() == 0
