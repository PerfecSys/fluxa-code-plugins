"""Claude Code: the user's own Claude Code as an assistant of the right-hand column — the
conversation, every change asked in the editor first (agent.py), the commands it may run
without asking (commands.py) and its settings (settings.py). Everything at
/api/plugins/claude-code/; its claude processes go when the editor closes (shutdown)."""

from pathlib import Path
from types import SimpleNamespace

from fastapi import APIRouter

from i18n import add_folder

from . import agent, settings
from .commands import command_prefix

add_folder(Path(__file__).resolve().parent / "locales")  # this plugin's messages (i18n)

router = APIRouter()
router.include_router(agent.router)
router.include_router(settings.router)

# An editor whose assistants run on the company's server (the core's remote.py) lends it this
# machine's hands, and asks here how a command reads: which run without asking — only reading, or
# allowed for good — and what "always allow" keeps of one. The same reading, and the same list, as
# for a Claude Code that runs here.
try:
    import remote
except ImportError:  # an editor from before that
    pass
else:
    remote.commands = SimpleNamespace(free=agent.command_free, prefix=command_prefix, always=agent.command_always)


def shutdown() -> None:
    agent.stop_all()
