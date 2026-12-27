"""Leitura: the neural voices, through a program of their own (vozes/vozes.py).

The system's voices the page uses by itself (speechSynthesis). The neural ones — Kokoro and Piper — run
in another Python, that of the environment vozes/instalar.ps1 makes in %USERPROFILE%\\fluxa-vozes (or where
FLUXA_VOZES says): their libraries are not in the editor, and some are GPL. Without that
environment there is no neural voice, and Leitura keeps to the system's.

The program starts the first time the page asks and stays on, with the models loaded, until the
editor closes (shutdown). One request at a time: the program answers in order.

    GET  /api/plugins/leitura/vozes      {"vozes": [{"id", "nome", "lang"}…]}  (empty without the environment)
    POST /api/plugins/leitura/preparar   {"voz"} → loads the model before the first play
    POST /api/plugins/leitura/falar      {"voz", "texto"} → the sound (audio/wav); in the X-Palavras
                                         header, [[letter, seconds]…]: when each word starts
"""

import json
import os
import queue
import subprocess
import threading
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import Response
from i18n import add_folder, http_error
from pydantic import BaseModel

try:
    from wsl_utils import NO_WINDOW
except ImportError:  # an editor from before it
    NO_WINDOW = 0

add_folder(Path(__file__).resolve().parent / "locales")  # this plugin's messages (i18n)

router = APIRouter()

PROGRAMA = Path(__file__).resolve().parent / "vozes" / "vozes.py"
ESPERA = {"vozes": 30, "preparar": 300, "falar": 180}  # seconds; the first Kokoro loads torch

_lock = threading.Lock()
_proc: subprocess.Popen | None = None
_linhas: "queue.Queue[bytes]" = queue.Queue()


def pasta() -> Path:
    return Path(os.environ.get("FLUXA_VOZES") or Path.home() / "fluxa-vozes")


def python() -> Path | None:
    """The Python of the voices' environment, if there is one."""
    exe = pasta() / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    return exe if exe.exists() else None


def _ler(proc: subprocess.Popen, linhas: "queue.Queue[bytes]") -> None:
    for linha in proc.stdout:
        linhas.put(linha)
    linhas.put(b"")  # the program ended


def _ligar() -> subprocess.Popen:
    global _proc, _linhas
    exe = python()
    if exe is None:
        raise http_error(404, "rd.neuralMissing", folder=str(pasta()))
    env = {k: v for k, v in os.environ.items() if k not in ("VIRTUAL_ENV", "PYTHONHOME", "PYTHONPATH")}
    env.update(FLUXA_VOZES=str(pasta()), PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    # what the libraries write goes to the log: warnings, and the error of a crash
    with open(pasta() / "vozes.log", "ab") as log:
        _proc = subprocess.Popen([str(exe), "-u", str(PROGRAMA)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=log, env=env, cwd=str(pasta()), creationflags=NO_WINDOW)
    _linhas = queue.Queue()
    threading.Thread(target=_ler, args=(_proc, _linhas), name="leitura-vozes", daemon=True).start()
    return _proc


def _parar() -> None:
    global _proc
    proc, _proc = _proc, None
    if proc is not None and proc.poll() is None:
        proc.kill()


def _pedir(pedido: dict) -> dict:
    """A request to the program and its answer. A program that ended is started again, once;
    one that doesn't answer in time is stopped."""
    with _lock:
        for tentativa in (1, 2):
            proc = _proc if _proc is not None and _proc.poll() is None else _ligar()
            try:
                proc.stdin.write((json.dumps(pedido) + "\n").encode("utf-8"))
                proc.stdin.flush()
                linha = _linhas.get(timeout=ESPERA.get(pedido.get("pedido"), 120))
            except (OSError, ValueError):
                linha = b""
            except queue.Empty:
                _parar()
                raise http_error(504, "rd.neuralTimeout") from None
            if linha:
                resposta = json.loads(linha.decode("utf-8"))
                if "erro" in resposta:
                    raise http_error(502, "rd.neuralFailed", error=resposta["erro"])
                return resposta
            _parar()
            if tentativa == 2:
                raise http_error(502, "rd.neuralExited", log=str(pasta() / "vozes.log"))
    raise AssertionError  # never gets here


class Fala(BaseModel):
    voz: str
    texto: str = ""


@router.get("/vozes")
def vozes():
    if python() is None:
        return {"vozes": []}
    return {"vozes": _pedir({"pedido": "vozes"})["vozes"]}


@router.post("/preparar")
def preparar(body: Fala):
    return _pedir({"pedido": "preparar", "voz": body.voz})


@router.post("/falar")
def falar(body: Fala):
    import base64

    r = _pedir({"pedido": "falar", "voz": body.voz, "texto": body.texto})
    return Response(base64.b64decode(r["wav"]), media_type="audio/wav", headers={
        "X-Palavras": json.dumps(r["palavras"], separators=(",", ":")),
        "X-Duracao": str(r["duracao"]),
        "Cache-Control": "no-store",
    })


def shutdown() -> None:
    with _lock:
        _parar()
