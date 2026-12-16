"""Codex: the user's own Codex as an assistant of the right-hand column — the conversation,
every change its sandbox doesn't allow asked in the editor first (codex.py) —, its prompts and
skills (prompts.py) and its settings (settings.py). Everything at /api/plugins/codex/; its
app-server goes when the editor closes (shutdown)."""

from pathlib import Path

from fastapi import APIRouter

from i18n import add_folder

from . import codex, prompts, settings

add_folder(Path(__file__).resolve().parent / "locales")  # this plugin's messages (i18n)

router = APIRouter()
router.include_router(settings.router)
router.include_router(prompts.router)
router.include_router(codex.router)


def shutdown() -> None:
    codex.stop_all()
