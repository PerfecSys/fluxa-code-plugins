"""As vozes neurais da Leitura: um programa à parte, no ambiente que instalar.ps1 cria
(%USERPROFILE%\\fluxa-vozes: o Python 3.12 com Kokoro e Piper, e os modelos em modelos\\).

Não entra no editor: as bibliotecas dele (torch, Kokoro, Piper, espeak-ng) não estão no editor, e
o Piper e o espeak-ng são GPL. O backend.py da Leitura liga este programa quando uma voz neural é
pedida e conversa com ele por linhas JSON, uma por pedido, na entrada e na saída padrão:

    {"pedido": "vozes"}                                  → {"vozes": [{"id", "nome", "lang"}…]}
    {"pedido": "preparar", "voz": id}                    → {"ok": true}   (carrega o modelo)
    {"pedido": "falar", "voz": id, "texto": "…"}         → {"wav": base64, "duracao": s,
                                                            "palavras": [[letra, segundos]…]}
    qualquer erro                                        → {"erro": "…"}

"palavras" diz, para cada palavra do texto (a posição da primeira letra dela), quando ela começa a
ser falada: é o que a Leitura usa para destacar a palavra. O Kokoro diz quanto dura cada fonema,
e o tempo de cada palavra sai dele. O Piper desta voz não diz, e o tempo é estimado pela posição da
palavra entre os fonemas da frase. Se as palavras do texto e as dos fonemas não baterem (um número
escrito por extenso, uma sigla), a estimativa é pela posição da palavra no texto.

Nada sai da máquina: os modelos são baixados uma vez (`--baixar`, pelo instalar.ps1) e, depois, o
programa roda com o Hugging Face desligado (HF_HUB_OFFLINE).

    python vozes.py --baixar      baixa os modelos e confere cada voz
    python vozes.py --testar      fala uma frase em cada voz e mostra o tempo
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

PALAVRA = re.compile(r"\w[\w'’-]*")  # uma palavra do texto: começa por letra ou número
LETRA = re.compile(r"\w")

_kokoro = None  # o KPipeline, carregado na primeira voz do Kokoro
_piper: dict = {}  # voz → PiperVoice


def _wav(amostras_int16: bytes, taxa: int) -> bytes:
    saida = io.BytesIO()
    with wave.open(saida, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(taxa)
        w.writeframes(amostras_int16)
    return saida.getvalue()


def _por_posicao(texto: str, duracao: float) -> list[list[float]]:
    """O tempo de cada palavra pela posição dela no texto: a estimativa de quando nada mais bate."""
    total = max(1, len(texto))
    return [[m.start(), round(float(duracao) * m.start() / total, 3)] for m in PALAVRA.finditer(texto)]


def _casar(texto: str, inicios: list[float], duracao: float) -> list[list[float]]:
    """Cada palavra do texto com o começo da palavra correspondente nos fonemas, na ordem."""
    palavras = list(PALAVRA.finditer(texto))
    if len(palavras) != len(inicios):
        return _por_posicao(texto, duracao)
    return [[m.start(), round(float(t), 3)] for m, t in zip(palavras, inicios)]


def _inicios_nos_fonemas(fonemas: str, tempo_de) -> list[float]:
    """O começo de cada palavra de uma sequência de fonemas (separadas por espaço), pelo tempo do
    primeiro fonema dela. Um trecho só de pontuação não é palavra."""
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
        if dur and len(dur) == len(fonemas) + 2:  # <bos>, um por caractere dos fonemas, <eos>
            acumulado = np.cumsum(dur)
            base = agora
            # o caractere i dos fonemas começa depois do <bos> e dos i anteriores (40 quadros por segundo)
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
        except ImportError:  # o Piper de antes de 1.9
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
        raise ValueError(f"voz desconhecida: {voz}")
    motor, nome = voz.split(":", 1)
    wav, duracao, palavras = (_kokoro_falar if motor == "kokoro" else _piper_falar)(nome, texto)
    return {"wav": base64.b64encode(wav).decode("ascii"), "duracao": round(duracao, 3), "palavras": palavras}


def preparar(voz: str) -> None:
    falar(voz, "Olá.")


def _baixar() -> None:
    MODELOS.mkdir(parents=True, exist_ok=True)
    for voz in VOZES:
        motor, nome = voz.split(":", 1)
        if motor == "piper":
            for ext in ("", ".json"):
                destino = MODELOS / f"pt_BR-{nome}-medium.onnx{ext}"
                if not destino.exists():
                    print(f"baixando {destino.name}…", flush=True)
                    urllib.request.urlretrieve(PIPER_URL.format(v=nome) + ext, destino)
        preparar(voz)  # o Kokoro baixa o modelo e a voz pelo Hugging Face, na pasta modelos\hf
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
        print(f"{VOZES[voz]['nome']:16} carregar {carregar:4.1f} s · {r['duracao']:4.1f} s de fala em {gasto:4.2f} s"
              f" · {len(r['palavras'])} palavras: {r['palavras'][:4]}…", flush=True)


def servir() -> None:
    """Responde aos pedidos do backend.py, um por linha, até a entrada fechar. O que as bibliotecas
    escrevem vai para a saída de erro — também o que as nativas (espeak-ng, onnxruntime) escrevem
    direto no descritor 1: as respostas saem por uma cópia dele, e o 1 passa a ser o 2."""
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
                    resposta = {"erro": f"pedido desconhecido: {tipo}"}
            except Exception as e:  # noqa: BLE001 — o erro vai para quem pediu, e o programa continua
                resposta = {"erro": f"{type(e).__name__}: {e}"}
            saida.write(json.dumps(resposta, ensure_ascii=False) + "\n")
            saida.flush()


if __name__ == "__main__":
    # no console do Windows (cp1252) um ✓ não tem letra: vira ?, em vez de parar o programa
    for fluxo in (sys.stdout, sys.stderr):
        fluxo.reconfigure(errors="replace")
    if "--baixar" in sys.argv:
        _baixar()
    elif "--testar" in sys.argv:
        _testar()
    else:
        servir()
