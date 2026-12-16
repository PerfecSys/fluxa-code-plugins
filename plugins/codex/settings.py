"""The plugin's settings — which codex, the mode, model and effort a conversation starts with,
the key that sends — in codex.json beside the editor's config. Codex's own (~/.codex: the
login, config.toml, its threads) stay Codex's."""

import json
from pathlib import Path
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

import config_store

router = APIRouter()

DEFAULTS = {
    "codexPath": "",  # empty: on the PATH, else the one of VS Code's extension or of the Codex app
    "codexModel": "",  # empty: Codex's own default (config.toml)
    "codexEffort": "",  # low | medium | high | xhigh | max — empty: the model's default
    "codexMode": "ask",  # how a conversation starts: ask | edits | plan
    "codexSendKey": "enter",  # enter | ctrl-enter
}


def _path() -> Path:
    return Path(config_store.CONFIG_PATH).parent / "codex.json"


def load() -> dict:
    try:
        stored = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        stored = {}
    if not isinstance(stored, dict):
        stored = {}
    return {**DEFAULTS, **{k: v for k, v in stored.items() if k in DEFAULTS}}


def save(changes: dict) -> dict:
    data = {**load(), **{k: v for k, v in changes.items() if k in DEFAULTS}}
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return data


@router.get("/settings")
def get_settings():
    return load()


class SettingsBody(BaseModel):
    codexPath: str | None = None
    codexModel: str | None = None
    codexEffort: Literal["", "minimal", "low", "medium", "high", "xhigh", "max"] | None = None
    codexMode: Literal["ask", "edits", "plan"] | None = None
    codexSendKey: Literal["enter", "ctrl-enter"] | None = None


@router.put("/settings")
def put_settings(body: SettingsBody):
    return save({k: v for k, v in body.model_dump().items() if v is not None})
