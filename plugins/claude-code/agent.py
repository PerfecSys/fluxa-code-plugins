"""The assistant, as Claude Code works in VS Code: the user's own Claude Code — their
installation, their login, their subscription — runs in the workspace, and the editor
shows the conversation and asks the user before each change.

Where it runs: with a folder of the machine the editor runs on, the `claude` found there;
with a WSL folder opened from Windows (\\\\wsl.localhost\\...), the `claude` inside that
distro (wsl.exe, as the terminal does), which sees the workspace by its Linux path.

One `claude -p` process per conversation, stream-json both ways: every user message goes
to its stdin, every event it prints becomes an event on screen. A PreToolUse hook (given
through --settings: the user's own configuration is left alone) asks the editor before
each tool. The hook and the editor talk through files in a temporary folder both sides
see (/mnt/c/... from WSL) — no port, so it works from WSL without mirrored networking:
the hook writes the event as <id>.req and waits for <id>.res. Reading inside the
workspace goes ahead; edits and commands wait for the user — unless the mode says
otherwise (edit automatically; plan mode changes nothing) or the user allowed that
command for good. The mode and the model change while it runs (control requests on
stdin, as the Agent SDK sends them); the effort takes a new process, which `--resume`
puts back in the same conversation.

Prompts are Claude Code's own commands: Markdown files in .claude/commands/ of the
workspace (and ~/.claude), typed as /name — the same in the terminal and in VS Code.

Earlier conversations are Claude Code's own transcripts (~/.claude/projects/<the workspace's
path, - for every other character>/<session>.jsonl, where it runs: in WSL, the distro's).
The panel lists them, shows one again — its lines go through the same conversion as the
live events — and the next message `--resume`s it.

It is the Claude Code plugin's (backend.py): its routes at /api/plugins/claude-code/, its
settings its own (settings.py).

The plugins' tools (plugins.agent_tools(): the Bancos plugin's queries, say) reach Claude
Code through the editor's own MCP server (routers/mcp.py), given to it with --mcp-config and
a token only this run of the editor knows. Through the same hook, a tool that only reads goes
ahead; any other waits for the user's yes.

One conversation at a time, per window: a new one ends the one before. An editor has one window
— except a hosted one whose assistants serve the person's own editor (the core's remote.py),
which may have several open on that machine, each on its own project. Each call from there says
its window (routers/mcp.py: WINDOW); a conversation keeps the window it was started in, and the
plugins' tools it calls act on that window's project. A window closed leaves its conversation
behind, so no more than WINDOWS are kept: past that, the one used least recently ends.

There, too, a conversation rests: its Claude Code — some 200 MB of the company's server, for
each conversation of each person — ends once it has waited IDLE seconds for a message
(CE_ASSISTANT_IDLE; 0: never), and the next message `--resume`s it, as after a change of effort.
Nothing is lost: what it knows is in its transcript, and between two messages nothing of its own
runs there — its own tools are off, the project is on the person's machine. On that machine,
or on a server whose assistants work on a project of its own, a command or a subagent left
running between messages would end with it: there, it stays.
"""

import concurrent.futures
import contextlib
import functools
import json
import os
import posixpath
import re
import secrets
import shlex
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import unicodedata
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from routers import mcp
from routers.fs import _resolve_within_root, _workspace_root, decode_text
from wsl_utils import NO_WINDOW, wsl_target
from i18n import http_error, language, t
import prompt_files
from prompt_files import NEW_PROMPT, PROMPT_NAME, SKILL_LIMIT, STARTERS
from prompt_files import entry as _prompt, gist as _gist

from .settings import load as load_settings, save as save_settings
from .commands import allowed_for_good, command_prefix, outside, read_only

router = APIRouter()

READ_ONLY = frozenset({"Read", "Glob", "Grep", "LS", "TodoWrite", "ToolSearch", "Task", "Agent"})
EDITS = frozenset({"Write", "Edit", "MultiEdit", "NotebookEdit"})
MAX_RESULT = 4000  # characters of a tool's output shown on screen
USER_CLAUDE = Path.home() / ".claude"  # the user's own commands and skills (this machine)
PLAN = re.compile(r"[\\/]\.claude[\\/]plans[\\/]")  # where Claude Code writes a plan
MODES = {"ask": "default", "edits": "acceptEdits", "plan": "plan"}  # editor → Claude Code
IMAGES = frozenset({"image/png", "image/jpeg", "image/gif", "image/webp"})
SPOOL = Path(tempfile.gettempdir()) / "fluxa-code-agent"  # hook ⇄ editor, one folder per conversation

HOOK_SH = r"""#!/bin/sh
# Claude Code's PreToolUse hook: the event goes to the editor as a file, the answer
# comes back as one. $1: the conversation's folder. The folder gone, the conversation is
# over (_drop): exit 2 blocks the tool and the hook doesn't wait forever.
d="$1"; id="$(date +%s)-$$"
cat > "$d/$id.tmp" && mv "$d/$id.tmp" "$d/$id.req"
while [ ! -f "$d/$id.res" ]; do [ -d "$d" ] || exit 2; sleep 0.1; done
cat "$d/$id.res"; rm -f "$d/$id.res"
"""
HOOK_PS1 = r"""param([string]$d)
# Claude Code's PreToolUse hook (Windows): as hook.sh. Here it must see its folder go:
# stopping Claude Code's process doesn't stop the hook's.
[Console]::InputEncoding = [Text.Encoding]::UTF8
$id = [guid]::NewGuid().ToString()
$in = [Console]::In.ReadToEnd()
[IO.File]::WriteAllText("$d\$id.tmp", $in, (New-Object Text.UTF8Encoding $false))
Move-Item "$d\$id.tmp" "$d\$id.req"
while (-not (Test-Path "$d\$id.res")) {
    if (-not (Test-Path $d)) { exit 2 }
    Start-Sleep -Milliseconds 100
}
[Console]::Out.Write([IO.File]::ReadAllText("$d\$id.res"))
Remove-Item "$d\$id.res"
"""

# Claude Code's own commands that make sense here; described in the catalogs (agent.builtin.<name>)
BUILT_IN = (
    {"name": "clear", "local": True},
    {"name": "compact"},
    {"name": "context"},
    {"name": "init"},
)

# The files the editor writes for the user — a new prompt, the example prompts, the
# CLAUDE.md — in the interface's language (the user reads and edits them).
INSTRUCTIONS = {
    "pt-BR": """# Instruções para o Claude Code neste projeto

O Claude Code lê este arquivo no começo de toda conversa — no editor, no terminal e no
VS Code. Escreva aqui o que ele deve saber sempre: as convenções do time, como rodar e
testar, o que não pode ser mexido.
""",
    "en": """# Instructions for Claude Code in this project

Claude Code reads this file at the start of every conversation — in the editor, in the
terminal and in VS Code. Write here what it should always know: the team's conventions,
how to run and test, what must not be touched.
""",
}


# --- where Claude Code runs ----------------------------------------------------------

class Where(BaseModel):
    """Where Claude Code runs for a workspace, and how it sees it."""

    model_config = ConfigDict(frozen=True)

    folder: Path  # the workspace, as the editor sees it (a UNC path for a WSL folder on Windows)
    distro: str | None = None  # a WSL folder from Windows: Claude Code runs in this distro
    seen: str  # the workspace, as Claude Code sees it

    @property
    def wsl(self) -> bool:
        return self.distro is not None


def where(folder: Path) -> Where:
    target = wsl_target(str(folder)) if os.name == "nt" else None
    if target:
        return Where(folder=folder, distro=target[0], seen=posixpath.normpath(target[1]))
    folder = folder.resolve()
    return Where(folder=folder, seen=str(folder))


def seen_path(w: Where, path: Path) -> str | None:
    """One of the editor's own paths as Claude Code sees it: in a WSL distro, C:\\x is
    /mnt/c/x and the distro's own UNC path is its Linux path. None when it can't be reached
    from there (another distro, a network share)."""
    if not w.wsl:
        return str(path)
    target = wsl_target(str(path))
    if target:
        return target[1] if target[0].lower() == w.distro.lower() else None
    win = PureWindowsPath(path)
    if len(win.drive) != 2 or win.drive[1] != ":":
        return None
    return f"/mnt/{win.drive[0].lower()}{win.as_posix()[2:]}"


def _settings_env() -> dict[str, str]:
    """The settings' environment variables: KEY=VALUE lines, # starts a comment."""
    text = load_settings().get("claudeEnv") or ""
    pairs = (line.split("=", 1) for line in text.splitlines()
             if "=" in line and not line.lstrip().startswith("#"))
    return {k.strip(): v.strip() for k, v in pairs if k.strip()}


def _native_claude() -> str | None:
    configured = load_settings().get("claudePath")
    if configured:
        return configured if Path(configured).expanduser().is_file() else None
    home = Path.home() / ".local" / "bin"
    return (os.environ.get("CE_CLAUDE") or shutil.which("claude") or next(
        (str(p) for p in (home / "claude", home / "claude.exe") if p.is_file()), None))


def _wsl_claude(distro: str) -> str | None:
    """The distro's claude, as a login shell finds it (~/.local/bin is on that PATH)."""
    try:
        # --exec: the arguments go as they are (with "--" they go through the user's shell)
        done = subprocess.run(["wsl.exe", "-d", distro, "--exec", "bash", "-lc", "command -v claude"],
                              capture_output=True, text=True, timeout=30,
                              stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout.strip() or None


def claude_path(w: Where) -> str | None:
    return _wsl_claude(w.distro) if w.wsl else _native_claude()


def _runner() -> list[str]:
    """What starts Claude Code where the machine sets one (CE_ASSISTANT_RUN, a command line): on
    a company's server the assistants run as another user than the editor's, so that a command
    of theirs doesn't read what the editor keeps (its key at the company's vault). To this
    plugin it is the same process: its standard files, its folder, its exit code."""
    return shlex.split(os.environ.get("CE_ASSISTANT_RUN") or "")


def _args(w: Where, args: list[str], env: dict[str, str]) -> list[str]:
    """The command line: in WSL, through a login shell (its PATH has ~/.local/bin), in the
    workspace's Linux path, the variables passed with env. --exec, not "--": with "--"
    wsl.exe hands the joined line to the user's shell, which eats the quoting."""
    if w.wsl:
        return ["wsl.exe", "-d", w.distro, "--cd", w.seen, "--exec", "bash", "-lc",
                'exec env "$@"', "env", *(f"{k}={v}" for k, v in env.items()), "claude", *args]
    return [*_runner(), _native_claude() or "claude", *args]


def _env(w: Where, env: dict[str, str]) -> dict[str, str]:
    base = {k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"}
    return base if w.wsl else base | env


def _process(w: Where, args: list[str], env: dict[str, str] | None = None) -> dict[str, Any]:
    """Popen/run keyword arguments and the command, for Claude Code in `w`."""
    env = _settings_env() | (env or {})
    kw: dict[str, Any] = {"cwd": str(w.folder), "env": _env(w, env)}
    if os.name == "nt":
        kw["creationflags"] = NO_WINDOW
    return {"args": _args(w, args, env), **kw}


def _run(w: Where, args: list[str], timeout: float = 30) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(**_process(w, args), capture_output=True, text=True,
                              timeout=timeout, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return None


@functools.lru_cache(maxsize=8)
def _version(w: Where, path: str) -> str | None:
    done = _run(w, ["--version"])
    return done.stdout.strip() or None if done else None


def _for_wsl(path: Path) -> str:
    """A Windows path as WSL sees it: C:\\Users\\x → /mnt/c/Users/x."""
    text = str(path).replace("\\", "/")
    if len(text) > 1 and text[1] == ":":
        return f"/mnt/{text[0].lower()}{text[2:]}"
    return text


# --- the conversation ----------------------------------------------------------------

class _Agent(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    id: str
    where: Where
    spool: Path
    model: str | None = None
    effort: str | None = None
    mode: str = "ask"  # a key of MODES
    restart: bool = False  # a flag only a new process takes (the effort): before the next message
    proc: subprocess.Popen | None = None
    stdin: Any = Field(default_factory=threading.Lock)  # messages and control requests
    requests: int = 0  # control requests sent
    watching: bool = False  # the hook folder is being read
    session_id: str | None = None  # Claude Code's own: `--resume` continues it
    events: list[dict[str, Any]] = Field(default_factory=list)
    pending: dict[str, concurrent.futures.Future] = Field(default_factory=dict)
    tools: dict[str, str] = Field(default_factory=dict)  # tool_use_id → tool name
    plan: str | None = None  # the plan file written in this turn (plan mode)
    busy: bool = False
    base: str | None = None  # the editor's own address, for Claude Code (its MCP server)
    window: str = ""  # the person's window it was started in (the docstring) — "": the only one
    used: float = 0.0  # when the panel last asked anything of it (time.monotonic())
    rests: bool = False  # its process may end between messages (the docstring): none of its own tools
    quiet: float = 0.0  # since when it waits for a message (time.monotonic())
    life: Any = Field(default_factory=threading.Lock)  # a message starting it and a rest ending it don't cross

    def emit(self, event: dict[str, Any]) -> None:
        self.events.append(event)


AGENTS: dict[str, _Agent] = {}
WINDOWS = 4  # conversations kept at once, each in a window of its own (the docstring)


def _seconds(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name) or default)
    except ValueError:
        return default


IDLE = _seconds("CE_ASSISTANT_IDLE", 600)  # a conversation's rest, before its process ends (the docstring)


SPOKEN = {"pt-BR": "Brazilian Portuguese", "en": "English"}  # the interface's languages (i18n.LOCALES), as Claude Code is told


def guide(w: Where) -> str:
    """What Claude Code is told about where it runs (on top of its own instructions)."""
    return f"""You are the assistant inside Fluxa Code, a desktop code editor. The workspace —
your working directory — is {w.seen}. The user sees the conversation in the editor's
panel and approves each edit and command there (reading inside the workspace goes
ahead). In plan mode, write the plan and stop: the editor shows it to the user with the
buttons to approve it (there is no ExitPlanMode here). The user's interface is in
{SPOKEN.get(language(), "English")}: answer in {SPOKEN.get(language(), "English")}, unless the user writes to you in
another language — then in theirs. The language of the project, of a skill, or of a tool's
description or result doesn't decide it."""


def stand_ins() -> dict[str, str]:
    """The editor's tools that stand in for Claude Code's own (a plugin's tool with "native":
    "Read", say) — {mcp__editor__maquina_ler_arquivo: Read}. A hosted editor's, whose project is
    on the person's machine: with them, Claude Code starts with its own tools off (_start)."""
    import plugins
    return {f"{mcp.PREFIX}{name}": spec["native"] for name, spec in plugins.agent_tools().items()
            if isinstance(spec.get("native"), str)}


def stand_in_guide(tools: dict[str, str]) -> str:
    """What Claude Code is told when the project isn't where it runs."""
    listed = ", ".join(f"{name} (for {native})" for name, native in tools.items())
    return f"""

The project is NOT on the machine you run on: it is on the user's own machine, and the working
directory above is not it. Your own file and shell tools are switched off here. Work on the
project only through the editor's tools that stand in for them, which act on the user's machine:
{listed}. Their paths are relative to the project's folder. Edits and commands still wait for
the user's approval in the panel."""


def _stand_in(tool: str) -> dict[str, Any] | None:
    """The plugin's tool Claude Code calls by `tool`, when it stands in for one of its own."""
    spec = mcp.tool(tool)
    return spec if spec is not None and isinstance(spec.get("native"), str) else None


def _as_native(spec: dict[str, Any], tool: str, inp: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """A stand-in's call as the panel shows it and the rules below read it: under the name and
    with the arguments of the tool it replaces (the spec's "native_input": its own arguments →
    that tool's), so an edit is an edit — a diff, the plan mode's no — and a command a command.
    A spec that doesn't say how its arguments read stays as it is: a plugin's tool like any."""
    shape = spec.get("native_input")
    try:
        shown = shape(inp) if callable(shape) else None
    except Exception:  # noqa: BLE001 — arguments the model got wrong: the tool itself will say so
        shown = None
    if not isinstance(shown, dict):
        return tool, inp
    return spec["native"], {key: value for key, value in shown.items() if value is not None}  # what wasn't given isn't shown


def _project_path(path: str | None) -> str | None:
    """A stand-in's path — relative to the project, wherever it is — or None: outside it."""
    if not path or path.startswith(("/", "\\")) or (len(path) > 1 and path[1] == ":"):
        return None
    norm = posixpath.normpath(path.replace("\\", "/"))
    return None if norm == ".." or norm.startswith("../") else norm


def _always(spec: dict[str, Any], asked: dict[str, Any]) -> str | None:
    """What "always allow" would remember of a stand-in's command — said by the stand-in (its
    "always": where the command runs, that machine keeps its own list), or None: no such yes."""
    say = spec.get("always")
    try:
        return (say(asked) or None) if callable(say) else None
    except Exception:  # noqa: BLE001
        return None


def _before(agent: _Agent, spec: dict[str, Any] | None, asked: dict[str, Any], rel: str | None) -> str | None:
    """The file as it is, for the panel's diff of an edit that replaces it whole: read here —
    or, the project being elsewhere, by the stand-in's own "before"."""
    if spec is None:
        return _read(agent, rel)
    read = spec.get("before")
    try:
        return read(asked) if callable(read) and rel is not None else None
    except Exception:  # noqa: BLE001 — unreachable now: the panel shows the new text alone
        return None


def _relative(agent: _Agent, path: str | None) -> str | None:
    """`path` (as Claude Code sees it) relative to the workspace; None: outside it."""
    if not path:
        return None
    w = agent.where
    if w.wsl:
        norm = posixpath.normpath(path)
        if norm == w.seen:
            return "."
        return norm[len(w.seen) + 1:] if norm.startswith(w.seen.rstrip("/") + "/") else None
    try:
        return Path(path).resolve().relative_to(w.folder).as_posix()
    except ValueError:
        return None


def _unc(distro: str, path: str) -> Path:
    """A path inside a WSL distro, as Windows opens it (\\\\wsl.localhost\\<distro>\\...)."""
    return Path(f"\\\\wsl.localhost\\{distro}" + path.replace("/", "\\"))


def _local(agent: _Agent, path: str) -> Path:
    """A path Claude Code gave, as the editor opens it (a WSL path through \\\\wsl.localhost)."""
    w = agent.where
    return _unc(w.distro, path) if w.wsl else Path(path)


def _project_name(path: str) -> str:
    """How Claude Code names a folder after a path: every character but an ASCII letter or
    digit becomes - (counted as JavaScript does: one outside the BMP is two)."""
    return "".join(c if c.isascii() and c.isalnum() else "-" * (1 + (ord(c) > 0xFFFF))
                   for c in path)


def _scratch(agent: _Agent) -> re.Pattern:
    """Claude Code's own scratch folder for this project: /tmp/claude-<uid>/<the path, with -
    for every other character>. Its notes and outputs, not the user's files."""
    project = re.escape(_project_name(agent.where.seen))
    return re.compile(rf"^/tmp/claude-\d+/{project}(/|$)")


def _in_scratch(agent: _Agent, path: str | None) -> bool:
    return bool(path) and _scratch(agent).match(posixpath.normpath(path.replace("\\", "/"))) is not None


def _read(agent: _Agent, rel: str | None) -> str | None:
    if rel is None:
        return None
    target = agent.where.folder / rel
    try:  # as the editor reads it (text_files.py): a Windows-1252 file has a diff too
        return decode_text(target.read_bytes())[0] if target.is_file() else ""
    except OSError:
        return None


def _result_text(content: Any) -> str:
    if isinstance(content, list):
        content = "\n".join(c.get("text", "") for c in content if isinstance(c, dict))
    text = str(content or "")
    return text if len(text) <= MAX_RESULT else text[:MAX_RESULT] + "\n…"


def _on_line(agent: _Agent, line: str) -> None:
    """One line Claude Code printed → what the screen shows."""
    try:
        e = json.loads(line)
    except json.JSONDecodeError:
        if line.strip():
            agent.emit({"kind": "log", "text": line.rstrip()})
        return
    _on_event(agent, e)


def _on_event(agent: _Agent, e: dict[str, Any]) -> None:
    """One of Claude Code's events (printed now, or a line of an earlier transcript). A
    subagent's tools come with parent_tool_use_id (the Agent call they belong to): the panel
    shows them inside that call, with what Claude Code says of the task's progress."""
    parent = e.get("parent_tool_use_id") or None
    subtype = e.get("subtype")
    match e.get("type"):
        case "system" if subtype == "init":
            agent.session_id = e.get("session_id")
            agent.emit({"kind": "session", "model": e.get("model")})
        case "system" if subtype == "thinking_tokens":
            agent.emit({"kind": "thinking", "tokens": e.get("estimated_tokens") or 0})
        case "system" if subtype == "task_started" and e.get("tool_use_id"):
            agent.emit({"kind": "task", "id": e["tool_use_id"], "description": e.get("description") or "",
                        "agent": e.get("subagent_type") or "", "background": bool(e.get("is_backgrounded"))})
        case "system" if subtype == "task_progress" and e.get("tool_use_id"):
            usage = e.get("usage") or {}
            agent.emit({"kind": "task_progress", "id": e["tool_use_id"], "description": e.get("description") or "",
                        "last": e.get("last_tool_name") or "", "tokens": usage.get("total_tokens") or 0,
                        "tools": usage.get("tool_uses") or 0})
        case "system" if subtype == "task_notification" and e.get("tool_use_id"):
            agent.emit({"kind": "task_done", "id": e["tool_use_id"], "status": e.get("status") or "",
                        "summary": _result_text(e.get("summary"))})
        case "system" if e.get("subtype") == "status":
            if e.get("status") == "compacting":
                agent.emit({"kind": "note", "text": t("agent.compacting")})
            mode = next((k for k, v in MODES.items() if v == e.get("permissionMode")), None)
            if mode and mode != agent.mode:
                agent.mode = mode
                agent.emit({"kind": "mode", "mode": mode})
        case "control_response":
            answer = e.get("response") or {}
            if answer.get("subtype") == "error":
                agent.emit({"kind": "log", "text": f"Claude Code: {answer.get('error')}"})
        case "stream_event":
            delta = (e.get("event") or {}).get("delta") or {}
            if delta.get("type") == "text_delta":
                agent.emit({"kind": "delta", "text": delta.get("text", "")})
        case "assistant":
            for block in e["message"]["content"]:
                if block.get("type") == "text" and block.get("text"):
                    agent.emit({"kind": "text", "text": block["text"]})
                elif block.get("type") == "tool_use":
                    agent.tools[block["id"]] = block["name"]
                    name, inp = block["name"], block.get("input") or {}
                    spec = _stand_in(name)
                    if spec is not None:  # on screen as the tool it replaces; "via": the one called
                        name, inp = _as_native(spec, name, inp)
                    target = inp.get("file_path") or ""
                    if spec is None and name in EDITS and PLAN.search(target):
                        agent.plan = target
                    agent.emit({"kind": "tool", "id": block["id"], "name": name, "input": inp,
                                "path": _project_path(target) if spec is not None else _relative(agent, target or None),
                                **({"via": block["name"]} if spec is not None else {}),
                                **({"parent": parent} if parent else {})})
        case "user":
            content = e["message"]["content"]
            for block in content if isinstance(content, list) else []:
                if isinstance(block, dict) and block.get("type") == "tool_result":
                    agent.emit({"kind": "tool_result", "id": block.get("tool_use_id"),
                                "text": _result_text(block.get("content")),
                                "error": bool(block.get("is_error")),
                                **({"parent": parent} if parent else {})})
        case "result":
            if agent.plan:
                with contextlib.suppress(OSError, UnicodeDecodeError):
                    agent.emit({"kind": "plan", "path": agent.plan,
                                "text": _local(agent, agent.plan).read_text(encoding="utf-8")})
            agent.plan = None
            agent.busy = False
            agent.quiet = time.monotonic()
            agent.emit({"kind": "done", "ok": not e.get("is_error"), "text": e.get("result", ""),
                        "turns": e.get("num_turns")})


def _pump(agent: _Agent, proc: subprocess.Popen) -> None:
    for line in proc.stdout:
        _on_line(agent, line)
    proc.wait()
    if agent.proc is proc:  # not one stopped or at rest: the next one may be working already
        agent.proc = None
        agent.busy = False
        agent.emit({"kind": "exit", "code": proc.returncode})


def _write(agent: _Agent, message: dict[str, Any]) -> bool:
    """One line to Claude Code's stdin; False: it is not running."""
    proc = agent.proc
    if proc is None or proc.poll() is not None:
        return False
    with agent.stdin:
        proc.stdin.write(json.dumps(message) + "\n")
        proc.stdin.flush()
    return True


def _control(agent: _Agent, request: dict[str, Any]) -> bool:
    """A change the running Claude Code takes at once (as the Agent SDK sends it)."""
    agent.requests += 1
    return _write(agent, {"type": "control_request", "request_id": f"ce-{agent.requests}",
                          "request": request})


def _set_mode(agent: _Agent, mode: str) -> None:
    agent.mode = mode
    _control(agent, {"subtype": "set_permission_mode", "mode": MODES[mode]})
    agent.emit({"kind": "mode", "mode": mode})


# --- the hook: files in the conversation's folder -------------------------------------

def _hook_command(agent: _Agent) -> str:
    """What Claude Code runs before each tool (it writes the hook scripts too)."""
    agent.spool.mkdir(parents=True, exist_ok=True)
    (agent.spool / "hook.sh").write_text(HOOK_SH, encoding="utf-8", newline="\n")
    (agent.spool / "hook.ps1").write_text(HOOK_PS1, encoding="utf-8")
    if agent.where.wsl:
        folder = _for_wsl(agent.spool)
        return f"sh '{folder}/hook.sh' '{folder}'"
    if os.name == "nt":
        return (f'powershell -NoProfile -ExecutionPolicy Bypass -File "{agent.spool}\\hook.ps1" '
                f'"{agent.spool}"')
    return f"sh '{agent.spool}/hook.sh' '{agent.spool}'"


def _watch(agent: _Agent) -> None:
    """Reads the hook's questions (<id>.req) and answers each one in its own thread."""
    while agent.watching:
        for req in sorted(agent.spool.glob("*.req")):
            work = req.with_suffix(".work")
            try:
                req.rename(work)
            except OSError:
                continue
            threading.Thread(target=_answer_hook, args=(agent, work), daemon=True).start()
        time.sleep(0.1)


def _answer_hook(agent: _Agent, work: Path) -> None:
    try:
        event = json.loads(work.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        event = {}
    answer = _decide(agent, event)
    tmp = work.with_suffix(".restmp")
    with contextlib.suppress(OSError):
        tmp.write_text(json.dumps(answer), encoding="utf-8")
        os.replace(tmp, work.with_suffix(".res"))
        work.unlink(missing_ok=True)


def _decision(allow: bool, reason: str) -> dict[str, Any]:
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                   "permissionDecision": "allow" if allow else "deny",
                                   "permissionDecisionReason": reason}}


def _auto(agent: _Agent, event: dict[str, Any], reason: str) -> dict[str, Any]:
    agent.emit({"kind": "auto", "id": event.get("tool_use_id"), "name": event.get("tool_name")})
    return _decision(True, reason)


def _roots(agent: _Agent) -> tuple[PurePath, ...]:
    w = agent.where
    return (PurePosixPath(w.seen),) if w.wsl else (w.folder,)


def command_free(command: str, root: Path) -> bool:
    """Whether `command`, in the project at `root`, runs without asking: it only reads, inside the
    project, or the user allowed it for good — the reading _decide does of a command Claude Code
    wants to run here, over the same list. For an editor whose assistants run on the company's
    server (the core's remote.py): its hands run such a command without asking, as here."""
    w = where(root)
    cwd, roots = (PurePosixPath(w.seen), (PurePosixPath(w.seen),)) if w.wsl else (w.folder, (w.folder,))
    return (read_only(command, cwd, roots, w.wsl)
            or allowed_for_good(command, load_settings().get("claudeAllow") or [], cwd, roots, w.wsl))


def command_always(command: str) -> str | None:
    """"Always allow" for `command`: its prefix joins the commands allowed for good (None: this
    one has none — a pipe, a program whose arguments can do anything)."""
    prefix = command_prefix(command)
    allowed = load_settings().get("claudeAllow") or []
    if prefix and prefix not in allowed:
        save_settings({"claudeAllow": [*allowed, prefix]})
    return prefix


def _decide(agent: _Agent, event: dict[str, Any]) -> dict[str, Any]:
    """Before each tool: goes ahead, is refused, or waits for the user's answer — what the
    plugins' tools are asked here (read_only, before, always), asked for the conversation's window."""
    with _in_window(agent):
        return _deciding(agent, event)


def _in_window(agent: _Agent):
    in_window = getattr(mcp, "in_window", None)  # a core from before the windows has one window only
    return in_window(agent.window) if in_window else contextlib.nullcontext()


def _deciding(agent: _Agent, event: dict[str, Any]) -> dict[str, Any]:
    tool, inp = event.get("tool_name", ""), event.get("tool_input") or {}
    spec = mcp.tool(tool)
    if spec is not None:
        reads = spec.get("read_only")
        if reads is True or (callable(reads) and reads(inp)):
            return _auto(agent, event, "a plugin's tool that only reads")
    # A tool that stands in for one of Claude Code's own (a hosted editor's, the project on the
    # person's machine): read from here on as the tool it replaces — the modes hold for it, the
    # panel shows it as that tool. What goes ahead without asking isn't decided here: nothing here
    # knows that machine's folders, and there, nothing changes or runs but by the person's yes (the
    # core's remote.py). A command goes ahead when that machine says so (the stand-in's read_only,
    # above) — never by this machine's reading of it, nor by its list of commands allowed for good.
    stand, via, asked = (spec if spec is not None and isinstance(spec.get("native"), str) else None), tool, inp
    if stand is not None:
        tool, inp = _as_native(stand, tool, inp)
    path = inp.get("file_path") or inp.get("notebook_path") or inp.get("path")
    rel = (_project_path(path) if stand is not None else _relative(agent, path)) if path else None
    if stand is None and tool in EDITS and path and PLAN.search(path):
        return _decision(True, "the plan (plan mode)")
    if stand is None and (tool in EDITS or tool in READ_ONLY) and _in_scratch(agent, path):
        return _decision(True, "Claude Code's own scratch folder")
    if stand is None and tool in READ_ONLY and (not path or rel is not None):
        return _decision(True, "reading inside the workspace")
    if tool in EDITS and rel is not None and agent.mode == "plan":
        return _decision(False, "plan mode: nothing changes until the user approves the plan "
                                "— write the plan and stop")
    if tool in EDITS and rel is not None and agent.mode == "edits":
        return _auto(agent, event, "the user lets it edit automatically")
    command = inp.get("command", "")
    cwd, roots, posix = PurePosixPath(agent.where.seen), _roots(agent), agent.where.wsl
    if not posix:
        cwd = agent.where.folder
    here = stand is None  # the command runs on this machine: its folders are the ones known here
    if tool == "Bash" and here and read_only(command, cwd, roots, posix):
        return _auto(agent, event, "it only reads, inside the workspace")
    if tool == "Bash" and here and allowed_for_good(command, load_settings().get("claudeAllow") or [],
                                                    cwd, roots, posix):
        return _auto(agent, event, "the user allowed this command for good")
    rid = event.get("tool_use_id") or secrets.token_hex(6)
    fut: concurrent.futures.Future = concurrent.futures.Future()
    agent.pending[rid] = fut
    if not here:
        far = [path] if path and rel is None else []
    else:
        far = ([posixpath.normpath(path) if posix else str(Path(path).resolve())] if path and rel is None
               else outside(command, cwd, roots, posix) if tool == "Bash" else [])
    agent.emit({"kind": "approval", "id": rid, "name": tool, "input": inp, "path": rel,
                "before": _before(agent, stand, asked, rel) if tool in EDITS else None,
                "prefix": None if tool != "Bash" else command_prefix(command) if here else _always(stand, asked),
                "outside": far,
                # the call as it was made: the person's machine lets through what it saw allowed
                **({"via": via, "asked": asked} if stand is not None else {})})
    allow, reason = fut.result()
    return _decision(allow, reason)


# --- starting and stopping -----------------------------------------------------------

def _start(agent: _Agent) -> None:
    if not claude_path(agent.where):
        raise http_error(424, "agent.noClaude")
    settings = {"hooks": {"PreToolUse": [{"matcher": "*", "hooks": [
        {"type": "command", "command": _hook_command(agent), "timeout": 3600}]}]}}
    instead = stand_ins() if agent.base else {}  # the project is on the person's machine (a hosted editor)
    args = ["-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
            "--include-partial-messages", "--permission-mode", MODES[agent.mode],
            "--settings", json.dumps(settings),
            "--append-system-prompt", guide(agent.where) + (stand_in_guide(instead) if instead else "")]
    if instead:  # none of its own tools: nothing of the project is read or run where it runs
        args += ["--tools", ""]
    import plugins
    if agent.base and mcp.available():  # the plugins' tools (routers/mcp.py)
        server = {"type": "http", "url": f"{agent.base}{mcp.PATH}",
                  # who is calling, for the company's vault's history (the core's routers/mcp.py)
                  "headers": {"Authorization": f"Bearer {mcp.TOKEN}",
                              getattr(mcp, "ASSISTANT", "x-fluxa-assistant"): "claude-code",
                              # and in which of the person's windows: its tools act on that one's project
                              **({mcp.WINDOW: agent.window} if agent.window and hasattr(mcp, "WINDOW") else {})}}
        args += ["--mcp-config", json.dumps({"mcpServers": {mcp.NAME: server}})]
    for folder in plugins.claude_plugins():  # the plugins' skills, for this conversation only
        if seen := seen_path(agent.where, folder):  # a folder the distro can't reach stays out
            args += ["--plugin-dir", seen]
    if agent.model:
        args += ["--model", agent.model]
    if agent.effort:
        args += ["--effort", agent.effort]
    if agent.session_id:
        args += ["--resume", agent.session_id]
    agent.restart = False
    agent.rests, agent.quiet = bool(instead), time.monotonic()
    if agent.rests:
        _resting()
    if not agent.watching:
        agent.watching = True
        threading.Thread(target=_watch, args=(agent,), daemon=True).start()
    extra = {"start_new_session": True} if os.name != "nt" else {}
    agent.proc = subprocess.Popen(**_process(agent.where, args, _hook_env(agent)), stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                  encoding="utf-8", bufsize=1, **extra)
    threading.Thread(target=_pump, args=(agent, agent.proc), daemon=True).start()


def _hook_env(agent: _Agent) -> dict[str, str]:
    """Where the machine's hook checks a message (the core's routers/mcp.py: hook_env) — for a
    company that gives Claude Code a UserPromptSubmit hook of its own. Not into WSL: the
    distro doesn't reach the editor's 127.0.0.1 (the same reason the PreToolUse hook talks
    through files)."""
    hook_env = getattr(mcp, "hook_env", None)
    found = hook_env(agent.base) if callable(hook_env) and not agent.where.wsl else {}
    return {**found, "FLUXA_ASSISTANT": "claude-code"} if found else {}


def held(text: str, selection: str | None, assistant: str) -> None:
    """The company's check of a message before the assistant gets it (the core's
    vault.check_prompt): a 403 saying which rules it breaks — the text stays with the person.
    An editor from before the check, or with no vault, lets everything through."""
    try:
        import vault
    except ImportError:
        return
    check = getattr(vault, "check_prompt", None)
    if not callable(check):
        return
    found = check("\n".join(part for part in (text, selection) if part), assistant, "panel")
    if found:
        raise HTTPException(403, vault.prompt_refusal(found))


def _kill(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            proc.terminate()
        else:
            os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(timeout=5)
    except (ProcessLookupError, subprocess.TimeoutExpired, OSError):
        proc.kill()


def _stop(agent: _Agent) -> None:
    for fut in agent.pending.values():
        if not fut.done():
            fut.set_result((False, "the user stopped the assistant"))
    agent.pending.clear()
    proc, agent.proc = agent.proc, None
    if proc:
        _kill(proc)
    agent.busy = False


def _drop(agent: _Agent) -> None:
    """The conversation is over: its process and its hook folder go too."""
    _stop(agent)
    agent.watching = False
    shutil.rmtree(agent.spool, ignore_errors=True)


def _rest(agent: _Agent) -> bool:
    """A conversation that has waited IDLE seconds for a message: its process ends (the docstring).
    Never one at work, nor one waiting for the user's answer, nor one whose session Claude Code
    hasn't said yet (without it, the next message would start another conversation)."""
    with agent.life:
        proc = agent.proc
        if (not agent.rests or IDLE <= 0 or proc is None or proc.poll() is not None or agent.busy
                or agent.pending or not agent.session_id or time.monotonic() - agent.quiet < IDLE):
            return False
        agent.proc = None  # first: its end says nothing on screen — the conversation goes on
        _kill(proc)
    return True


_rester: threading.Thread | None = None
_rester_lock = threading.Lock()
_rester_wake = threading.Event()


def _resting() -> None:
    """Starts, once, what looks for conversations at rest — and, a process started, has it look
    again at IDLE's pace."""
    global _rester
    with _rester_lock:
        if _rester is None or not _rester.is_alive():
            _rester = threading.Thread(target=_rest_all, daemon=True)
            _rester.start()
    _rester_wake.set()


def _rest_all() -> None:
    while True:
        _rester_wake.wait(min(30.0, max(0.1, IDLE / 4)) if IDLE > 0 else 30.0)
        _rester_wake.clear()
        for agent in list(AGENTS.values()):
            try:
                _rest(agent)
            except Exception:  # noqa: BLE001 — one that couldn't end doesn't keep the others from it
                pass


def stop_all() -> None:
    for agent in list(AGENTS.values()):
        _drop(agent)
    AGENTS.clear()
    login_cancel()  # a sign-in left halfway, too


def _make_room(window: str) -> None:
    """Before a new conversation in `window`: the one before there ends — and, past WINDOWS kept
    at once, the one used least recently (a window closed leaves its own behind)."""
    for agent in [a for a in list(AGENTS.values()) if a.window == window]:
        _drop(agent)
        AGENTS.pop(agent.id, None)
    while len(AGENTS) >= WINDOWS:
        oldest = min(list(AGENTS.values()), key=lambda a: a.used)
        _drop(oldest)
        AGENTS.pop(oldest.id, None)
    login_cancel()  # a sign-in left halfway, too


def _window_of(request: Request) -> str:
    """The person's window a call comes from (the docstring) — "": the editor's only one."""
    name = getattr(mcp, "WINDOW", None)
    return request.headers.get(name, "")[:64] if name else ""


def _get(agent_id: str) -> _Agent:
    agent = AGENTS.get(agent_id)
    if not agent:
        raise http_error(404, "agent.lostConversation")
    agent.used = time.monotonic()
    return agent


# --- earlier conversations: Claude Code's own transcripts -----------------------------
# Claude Code keeps each conversation in <its folder>/projects/<_project_name(cwd)>/<session
# id>.jsonl, one JSON object a line: the user's messages, each block of the answers (as
# stream-json prints them), the tools' results, and its own bookkeeping.

SESSION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,80}$")
LONG_NAME = 200  # Claude Code cuts a longer folder name here and adds a hash
MAX_REPLAY = 800  # events of an earlier conversation put on screen: its end
PROMPT_LINE = re.compile(rb'"type": ?"user"|"queued_command"')  # a line worth parsing for the list
INJECTED = re.compile(r"<(ide_[a-z_]+|system-reminder)>.*?</\1>", re.S)
OPENED = re.compile(r"<ide_opened_file>The user (?:has|opened the file) (.+?) "
                    r"(?:open in the editor|in the IDE)", re.S)
SELECTED = re.compile(r"^(.*) \(lines (\d+)-(\d+) selected\)$", re.S)
NOISE = re.compile(r"^<(task-notification|agent-message|local-command-[a-z]+|bash-[a-z]+)\b")
COMMAND = re.compile(r"<command-name>/?([^<]*)</command-name>")
COMMAND_ARGS = re.compile(r"<command-args>(.*?)</command-args>", re.S)
INTERRUPTED = "[Request interrupted by user"
_WSL_HOMES: dict[str, tuple[str, str]] = {}  # distro → ($HOME, $CLAUDE_CONFIG_DIR)
_SUMMARIES: dict[Path, tuple[tuple[int, int], dict[str, Any] | None]] = {}  # by (mtime, size)
_PROMPTS: dict[Path, tuple[tuple[int, int], list[str]]] = {}  # what the user wrote, the same way


def _wsl_home(distro: str) -> tuple[str, str] | None:
    """The distro user's $HOME and $CLAUDE_CONFIG_DIR, as a login shell has them (asked once)."""
    if distro not in _WSL_HOMES:
        try:
            done = subprocess.run(["wsl.exe", "-d", distro, "--exec", "bash", "-lc",
                                   'printf "%s\\n%s" "$HOME" "$CLAUDE_CONFIG_DIR"'],
                                  capture_output=True, encoding="utf-8", errors="replace",
                                  timeout=30, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
        except (OSError, subprocess.TimeoutExpired):
            return None
        lines = done.stdout.split("\n")  # the last two: what a profile prints comes before
        if len(lines) < 2 or not lines[-2].startswith("/"):
            return None
        _WSL_HOMES[distro] = (lines[-2].strip(), lines[-1].strip())
    return _WSL_HOMES[distro]


def _claude_home(w: Where) -> Path | None:
    """Claude Code's own folder ($CLAUDE_CONFIG_DIR, else ~/.claude) where it runs, as the
    editor reads it: for a WSL folder, the distro user's, through \\\\wsl.localhost."""
    configured = _settings_env().get("CLAUDE_CONFIG_DIR")
    if not w.wsl:
        folder = configured or os.environ.get("CLAUDE_CONFIG_DIR")
        return Path(folder).expanduser() if folder else USER_CLAUDE
    found = _wsl_home(w.distro)
    if found is None:
        return None
    home, own = found
    folder = configured or own or f"{home}/.claude"
    if folder == "~" or folder.startswith("~/"):
        folder = home + folder[1:]
    return _unc(w.distro, posixpath.normpath(folder))


def _long(path: Path) -> Path:
    """On Windows, the path in its long form (\\\\?\\…): Claude Code cuts a project's folder name
    at 200 characters, and with .claude\\projects before it and the transcript's name after it the
    path passes the 260 that Windows' plain paths reach. Elsewhere, the path."""
    if os.name != "nt":
        return path
    text = os.path.abspath(str(path))
    if text.startswith("\\\\?\\"):
        return Path(text)
    if text.startswith("\\\\"):  # \\wsl.localhost\…
        return Path("\\\\?\\UNC\\" + text[2:])
    return Path("\\\\?\\" + text)


def _projects(w: Where) -> list[tuple[Path, bool]]:
    """The folders with the workspace's transcripts; True: a long name, cut — a transcript
    there may be another workspace's."""
    home = _claude_home(w)
    if home is None:
        return []
    base, name = _long(home / "projects"), _project_name(w.seen)
    found = [(base / name, False)]
    if len(name) > LONG_NAME:
        with contextlib.suppress(OSError):
            found += [(p, True) for p in base.glob(f"{name[:LONG_NAME]}-*") if p.is_dir()]
    return found


def _content(e: dict[str, Any]) -> Any:
    message = e.get("message")
    return message.get("content") if isinstance(message, dict) else None


def _said(e: dict[str, Any]) -> dict[str, Any] | None:
    """What the user wrote, in a transcript line: the text (without the context the editor or
    an IDE put around it; a command as /name args), the file open then, the images. None for
    the rest: tool results, Claude Code's own notes and reminders, a sub-agent's turns."""
    if e.get("isSidechain") or e.get("isMeta") or e.get("isCompactSummary") \
            or e.get("isVisibleInTranscriptOnly"):
        return None
    origin = e.get("origin")
    if e.get("type") == "user":
        content = _content(e)
    elif e.get("type") == "attachment" and isinstance(queued := e.get("attachment"), dict) \
            and queued.get("type") == "queued_command":
        origin = queued.get("origin")  # written while it worked: taken in mid-turn
        content = queued.get("prompt")
    else:
        return None
    if e.get("promptSource") == "system" or (
            isinstance(origin, dict) and origin.get("kind") not in (None, "human")):
        return None
    blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content
    texts, images, file = [], 0, None
    for block in blocks if isinstance(blocks, list) else []:
        kind = block.get("type") if isinstance(block, dict) else None
        if kind == "tool_result":
            return None
        if kind == "image":
            images += 1
        elif kind == "text":
            text = str(block.get("text") or "")
            if opened := OPENED.search(text):
                lines = SELECTED.match(opened[1])
                file = f"{lines[1]}:{lines[2]}-{lines[3]}" if lines else opened[1]
            if text := INJECTED.sub("", text).strip():
                texts.append(text)
    text = "\n\n".join(texts)
    if NOISE.match(text) or text.startswith(INTERRUPTED):
        return None
    if command := COMMAND.search(text):
        args = COMMAND_ARGS.search(text)
        text = f"/{command[1].strip().lstrip('/')} {args[1].strip() if args else ''}".strip()
    if not text and not images:
        return None
    return {"text": text, "file": file, "images": images}


def _cut(text: str, size: int) -> str:
    return text if len(text) <= size else text[:size - 1].rstrip() + "…"


def _said_lines(path: Path):
    """(line, what the user wrote) for each of the user's messages in a transcript: only the
    lines that can be theirs are parsed."""
    with path.open("rb") as f:
        for line in f:
            if not PROMPT_LINE.search(line) or b'"tool_result"' in line:
                continue
            try:
                e = json.loads(line)
            except ValueError:
                continue
            said = _said(e) if isinstance(e, dict) else None
            if said is not None:
                yield e, said


def _summary(path: Path) -> dict[str, Any] | None:
    """A transcript in the list: its first message (the title), how many the user wrote, when
    it changed. None: the user wrote nothing there (empty, broken, only a sub-agent's). Read
    again only when the file changes."""
    try:
        st = path.stat()
    except OSError:
        return None
    key = (st.st_mtime_ns, st.st_size)
    if (cached := _SUMMARIES.get(path)) and cached[0] == key:
        return cached[1]
    title = command = cwd = None
    turns = 0
    try:
        for e, said in _said_lines(path):
            turns += 1
            cwd = cwd or e.get("cwd")
            text = " ".join(said["text"].split()) or "(imagem)"
            if text.startswith("/") and " " not in text:
                command = command or text  # /clear, /context…: the title only if nothing else
            elif title is None:
                title = text
    except OSError:
        return None
    summary = {"id": path.stem, "title": _cut(title or command or "", 120), "cwd": cwd,
               "updated": st.st_mtime, "messages": turns} if turns else None
    _SUMMARIES[path] = (key, summary)
    return summary


def _sessions(w: Where, limit: int = 50) -> list[dict[str, Any]]:
    """The workspace's earlier conversations, the latest first."""
    found = []
    for folder, cut in _projects(w):
        with contextlib.suppress(OSError):
            for f in folder.glob("*.jsonl"):
                with contextlib.suppress(OSError):
                    found.append((f.stat().st_mtime, f, cut))
    listed = []
    for _, f, cut in sorted(found, key=lambda x: x[0], reverse=True):
        s = _summary(f)
        if s and not (cut and s["cwd"] != w.seen):
            listed.append({k: s[k] for k in ("id", "title", "updated", "messages")})
            if len(listed) >= limit:
                break
    return listed


def _prompts_in(path: Path) -> list[str]:
    """What the user wrote in a transcript, in order (read again only when it changes)."""
    try:
        st = path.stat()
        key = (st.st_mtime_ns, st.st_size)
        if (cached := _PROMPTS.get(path)) and cached[0] == key:
            return cached[1]
        said = [s["text"] for _, s in _said_lines(path) if s["text"]]
    except OSError:
        return []
    _PROMPTS[path] = (key, said)
    return said


def _fold(text: str) -> tuple[str, list[int]]:
    """For a search: the text without case or accents (revisao finds revisão), and where each
    of its characters came from."""
    out, at = [], []
    for i, ch in enumerate(text):
        for c in unicodedata.normalize("NFD", ch.casefold()):
            if not unicodedata.combining(c):
                out.append(c)
                at.append(i)
    return "".join(out), at


def _transcript(w: Where, session: str) -> Path:
    if SESSION.match(session):
        for folder, _ in _projects(w):
            if (path := folder / f"{session}.jsonl").is_file():
                return path
    raise http_error(404, "agent.notInFolder")


def _interrupted(e: dict[str, Any]) -> bool:
    content = _content(e)
    blocks = content if isinstance(content, list) else [{"text": content}]
    return any(isinstance(b, dict) and str(b.get("text") or "").startswith(INTERRUPTED)
               for b in blocks)


def _replay(agent: _Agent, path: Path) -> None:
    """An earlier conversation on screen, from its transcript: the events a live one shows
    (the same conversion), in one "history" event. Its tools show done, with their results —
    nothing waits for an answer (the questions went through the hook, not the transcript)."""
    seen = _Agent(id=agent.id, where=agent.where, spool=agent.spool)
    try:
        with path.open("rb") as f:
            for line in f:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(e, dict) or e.get("isSidechain"):
                    continue
                kind = e.get("type")
                if (said := _said(e)) is not None:
                    seen.emit({"kind": "user", **said})
                elif kind == "assistant" and e.get("isApiErrorMessage"):
                    seen.emit({"kind": "done", "ok": False, "text": _result_text(_content(e))})
                elif kind in ("assistant", "user"):
                    with contextlib.suppress(KeyError, TypeError, AttributeError, OSError):
                        _on_event(seen, e)  # the answers, the tools, their results
                    if kind == "user" and not e.get("isMeta") and _interrupted(e):
                        seen.emit({"kind": "stopped"})
                elif kind == "system" and e.get("subtype") == "compact_boundary":
                    seen.emit({"kind": "note", "text": t("agent.compactedHere")})
    except OSError as exc:
        raise http_error(404, "agent.unreadable") from exc
    events = seen.events
    if len(events) > MAX_REPLAY:  # its end, from a message of the user's
        start = len(events) - MAX_REPLAY
        cut = next((i for i in range(start, len(events)) if events[i]["kind"] == "user"), start)
        hidden = sum(e["kind"] == "user" for e in events[:cut])
        count = ("" if not hidden else " (1 mensagem sua)" if hidden == 1
                 else f" ({hidden} mensagens suas)")
        note = (f"O começo da conversa ficou fora da tela{count} — o Claude Code continua "
                "lembrando dele.")
        events = [{"kind": "note", "text": note}, *events[cut:]]
    agent.emit({"kind": "history", "events": events})


# --- API ---------------------------------------------------------------------------

Mode = Literal["ask", "edits", "plan"]
Effort = Literal["", "low", "medium", "high", "xhigh", "max"]


class StartBody(BaseModel):
    model: str | None = None  # None: Claude Code's own default for the user's plan
    effort: Effort | None = None
    mode: Mode = "ask"
    resume: str | None = None  # an earlier conversation (its session id): it goes on from there


@router.get("/available")
def available() -> dict[str, Any]:
    w = where(_workspace_root())
    path = claude_path(w)
    return {"claude": path is not None, "path": path, "wsl": w.distro,
            "version": _version(w, path) if path else None,
            "auth": auth_status(w) if path else None}


@router.get("/sessions")
def sessions(limit: int = 50) -> dict[str, Any]:
    """Claude Code's earlier conversations in the workspace, the latest first."""
    return {"sessions": _sessions(where(_workspace_root()), max(1, min(limit, 500)))}


@router.get("/sessions/search")
def search_sessions(q: str, limit: int = 60) -> dict[str, Any]:
    """The user's messages with `q` in the workspace's earlier conversations: the latest
    conversations first, each one's in order. The whole message comes (to copy it) and where
    `q` is in it."""
    needle = _fold(q.strip())[0]
    if len(needle) < 2:
        return {"hits": []}
    w = where(_workspace_root())
    hits: list[dict[str, Any]] = []
    for s in _sessions(w, 500):
        for text in _prompts_in(_transcript(w, s["id"])):
            folded, at = _fold(text)
            if (i := folded.find(needle)) < 0:
                continue
            hits.append({"session": s["id"], "title": s["title"], "updated": s["updated"],
                         "text": text, "match": [at[i], at[i + len(needle) - 1] + 1]})
            if len(hits) >= max(1, min(limit, 200)):
                return {"hits": hits}
    return {"hits": hits}


def _base(request: Request) -> str | None:
    """The editor as Claude Code reaches it: this machine, the port it answers on."""
    server = request.scope.get("server")
    return f"http://127.0.0.1:{server[1]}" if server and server[1] else None


@router.post("/start")
def start(body: StartBody, request: Request) -> dict[str, str]:
    """A new conversation (the one before in this window ends: one assistant at a time, per
    window) — or an earlier one: its messages back on screen, and the next one `--resume`s it."""
    w = where(_workspace_root())
    transcript = _transcript(w, body.resume) if body.resume else None
    window = _window_of(request)
    _make_room(window)
    agent_id = secrets.token_hex(8)
    agent = _Agent(id=agent_id, where=w, spool=SPOOL / agent_id, model=body.model or None,
                   effort=body.effort or None, mode=body.mode, session_id=body.resume or None,
                   base=_base(request), window=window, used=time.monotonic())
    if transcript:
        _replay(agent, transcript)
    AGENTS[agent.id] = agent
    return {"id": agent.id}


class Picture(BaseModel):
    media_type: str
    data: str  # base64


class Selection(BaseModel):
    start: int  # lines, from 1
    end: int
    text: str


class SendBody(BaseModel):
    text: str
    file: str | None = None  # open in the editor (workspace-relative)
    selection: Selection | None = None
    images: list[Picture] = []


def content(body: SendBody) -> str | list[dict[str, Any]]:
    """The message as Claude Code gets it. What is open in the editor goes first, as VS
    Code sends it; a command (/name …) goes alone — Claude Code expands it."""
    if body.text.startswith("/") or not (body.file or body.images):
        return body.text
    blocks: list[dict[str, Any]] = []
    if body.file:
        s = body.selection
        at = f"{body.file} (lines {s.start}-{s.end} selected)" if s else body.file
        text = (f"<ide_opened_file>The user has {at} open in the editor. It may or may not "
                "be related to the request.</ide_opened_file>")
        if s:
            text += f"\n<ide_selection>{s.text}</ide_selection>"
        blocks.append({"type": "text", "text": text})
    blocks += [{"type": "image", "source": {"type": "base64", "media_type": p.media_type,
                                            "data": p.data}} for p in body.images]
    blocks.append({"type": "text", "text": body.text})
    return blocks


@router.post("/{agent_id}/send")
def send(agent_id: str, body: SendBody) -> dict[str, bool]:
    agent = _get(agent_id)
    if agent.busy:
        raise http_error(409, "agent.busy")
    if any(p.media_type not in IMAGES for p in body.images):
        raise http_error(400, "agent.imageTypes")
    s = body.selection
    held(body.text, s and s.text, "claude-code")
    agent.emit({"kind": "user", "text": body.text, "images": len(body.images),
                "file": body.file and (f"{body.file}:{s.start}-{s.end}" if s else body.file)})
    with agent.life:  # not while a rest ends its process: the message would go with it
        if agent.restart and agent.proc is not None:
            _stop(agent)  # between turns: --resume picks the conversation up with the new flags
        if agent.proc is None or agent.proc.poll() is not None:
            _start(agent)  # the first message, or one after a rest: --resume, from where it was
        agent.busy = True
        _write(agent, {"type": "user", "message": {"role": "user", "content": content(body)}})
    return {"ok": True}


class SettingsBody(BaseModel):
    mode: Mode | None = None
    model: str | None = None  # "" = the default
    effort: Effort | None = None


@router.post("/{agent_id}/settings")
def settings(agent_id: str, body: SettingsBody) -> dict[str, bool]:
    """Mode, model or effort, for the rest of this conversation."""
    agent = _get(agent_id)
    if body.mode is not None and body.mode != agent.mode:
        _set_mode(agent, body.mode)
    if body.model is not None and (body.model or None) != agent.model:
        agent.model = body.model or None
        # back to the default: only a new process knows it
        if not agent.model or not _control(agent, {"subtype": "set_model",
                                                   "model": agent.model}):
            agent.restart = True
        agent.emit({"kind": "note", "text": t("agent.model", model=agent.model or t("agent.default"))})
    if body.effort is not None and (body.effort or None) != agent.effort:
        agent.effort = body.effort or None
        agent.restart = True
        agent.emit({"kind": "note", "text": t("agent.effort", effort=agent.effort or t("agent.default"))})
    return {"ok": True}


@router.post("/{agent_id}/stop")
def stop(agent_id: str) -> dict[str, bool]:
    """Stops what it is doing; the next message resumes the same conversation."""
    agent = _get(agent_id)
    _stop(agent)
    agent.emit({"kind": "stopped"})
    return {"ok": True}


@router.get("/{agent_id}/events")
async def events(agent_id: str, after: int = 0) -> StreamingResponse:
    """Server-sent events from index `after` on (a reconnect replays what it missed)."""
    import asyncio

    agent = _get(agent_id)

    async def stream():
        i = after
        while AGENTS.get(agent_id) is agent:
            agent.used = time.monotonic()  # a panel listening: its window is open
            while i < len(agent.events):
                yield f"data: {json.dumps({'i': i, **agent.events[i]})}\n\n"
                i += 1
            await asyncio.sleep(0.1)

    return StreamingResponse(stream(), media_type="text/event-stream")


class ApproveBody(BaseModel):
    id: str
    allow: bool
    reason: str = ""
    all_edits: bool = False  # and every edit after it: the mode becomes "edit automatically"
    always: bool = False  # a command: its prefix runs without asking from now on


@router.post("/{agent_id}/approve")
def approve(agent_id: str, body: ApproveBody) -> dict[str, bool]:
    agent = _get(agent_id)
    fut = agent.pending.pop(body.id, None)
    if fut is None or fut.done():
        raise http_error(404, "agent.nothingWaiting")
    if body.allow and body.all_edits and agent.mode == "ask":
        _set_mode(agent, "edits")
    if body.allow and body.always:
        asked = next((e for e in reversed(agent.events)
                      if e["kind"] == "approval" and e["id"] == body.id), None)
        if not (asked or {}).get("via"):  # a stand-in's command: kept where it runs, by that machine
            command_always(((asked or {}).get("input") or {}).get("command", ""))
    reason = body.reason or ("the user allowed it in the editor" if body.allow
                             else "the user said no in the editor")
    fut.set_result((body.allow, reason))
    agent.emit({"kind": "decided", "id": body.id, "allow": body.allow})
    return {"ok": True}


# --- prompts: Claude Code's commands and skills ----------------------------------------

def prompts(workspace: Path) -> list[dict[str, Any]]:
    """What / offers: the workspace's commands and skills, the user's — of the Claude Code
    that runs here (a WSL folder's: the distro's) — then Claude Code's own that make sense
    here. A name found twice: the first wins, as in Claude Code."""
    found: dict[str, dict[str, Any]] = {}
    mine = _claude_home(where(workspace))
    for base, source in ((workspace / ".claude", "workspace"), (mine, "user")):
        if base is None:
            continue
        def shown(p: Path, source: str = source) -> str | None:
            return p.relative_to(workspace).as_posix() if source == "workspace" else None
        files = [(f, f.stem) for f in sorted((base / "commands").rglob("*.md"))]
        files += [(f, f.parent.name) for f in sorted((base / "skills").glob("*/SKILL.md"))]
        for f, name in files:
            p = _prompt(f, name, source, shown(f))
            if p and p["name"] not in found:
                found[p["name"]] = p
    for b in BUILT_IN:
        found.setdefault(b["name"], {"hint": "", "source": "claude", "path": None, "lang": "",
                                     "description": t(f"agent.builtin.{b['name']}"), **b})
    # the plugins' commands and skills: /<plugin>:<name>, as Claude Code names them
    import plugins as plugin_host  # here, as the other uses in this module: plugins imports routers
    for plugin, folder in plugin_host.claude_plugin_sources():
        try:
            prefix = str(json.loads((folder / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8")).get("name") or plugin.id)
        except (OSError, ValueError):
            prefix = plugin.id
        files = [(f, f.stem) for f in sorted((folder / "commands").rglob("*.md"))]
        files += [(f, f.parent.name) for f in sorted((folder / "skills").glob("*/SKILL.md"))]
        for f, name in files:
            p = _prompt(f, name, "plugin", None)
            if not p:
                continue
            p["name"] = f"{prefix}:{name}"  # the folder names it, whatever the front matter says
            if p["name"] not in found:
                found[p["name"]] = {**p, "plugin": plugin.id, "pluginName": plugin.manifest.get("name") or plugin.id}
    return list(found.values())


@router.get("/prompts")
def list_prompts() -> dict[str, Any]:
    return {"prompts": prompts(_workspace_root())}


class PromptBody(BaseModel):
    name: str


@router.post("/prompts")
def new_prompt(body: PromptBody) -> dict[str, str]:
    """A new prompt: .claude/commands/<name>.md, to be written in the editor."""
    name = body.name.strip().lower().removeprefix("/")
    if not PROMPT_NAME.match(name):
        raise http_error(400, "agent.promptName")
    workspace = _workspace_root()
    path = workspace / ".claude" / "commands" / f"{name}.md"
    if path.exists():
        raise http_error(409, "agent.promptExists", name=name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(NEW_PROMPT[language()].format(name=name), encoding="utf-8")
    return {"path": path.relative_to(workspace).as_posix()}


@router.post("/prompts/starters")
def starter_prompts() -> dict[str, list[str]]:
    """Example prompts, as files the user can change (one already there stays)."""
    folder = _workspace_root() / ".claude" / "commands"
    folder.mkdir(parents=True, exist_ok=True)
    written = []
    for name, text in STARTERS[language()].items():
        path = folder / f"{name}.md"
        if not path.exists():
            path.write_text(text, encoding="utf-8")
            written.append(name)
    return {"written": written}


# --- skills from a .skill file: the zip Claude makes, a folder with its SKILL.md ----------

def read_skill(data: bytes) -> tuple[str, str, dict[str, bytes]]:
    """(name, description, {path inside the skill's folder: bytes}) of a .skill (prompt_files.py)."""
    try:
        return prompt_files.read_skill(data)
    except prompt_files.SkillError as e:
        raise http_error(400, f"agent.{e.code}", **e.params) from None


def _skill_folders(workspace: Path) -> dict[str, Path | None]:
    """Where a skill goes: the user's — Claude Code's own folder where it runs for this
    workspace (a WSL folder: the distro's) — or this project's only."""
    home = _claude_home(where(workspace))
    return {"user": home / "skills" if home else None, "workspace": workspace / ".claude" / "skills"}


async def _skill_data(request: Request, path: str | None) -> bytes:
    """The .skill: a file in the workspace (`path`), else the request's body (one picked
    on the computer)."""
    if not path:
        return await request.body()
    file = _resolve_within_root(path)
    if not file.is_file():
        raise http_error(404, "fs.notFound")
    if file.stat().st_size > SKILL_LIMIT:
        raise http_error(400, "agent.skillTooBig")
    return file.read_bytes()


@router.post("/skills/inspect")
async def inspect_skill(request: Request, path: str | None = None) -> dict[str, Any]:
    """What the .skill is, and where it's installed already."""
    name, description, _ = read_skill(await _skill_data(request, path))
    folders = _skill_folders(_workspace_root())
    return {"name": name, "description": _gist(description),
            "installed": {k: bool(f and (f / name / "SKILL.md").is_file()) for k, f in folders.items()}}


@router.post("/skills/install")
async def install_skill(request: Request, scope: Literal["user", "workspace"], path: str | None = None,
                        replace: bool = False) -> dict[str, Any]:
    """Unpacks the .skill into skills/<name>/ — the user's or the project's. Claude Code reads
    skills when a conversation starts: the new ones see it."""
    name, _, files = read_skill(await _skill_data(request, path))
    base = _skill_folders(_workspace_root())[scope]
    if base is None:
        raise http_error(400, "agent.skillNoHome")
    target = base / name
    if target.exists() and not replace:
        raise http_error(409, "agent.skillExists", name=name)
    staging = base / f".{name}.novo"
    shutil.rmtree(staging, ignore_errors=True)
    for rel, data in files.items():
        out = staging / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(data)
    shutil.rmtree(target, ignore_errors=True)
    staging.rename(target)
    return {"name": name, "scope": scope}


@router.post("/instructions")
def instructions() -> dict[str, str]:
    """The workspace's CLAUDE.md (created on first use), to open in the editor."""
    path = _workspace_root() / "CLAUDE.md"
    if not path.exists():
        path.write_text(INSTRUCTIONS[language()], encoding="utf-8")
    return {"path": "CLAUDE.md"}


# --- signing in: Claude Code's own login, from the panel -------------------------------

TERMINAL = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[0-9;?]*[A-Za-z]")  # links, colors
LINK = re.compile(r"https://\S+")


class _Login(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    proc: subprocess.Popen
    where: Where
    output: str = ""


LOGIN: dict[str, _Login] = {}  # the one sign-in in progress


def auth_status(w: Where) -> dict[str, Any]:
    """Who Claude Code is signed in as (`claude auth status`): the account and the plan."""
    done = _run(w, ["auth", "status", "--json"])
    try:
        data = json.loads(done.stdout) if done else None
    except json.JSONDecodeError:
        data = None
    if not isinstance(data, dict):
        return {"loggedIn": None}  # unknown: the conversation will tell
    return {"loggedIn": bool(data.get("loggedIn")), "email": data.get("email"),
            "plan": data.get("subscriptionType"), "method": data.get("authMethod")}


def _read_login(login: _Login) -> None:
    fd = login.proc.stdout.fileno()
    while chunk := os.read(fd, 4096):  # the code prompt ends without a newline
        login.output += chunk.decode("utf-8", "replace")
    login.proc.wait()


def _login_view(login: _Login) -> dict[str, Any]:
    text = TERMINAL.sub("", login.output)
    running = login.proc.poll() is None
    view = {"running": running, "url": next(iter(LINK.findall(text)), None),
            "output": text.strip()[-1500:]}
    return view if running else view | {"ok": login.proc.returncode == 0,
                                        "auth": auth_status(login.where)}


def _current_login() -> _Login:
    login = LOGIN.get("now")
    if login is None:
        raise http_error(404, "agent.noLogin")
    return login


@router.post("/login")
def login_start() -> dict[str, Any]:
    """`claude auth login`: it prints the sign-in page's address and waits for the code that
    page shows. The editor opens the page in the user's browser and passes the code on."""
    w = where(_workspace_root())
    if not claude_path(w):
        raise http_error(424, "agent.noClaudeShort")
    login = LOGIN.get("now")
    if login is None or login.proc.poll() is not None:
        # the editor opens the page, not Claude Code (BROWSER=true: a command that does nothing)
        env = {} if os.name == "nt" and not w.wsl else {"BROWSER": "true"}
        extra = {"start_new_session": True} if os.name != "nt" else {}
        proc = subprocess.Popen(**_process(w, ["auth", "login"], env), stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **extra)
        login = LOGIN["now"] = _Login(proc=proc, where=w)
        threading.Thread(target=_read_login, args=(login,), daemon=True).start()
    deadline = time.monotonic() + 20
    while not _login_view(login)["url"] and login.proc.poll() is None \
            and time.monotonic() < deadline:
        time.sleep(0.1)
    return _login_view(login)


@router.get("/login")
def login_state() -> dict[str, Any]:
    return _login_view(_current_login())


class CodeBody(BaseModel):
    code: str


@router.post("/login/code")
def login_code(body: CodeBody) -> dict[str, Any]:
    """The code the sign-in page showed: to Claude Code, then its answer."""
    login = _current_login()
    if login.proc.poll() is not None:
        raise http_error(409, "agent.loginOver")
    login.proc.stdin.write(body.code.strip().encode() + b"\n")
    login.proc.stdin.flush()
    with contextlib.suppress(subprocess.TimeoutExpired):
        login.proc.wait(timeout=60)
    time.sleep(0.2)  # the last words it printed
    return _login_view(login)


@router.post("/login/cancel")
def login_cancel() -> dict[str, bool]:
    login = LOGIN.pop("now", None)
    if login and login.proc.poll() is None:
        login.proc.kill()
    return {"ok": True}


@router.post("/logout")
def logout() -> dict[str, Any]:
    """`claude auth logout` — Claude Code's own: the terminal and VS Code sign out too."""
    w = where(_workspace_root())
    if not claude_path(w):
        raise http_error(424, "agent.noClaudeShort")
    for agent in list(AGENTS.values()):
        _stop(agent)
    _run(w, ["auth", "logout"])
    return auth_status(w)
