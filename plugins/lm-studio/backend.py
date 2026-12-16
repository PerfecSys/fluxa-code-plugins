"""LM Studio: a conversation with the model loaded in LM Studio (or any server that speaks
OpenAI's chat API) in the assistants' column. With a folder open the model reads it by itself
and proposes writes and commands for the user to approve (chat.py, tools.py); its settings are
its own (settings.py). Everything at /api/plugins/lm-studio/."""

from pathlib import Path

from fastapi import APIRouter

from i18n import add_folder

from . import chat, settings

add_folder(Path(__file__).resolve().parent / "locales")  # this plugin's messages (i18n)

router = APIRouter()
router.include_router(chat.router)
router.include_router(settings.router)
