"""The plugin's settings — which claude, the model and effort a conversation starts with, its
mode, the key that sends, extra environment, the commands it runs without asking — in
claude-code.json beside the editor's config. Claude Code's own (~/.claude, the login) stay
Claude Code's.

The first time, they come from the editor's config: the keys it kept before Claude Code was a
plugin (claudePath, claudeModel…), which stay there untouched.
"""

import json
from pathlib import Path
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

import config_store

router = APIRouter()

DEFAULTS = {
    "claudePath": "",  # empty: found on the PATH
    "claudeModel": "",  # opus | sonnet | haiku — empty: Claude Code's own default
    "claudeEffort": "",  # low | medium | high | xhigh | max
    "claudeMode": "ask",  # how a conversation starts: ask | edits | plan
    "claudeSendKey": "enter",  # enter | ctrl-enter
    "claudeEnv": "",  # KEY=VALUE lines added to its environment
    "claudeAllow": [],  # command prefixes it runs without asking ("git status")
}


def _path() -> Path:
    return Path(config_store.CONFIG_PATH).parent / "claude-code.json"


def load() -> dict:
    try:
        stored = json.loads(_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        stored = config_store.load_config()  # the keys from before the plugin, if any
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
    claudePath: str | None = None
    claudeModel: str | None = None
    claudeEffort: Literal["", "low", "medium", "high", "xhigh", "max"] | None = None
    claudeMode: Literal["ask", "edits", "plan"] | None = None
    claudeSendKey: Literal["enter", "ctrl-enter"] | None = None
    claudeEnv: str | None = None
    claudeAllow: list[str] | None = None


@router.put("/settings")
def put_settings(body: SettingsBody):
    return save({k: v for k, v in body.model_dump().items() if v is not None})
