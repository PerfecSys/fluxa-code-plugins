"""Leitura's neural voices: a program of its own, in the environment instalar.ps1 makes
(%USERPROFILE%\\fluxa-vozes: Python 3.12 with Kokoro and Piper, and the models in modelos\\).

It is not part of the editor: its libraries (torch, Kokoro, Piper, espeak-ng) are not in the editor, and
Piper and espeak-ng are GPL. Leitura's backend.py starts this program when a neural voice is asked
for and talks to it in lines of JSON, one per request, on the standard input and output:

    {"pedido": "vozes"}                                  → {"vozes": [{"id", "nome", "lang"}…]}
    {"pedido": "preparar", "voz": id}                    → {"ok": true}   (loads the model)
    {"pedido": "falar", "voz": id, "texto": "…"}         → {"wav": base64, "duracao": s,
                                                            "palavras": [[letter, seconds]…]}
    any error                                            → {"erro": "…"}

"palavras" says, for each word of the text (the position of its first letter), when it starts to be
spoken: Leitura highlights the word by it. Kokoro says how long each phoneme lasts, and each word's
time comes from that. This Piper voice doesn't, and the time is estimated from the word's position
among the sentence's phonemes. When the text's words and the phonemes' don't match (a number spelled
out, an acronym), the estimate is by the word's position in the text.

Nothing leaves the machine: the models are downloaded once (`--baixar`, by instalar.ps1) and, from
then on, the program runs with Hugging Face switched off (HF_HUB_OFFLINE).

    python vozes.py --baixar      downloads the models and checks each voice
    python vozes.py --testar      speaks a sentence in each voice and shows the time it takes
"""

import base64
import io
import json
import os
import re
import sys
import time
import urllib.request
import wave
from pathlib import Path

PASTA = Path(os.environ.get("FLUXA_VOZES") or Path.home() / "fluxa-vozes")
MODELOS = PASTA / "modelos"
os.environ.setdefault("HF_HOME", str(MODELOS / "hf"))
if "--baixar" not in sys.argv:
    os.environ["HF_HUB_OFFLINE"] = "1"

PIPER_URL = "https://huggingface.co/rhasspy/piper-voices/resolve/main/pt/pt_BR/{v}/medium/pt_BR-{v}-medium.onnx"

VOZES = {
    "kokoro:pm_alex": {"nome": "Kokoro · Alex", "lang": "pt-BR"},
    "kokoro:pf_dora": {"nome": "Kokoro · Dora", "lang": "pt-BR"},
    "piper:faber": {"nome": "Piper · Faber", "lang": "pt-BR"},
}

PALAVRA = re.compile(r"\w[\w'’-]*")  # a word of the text: it starts with a letter or a digit
LETRA = re.compile(r"\w")

_kokoro = None  # the KPipeline, loaded with the first Kokoro voice
_piper: dict = {}  # voice → PiperVoice


def _wav(amostras_int16: bytes, taxa: int) -> bytes:
    saida = io.BytesIO()
    with wave.open(saida, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(taxa)
        w.writeframes(amostras_int16)
    return saida.getvalue()


def _por_posicao(texto: str, duracao: float) -> list[list[float]]:
    """Each word's time by its position in the text: the estimate for when nothing else matches."""
    total = max(1, len(texto))
    return [[m.start(), round(float(duracao) * m.start() / total, 3)] for m in PALAVRA.finditer(texto)]


def _casar(texto: str, inicios: list[float], duracao: float) -> list[list[float]]:
    """Each word of the text with the start of its counterpart in the phonemes, in order."""
    palavras = list(PALAVRA.finditer(texto))
    if len(palavras) != len(inicios):
        return _por_posicao(texto, duracao)
    return [[m.start(), round(float(t), 3)] for m, t in zip(palavras, inicios)]


def _inicios_nos_fonemas(fonemas: str, tempo_de) -> list[float]:
    """The start of each word of a sequence of phonemes (separated by spaces), by the time of its
    first phoneme. A stretch of punctuation alone is not a word."""
    inicios, i = [], 0
    for pedaco in fonemas.split(" "):
        if LETRA.search(pedaco):
            inicios.append(tempo_de(i))
        i += len(pedaco) + 1
    return inicios


def _kokoro_falar(voz: str, texto: str) -> tuple[bytes, float, list]:
    global _kokoro
    import numpy as np
    from num2words import num2words

    if _kokoro is None:
        from kokoro import KPipeline

        _kokoro = KPipeline(lang_code="p", repo_id="hexgrad/Kokoro-82M")
    falado = re.sub(r"\d+", lambda m: num2words(int(m[0]), lang="pt_BR"), texto)
    partes, inicios, agora = [], [], 0.0
    for r in _kokoro(falado, voice=voz, speed=1):
        if r.audio is None:
            continue
        audio = r.audio.numpy() if hasattr(r.audio, "numpy") else np.asarray(r.audio)
        dur = r.pred_dur.tolist() if r.pred_dur is not None else None
        fonemas = r.phonemes or ""
        if dur and len(dur) == len(fonemas) + 2:  # <bos>, one per character of the phonemes, <eos>
            acumulado = np.cumsum(dur)
            base = agora
            # the phonemes' character i starts after <bos> and the i before it (40 frames per second)
            inicios += _inicios_nos_fonemas(fonemas, lambda i, a=acumulado, b=base: b + max(0, a[i] - 3) / 40)
        else:
            base, n, d = agora, max(1, len(fonemas)), len(audio) / 24000
            inicios += _inicios_nos_fonemas(fonemas, lambda i, b=base, d=d, n=n: b + d * i / n)
        partes.append(audio)
        agora += len(audio) / 24000
    onda = np.concatenate(partes) if partes else np.zeros(1, dtype=np.float32)
    pcm = (np.clip(onda, -1, 1) * 32767).astype("<i2").tobytes()
    return _wav(pcm, 24000), agora, _casar(texto, inicios, agora)


def _piper_voz(nome: str):
    if nome not in _piper:
        try:
            from piper_tts import PiperVoice
        except ImportError:  # Piper from before 1.9
            from piper import PiperVoice
        _piper[nome] = PiperVoice.load(str(MODELOS / f"pt_BR-{nome}-medium.onnx"))
    return _piper[nome]


def _piper_falar(nome: str, texto: str) -> tuple[bytes, float, list]:
    voz = _piper_voz(nome)
    pcm, inicios, agora, taxa = [], [], 0.0, 22050
    for pedaco in voz.synthesize(texto):
        taxa = pedaco.sample_rate
        dur = len(pedaco.audio_int16_bytes) / 2 / taxa
        fonemas = "".join(pedaco.phonemes or [])
        n = max(1, len(fonemas))
        inicios += _inicios_nos_fonemas(fonemas, lambda i, b=agora, d=dur, n=n: b + d * i / n)
        pcm.append(pedaco.audio_int16_bytes)
        agora += dur
    return _wav(b"".join(pcm), taxa), agora, _casar(texto, inicios, agora)


def falar(voz: str, texto: str) -> dict:
    if voz not in VOZES:
        raise ValueError(f"unknown voice: {voz}")
    motor, nome = voz.split(":", 1)
    wav, duracao, palavras = (_kokoro_falar if motor == "kokoro" else _piper_falar)(nome, texto)
    return {"wav": base64.b64encode(wav).decode("ascii"), "duracao": round(duracao, 3), "palavras": palavras}


def preparar(voz: str) -> None:
    falar(voz, "Olá.")


def _said(pt: str, en: str) -> str:
    """What the person installing reads, in the language instalar.ps1 speaks."""
    return pt if os.environ.get("FLUXA_VOZES_LANG") == "pt" else en


def _baixar() -> None:
    MODELOS.mkdir(parents=True, exist_ok=True)
    for voz in VOZES:
        motor, nome = voz.split(":", 1)
        if motor == "piper":
            for ext in ("", ".json"):
                destino = MODELOS / f"pt_BR-{nome}-medium.onnx{ext}"
                if not destino.exists():
                    print(_said(f"baixando {destino.name}…", f"downloading {destino.name}…"), flush=True)
                    urllib.request.urlretrieve(PIPER_URL.format(v=nome) + ext, destino)
        preparar(voz)  # Kokoro downloads the model and the voice from Hugging Face, into modelos\hf
        print(f"✓ {VOZES[voz]['nome']}", flush=True)


def _testar() -> None:
    frase = "Na décima primeira hora do turno, o Ferano estava contando pedras."
    for voz in VOZES:
        t0 = time.perf_counter()
        preparar(voz)
        carregar = time.perf_counter() - t0
        t0 = time.perf_counter()
        r = falar(voz, frase)
        gasto = time.perf_counter() - t0
        print(f"{VOZES[voz]['nome']:16} load {carregar:4.1f} s · {r['duracao']:4.1f} s of speech in {gasto:4.2f} s"
              f" · {len(r['palavras'])} words: {r['palavras'][:4]}…", flush=True)


def servir() -> None:
    """Answers backend.py's requests, one per line, until the input closes. What the libraries write
    goes to the standard error — also what the native ones (espeak-ng, onnxruntime) write straight to
    descriptor 1: the answers go out by a copy of it, and 1 becomes 2."""
    sys.stdout.flush()
    with open(os.dup(1), "w", encoding="utf-8", newline="\n") as saida:
        os.dup2(2, 1)
        sys.stdout = sys.stderr
        for linha in sys.stdin:
            if not linha.strip():
                continue
            try:
                pedido = json.loads(linha)
                tipo = pedido.get("pedido")
                if tipo == "vozes":
                    resposta = {"vozes": [{"id": k, **v} for k, v in VOZES.items()]}
                elif tipo == "preparar":
                    preparar(pedido["voz"])
                    resposta = {"ok": True}
                elif tipo == "falar":
                    resposta = falar(pedido["voz"], str(pedido.get("texto") or ""))
                else:
                    resposta = {"erro": f"unknown request: {tipo}"}
            except Exception as e:  # noqa: BLE001 — the error goes to whoever asked, and the program goes on
                resposta = {"erro": f"{type(e).__name__}: {e}"}
            saida.write(json.dumps(resposta, ensure_ascii=False) + "\n")
            saida.flush()


if __name__ == "__main__":
    # the Windows console (cp1252) has no letter for ✓: it becomes ?, instead of stopping the program
    for fluxo in (sys.stdout, sys.stderr):
        fluxo.reconfigure(errors="replace")
    if "--baixar" in sys.argv:
        _baixar()
    elif "--testar" in sys.argv:
        _testar()
    else:
        servir()
