"""The plugin's settings — LM Studio's address, the model, how to load it — in lm-studio.json
beside the editor's config, and what Settings → LM Studio does with them: list the models
LM Studio has, and load one with a context window through LM Studio's own program (lms).

The first time, they come from the editor's config: the keys it kept before LM Studio was a
plugin (lmStudioUrl, model, contextLength, lmsPath), which stay there untouched.
"""

import asyncio
import json
import os
from pathlib import Path

import httpx
from fastapi import APIRouter
from pydantic import BaseModel

import config_store
from i18n import http_error, t
from wsl_utils import NO_WINDOW

router = APIRouter()

LMS = Path.home() / ".lmstudio" / "bin" / ("lms.exe" if os.name == "nt" else "lms")  # LM Studio's CLI
LOAD_TIMEOUT_SECONDS = 600

# The environment can point elsewhere — the editor in a container, LM Studio on the host.
DEFAULTS = {
    "lmStudioUrl": os.environ.get("LMSTUDIO_URL", "http://localhost:1234/v1"),
    "model": "",
    # Model load-time settings, driven through the LM Studio `lms` CLI.
    # Empty (e.g. in a container) disables the "Load model" button gracefully.
    "contextLength": 8192,
    "lmsPath": os.environ.get("LMS_PATH", str(LMS)),
}


def _path() -> Path:
    return Path(config_store.CONFIG_PATH).parent / "lm-studio.json"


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
    lmStudioUrl: str | None = None
    model: str | None = None
    contextLength: int | None = None
    lmsPath: str | None = None


@router.put("/settings")
def put_settings(body: SettingsBody):
    return save({k: v for k, v in body.model_dump().items() if v is not None})


@router.get("/models")
async def list_models():
    base_url = load()["lmStudioUrl"].rstrip("/")
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            resp = await client.get(f"{base_url}/models")
            resp.raise_for_status()
            data = resp.json()
    except httpx.HTTPError as err:
        raise http_error(502, "lm.unreachable", error=err)

    # OpenAI-compatible endpoint (/v1/models): {"data": [{"id": ...}]}
    if "data" in data:
        return [item["id"] for item in data["data"]]
    # LM Studio native endpoint (/api/v0/models or /api/v1/models): {"models": [{"key": ...}]}
    if "models" in data:
        return [item["key"] for item in data["models"]]
    raise http_error(502, "lm.unexpected")


class LoadModelBody(BaseModel):
    contextLength: int | None = None
    estimateOnly: bool = False


async def _run_lms(lms_path: str, args: list[str]) -> tuple[int | None, str]:
    proc = await asyncio.create_subprocess_exec(
        lms_path, *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        creationflags=NO_WINDOW,
    )
    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=LOAD_TIMEOUT_SECONDS)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return None, f"lms timed out after {LOAD_TIMEOUT_SECONDS}s."
    return proc.returncode, stdout.decode(errors="replace")


@router.post("/load-model")
async def load_model(body: LoadModelBody):
    cfg = load()
    model = cfg.get("model")
    if not model:
        raise http_error(400, "lm.noModel")

    lms_path = cfg.get("lmsPath") or ""
    if not lms_path or not Path(lms_path).exists():
        raise http_error(400, "lm.noLms", path=lms_path or t("lm.empty"))

    ctx = body.contextLength or cfg.get("contextLength") or 8192
    load_args = ["load", model, "-c", str(ctx), "-y"]
    if body.estimateOnly:
        load_args.append("--estimate-only")

    # Reload cleanly: unload any current instance of this model first (ignore
    # failures — it may simply not be loaded yet). Skipped for estimates.
    if not body.estimateOnly:
        await _run_lms(lms_path, ["unload", model])

    code, output = await _run_lms(lms_path, load_args)
    if code != 0:
        raise http_error(502, "lm.loadFailed", code=code, output=output[-1500:])
    return {"ok": True, "model": model, "contextLength": ctx, "output": output[-2000:]}
