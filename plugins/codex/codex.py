"""The assistant, as Codex works in VS Code: the user's own Codex — their installation (the CLI,
the one VS Code's extension brings, or the Codex app's), their login, their plan — runs in the
workspace, and the editor shows the conversation and asks the user before each change.

Where it runs: with a folder of the machine the editor runs on, the `codex` found there; with
a WSL folder opened from Windows (\\\\wsl.localhost\\...), the `codex` inside that distro
(wsl.exe, as the terminal does), which sees the workspace by its Linux path.

One `codex app-server` (JSON-RPC, a message a line on stdin/stdout: the channel VS Code's
extension uses) for the workspace; each conversation is one of its threads. What Codex does
comes as items (a message, a command, a change to files, a tool) and becomes events on screen.
What it may do is Codex's own sandbox and approval policy, set at every turn by the mode:

- ask: the sandbox only reads — reading goes ahead; a change to files, or a command that
  writes or reaches the network, waits for the user;
- edits: the sandbox writes in the workspace (Codex's own "Agent" mode) — only going beyond
  it waits for the user;
- plan: Codex's plan mode (collaborationMode), the sandbox only reads: it explores and
  writes a plan; the panel shows it with the buttons to approve it.

The plugins' tools (plugins.agent_tools(): the Bancos plugin's queries, say) reach Codex
through the editor's own MCP server (routers/mcp.py), given to the thread with a token only
this run of the editor knows. A tool that only reads goes ahead; any other waits for the
user's yes.

On a company's server, with the project on the person's machine (a hosted editor whose plugins'
tools stand in for an assistant's own: "native": "Read", say), Codex works through those tools
alone. It is started with none of its own (_bare()) and, in every mode, in a sandbox that only
reads, with nobody to ask for more (GRANULAR): its apply_patch, which no setting takes out, is
refused by Codex itself. What holds there is the machine's file of Codex, root's
(/etc/codex/requirements.toml: the enterprise's entrada.sh) — this plugin only asks for the same.
The panel shows each of those calls as what it does: an edit as a diff, a command as a command;
and the request says the very call it is about ("asked"), which is what the person's machine lets
through (the core's remote.py). Each window of the person's editor has its own conversation (the
core's routers/mcp.py: WINDOW).

Earlier conversations are Codex's own threads of the workspace (thread/list): the panel lists
them, shows one again (thread/resume: its items go through the same conversion as the live
ones) and the next message continues it.

It is the Codex plugin's (backend.py): its routes at /api/plugins/codex/, its settings its
own (settings.py).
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
import threading
import time
import unicodedata
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from fastapi import HTTPException
from i18n import http_error, t
from routers import mcp
from routers.fs import _workspace_root, decode_text
from wsl_utils import NO_WINDOW, wsl_target

from .settings import load as load_settings

router = APIRouter()

Mode = Literal["ask", "edits", "plan"]
Effort = Literal["", "minimal", "low", "medium", "high", "xhigh", "max"]
MAX_RESULT = 4000  # characters of a command's output shown on screen
IMAGES = frozenset({"image/png", "image/jpeg", "image/gif", "image/webp"})
TIMEOUT = 60  # seconds for an answer of the app-server's
# a command as Codex runs it: through a shell (zsh -lc "…", powershell -Command "…")
SHELL = re.compile(r"^(?:.*[\\/])?(?:ba|z|da)?sh(?:\.exe)?$|^(?:.*[\\/])?(?:powershell|pwsh)(?:\.exe)?$", re.I)
SHELL_FLAGS = frozenset({"-c", "-lc", "-command", "-noprofile"})
# The project on the person's machine: nothing outside the sandbox is asked for (Codex refuses it by
# itself) — only the editor's tools ask, as MCP elicitations. The one policy the machine's file allows
GRANULAR = {"granular": {"sandbox_approval": False, "rules": False, "mcp_elicitations": True,
                         "request_permissions": False, "skill_approval": False}}
HANDS_TIMEOUT = 700  # seconds for a call of the editor's tools there: a command's own limit is 10 minutes (Codex's: 60 s)
WINDOWS = 4  # conversations kept at once for a person's windows: past it, the one used least recently ends
HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def guide(seen: str) -> str:
    """What Codex is told about where it runs (on top of its own instructions)."""
    return f"""You are the assistant inside Fluxa Code, a desktop code editor. The workspace —
your working directory — is {seen}. The user sees the conversation in the editor's panel
and approves there each change the sandbox doesn't allow by itself. Answer in the user's
language."""


def stand_ins() -> dict[str, str]:
    """The editor's tools that stand in for an assistant's own (a plugin's tool with "native":
    "Read", say) — {mcp__editor__maquina_ler_arquivo: Read}: a hosted editor's, whose project is
    on the person's machine. None: the project is where Codex runs."""
    import plugins
    return {f"{mcp.PREFIX}{name}": spec["native"] for name, spec in plugins.agent_tools().items()
            if isinstance(spec.get("native"), str)}


def stand_in_guide(tools: dict[str, str]) -> str:
    """What Codex is told when the project isn't where it runs."""
    listed = ", ".join(f"{name} (for {native})" for name, native in tools.items())
    return f"""You are the assistant inside Fluxa Code, a desktop code editor. The project is NOT on the
machine you run on: it is on the user's own machine, and your working directory is not it (it is an
empty folder). You have no shell here, and apply_patch doesn't reach the project: it is refused.
Work on the project only through the tools of the MCP server `{mcp.NAME}`, which act on the user's
machine: {listed}. Their paths are relative to the project's folder. Edits and commands wait for the
user's approval in the editor's panel. Answer in the user's language."""


# --- where Codex runs ------------------------------------------------------------------

class Where(BaseModel):
    """Where Codex runs for a workspace, and how it sees it."""

    model_config = ConfigDict(frozen=True)

    folder: Path  # the workspace, as the editor sees it (a UNC path for a WSL folder on Windows)
    distro: str | None = None  # a WSL folder from Windows: Codex runs in this distro
    seen: str  # the workspace, as Codex sees it

    @property
    def wsl(self) -> bool:
        return self.distro is not None


def where(folder: Path) -> Where:
    target = wsl_target(str(folder)) if os.name == "nt" else None
    if target:
        return Where(folder=folder, distro=target[0], seen=posixpath.normpath(target[1]))
    folder = folder.resolve()
    return Where(folder=folder, seen=str(folder))


def _version_key(folder: Path) -> tuple[int, ...]:
    """openai.chatgpt-26.1021.22027-linux-x64 → (26, 1021, 22027): the newest extension wins."""
    return tuple(int(n) for n in re.findall(r"\d+", folder.name.split("-", 1)[-1].split("-")[0]))


def _extension_codex(home: Path) -> str | None:
    """The codex VS Code's extension brings (openai.chatgpt-*/bin/<platform>/codex), the newest."""
    name = "codex.exe" if os.name == "nt" else "codex"
    found = [exe for base in (".vscode", ".vscode-server", ".vscode-insiders", ".vscode-server-insiders")
             for exe in (home / base / "extensions").glob(f"openai.chatgpt-*/bin/*/{name}") if exe.is_file()]
    found.sort(key=lambda exe: _version_key(exe.parents[2]))
    return str(found[-1]) if found else None


def _app_codex(local: Path) -> str | None:
    """The codex the Codex app for Windows brings (%LOCALAPPDATA%\\OpenAI\\Codex\\bin\\<hash>\\
    codex.exe: a new folder at each update, the old ones kept), the newest."""
    found = [exe for exe in (local / "OpenAI" / "Codex" / "bin").glob("*/codex.exe") if exe.is_file()]
    found.sort(key=lambda exe: exe.stat().st_mtime)
    return str(found[-1]) if found else None


def _native_codex() -> str | None:
    configured = load_settings().get("codexPath")
    if configured:
        return configured if Path(configured).expanduser().is_file() else None
    local = os.environ.get("LOCALAPPDATA")
    return (os.environ.get("CE_CODEX") or shutil.which("codex") or _extension_codex(Path.home())
            or (_app_codex(Path(local)) if os.name == "nt" and local else None))


FIND_IN_WSL = ('command -v codex || ls -d "$HOME"/.vscode-server/extensions/openai.chatgpt-*/bin/linux-*/codex '
               '2>/dev/null | sort -V | tail -1')


@functools.lru_cache(maxsize=8)
def _wsl_codex(distro: str) -> str | None:
    """The distro's codex, as a login shell finds it — else its VS Code extension's."""
    try:
        done = subprocess.run(["wsl.exe", "-d", distro, "--exec", "bash", "-lc", FIND_IN_WSL],
                              capture_output=True, text=True, timeout=30,
                              stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout.strip().splitlines()[-1] if done.stdout.strip() else None


def codex_path(w: Where) -> str | None:
    return _wsl_codex(w.distro) if w.wsl else _native_codex()


def _command(w: Where, path: str, args: list[str]) -> list[str]:
    """The command line: in WSL, through a login shell (its PATH, the user's environment), in
    the workspace's Linux path. --exec, not "--": with "--" wsl.exe hands the joined line to
    the user's shell, which eats the quoting."""
    if w.wsl:
        return ["wsl.exe", "-d", w.distro, "--cd", w.seen, "--exec", "bash", "-lc", 'exec "$@"', "codex",
                path, *args]
    # CE_ASSISTANT_RUN (a command line): what starts the assistants where the machine sets one — on a
    # company's server they run as another user than the editor's, so that a command of theirs doesn't
    # read what the editor keeps. To this plugin it is the same process.
    return [*shlex.split(os.environ.get("CE_ASSISTANT_RUN") or ""), path, *args]


@functools.lru_cache(maxsize=8)
def _version(w: Where, path: str) -> str | None:
    kw: dict[str, Any] = {"creationflags": NO_WINDOW} if os.name == "nt" else {}
    try:
        done = subprocess.run(_command(w, path, ["--version"]), capture_output=True, text=True,
                              timeout=30, stdin=subprocess.DEVNULL, cwd=str(w.folder), **kw)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout.strip() or None


def _unc(distro: str, path: str) -> Path:
    """A path inside a WSL distro, as Windows opens it (\\\\wsl.localhost\\<distro>\\...)."""
    return Path(f"\\\\wsl.localhost\\{distro}" + path.replace("/", "\\"))


def _local(w: Where, path: str) -> Path:
    """A path Codex gave, as the editor opens it (a WSL path through \\\\wsl.localhost)."""
    return _unc(w.distro, path) if w.wsl else Path(path)


def _relative(w: Where, path: str | None) -> str | None:
    """`path` (as Codex sees it) relative to the workspace; None: outside it."""
    if not path:
        return None
    if w.wsl:
        norm = posixpath.normpath(path)
        if norm == w.seen:
            return "."
        return norm[len(w.seen) + 1:] if norm.startswith(w.seen.rstrip("/") + "/") else None
    try:
        return Path(path).resolve().relative_to(w.folder).as_posix()
    except (ValueError, OSError):
        return None


def held(text: str, selection: str | None, assistant: str) -> None:
    """The company's check of a message before Codex gets it (the core's vault.check_prompt):
    a 403 saying which rules it breaks. An editor from before the check lets everything through."""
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


# --- the app-server ---------------------------------------------------------------------

class CodexError(Exception):
    """An error the app-server answered (or its end)."""


class Client:
    """One `codex app-server`: requests and their answers, its notifications and its own
    requests (the approvals) handed to on_message."""

    def __init__(self, w: Where, path: str):
        self.where, self.path = w, path
        kw: dict[str, Any] = {"creationflags": NO_WINDOW} if os.name == "nt" else {"start_new_session": True}
        env = {k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"}
        self.proc = subprocess.Popen(_command(w, path, ["app-server"]), cwd=str(w.folder), env=env,
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     text=True, encoding="utf-8", errors="replace", bufsize=1, **kw)
        self.lock = threading.Lock()
        self.next_id = 0
        self.waiting: dict[int, concurrent.futures.Future] = {}
        self.stderr: list[str] = []  # its last lines, for an error to say something
        threading.Thread(target=self._pump, daemon=True).start()
        threading.Thread(target=self._drain, daemon=True).start()
        hello = self.request("initialize", {
            "clientInfo": {"name": "fluxa-code", "title": "Fluxa Code", "version": "1.0.0"},
            # the plan mode (collaborationMode) and its questions are of the experimental API
            "capabilities": {"experimentalApi": True},
        })
        self.home: str | None = (hello or {}).get("codexHome")  # ~/.codex, as Codex sees it
        self.notify("initialized")

    def alive(self) -> bool:
        return self.proc.poll() is None

    def _write(self, message: dict[str, Any]) -> None:
        with self.lock:
            if not self.alive():
                raise CodexError(t("codex.ended"))
            self.proc.stdin.write(json.dumps(message) + "\n")
            self.proc.stdin.flush()

    def request(self, method: str, params: dict[str, Any] | None = None, timeout: float = TIMEOUT) -> Any:
        with self.lock:
            self.next_id += 1
            rid = self.next_id
        fut: concurrent.futures.Future = concurrent.futures.Future()
        self.waiting[rid] = fut
        try:
            self._write({"id": rid, "method": method, "params": params or {}})
            answer = fut.result(timeout)
        except concurrent.futures.TimeoutError:
            raise CodexError(t("codex.noAnswer", method=method)) from None
        finally:
            self.waiting.pop(rid, None)
        if "error" in answer:
            raise CodexError((answer["error"] or {}).get("message") or str(answer["error"]))
        return answer.get("result")

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        self._write({"method": method, **({"params": params} if params is not None else {})})

    def respond(self, rid: Any, result: dict[str, Any]) -> None:
        with contextlib.suppress(CodexError, OSError, ValueError):
            self._write({"id": rid, "result": result})

    def refuse(self, rid: Any, message: str) -> None:
        with contextlib.suppress(CodexError, OSError, ValueError):
            self._write({"id": rid, "error": {"code": -32601, "message": message}})

    def _pump(self) -> None:
        for line in self.proc.stdout:
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue
            if "method" not in msg:  # an answer to one of ours
                fut = self.waiting.get(msg.get("id"))
                if fut and not fut.done():
                    fut.set_result(msg)
            elif "id" in msg:  # a request of its own: an approval waits for the user
                threading.Thread(target=_on_request, args=(self, msg), daemon=True).start()
            else:
                _on_notification(self, msg["method"], msg.get("params") or {})
        self.proc.wait()
        for fut in list(self.waiting.values()):
            if not fut.done():
                fut.set_result({"error": {"message": self.last_error() or t("codex.ended")}})
        _on_exit(self)

    def _drain(self) -> None:
        for line in self.proc.stderr:
            self.stderr = [*self.stderr[-19:], line.rstrip()]

    def last_error(self) -> str:
        # its own log lines (ANSI colours and all): the last one that says ERROR
        clean = [re.sub(r"\x1b\[[0-9;]*m", "", line) for line in self.stderr]
        return next((line for line in reversed(clean) if "ERROR" in line), clean[-1] if clean else "")

    def close(self) -> None:
        if not self.alive():
            return
        try:
            if os.name == "nt":
                self.proc.terminate()
            else:
                os.killpg(self.proc.pid, signal.SIGTERM)
            self.proc.wait(timeout=5)
        except (ProcessLookupError, subprocess.TimeoutExpired, OSError):
            self.proc.kill()


CLIENT: Client | None = None
CLIENT_LOCK = threading.Lock()


def client(w: Where) -> Client:
    """The app-server for the workspace: the one running, or a new one (a workspace elsewhere —
    another distro, another machine — takes a new one, and the conversations of the old end)."""
    global CLIENT
    path = codex_path(w)
    if not path:
        raise http_error(424, "codex.notFound")
    with CLIENT_LOCK:
        if CLIENT and CLIENT.alive() and CLIENT.where == w and CLIENT.path == path:
            return CLIENT
        old, CLIENT = CLIENT, None
        if old:
            old.close()
        try:
            CLIENT = Client(w, path)
        except (OSError, CodexError) as e:
            raise http_error(502, "codex.cantStart", error=str(e)) from e
        return CLIENT


# --- the conversation -------------------------------------------------------------------

class _Conversation(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    id: str
    where: Where
    base: str | None = None  # the editor's own address, for Codex (its MCP server)
    window: str = ""  # the person's window it was started in (the core's routers/mcp.py) — "": the only one
    instead: dict[str, str] = Field(default_factory=dict)  # stand_ins(): the project is on the person's machine
    used: float = 0.0  # when it was last used (monotonic): which one ends when there are too many
    client: Any = None  # the Client its thread lives in
    thread_id: str | None = None
    turn_id: str | None = None  # the turn running
    mode: Mode = "ask"
    planning: bool = False  # the last turn was in plan mode: the next one says when it isn't
    model: str | None = None  # None: Codex's own default
    thread_model: str | None = None  # the model the thread runs with (the plan mode needs one)
    stand_in: str | None = None  # the account's default, for a Codex default it no longer offers
    effort: str | None = None
    busy: bool = False
    events: list[dict[str, Any]] = Field(default_factory=list)
    items: dict[str, dict[str, Any]] = Field(default_factory=dict)  # the items started, by id
    pending: dict[str, dict[str, Any]] = Field(default_factory=dict)  # an approval or question → its request

    def emit(self, event: dict[str, Any]) -> None:
        self.events.append(event)

    @property
    def asked_model(self) -> str | None:
        """The model each turn asks for: the user's, else the stand-in; None: Codex's own."""
        return self.model or self.stand_in


CONVERSATIONS: dict[str, _Conversation] = {}


def _by_thread(thread_id: str | None) -> _Conversation | None:
    return next((c for c in CONVERSATIONS.values() if thread_id and c.thread_id == thread_id), None)


def _cut(text: str | None) -> str:
    text = text or ""
    return text if len(text) <= MAX_RESULT else text[:MAX_RESULT] + "\n…"


def shown_command(command: str) -> str:
    """The command as the user would type it: without the shell Codex wraps it in."""
    try:
        words = shlex.split(command, posix=True)
    except ValueError:
        return command
    if len(words) >= 3 and SHELL.match(words[0]) and all(w.lower() in SHELL_FLAGS for w in words[1:-1]):
        return words[-1]
    return command


def apply_diff(before: str, diff: str) -> str | None:
    """`before` with the hunks of a unified diff applied — None when they don't fit it."""
    old = before.split("\n")
    out: list[str] = []
    at = 0  # the next line of `old` not yet copied
    lines = diff.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    i = 0
    while i < len(lines):
        m = HUNK.match(lines[i])
        if not m:
            i += 1
            continue
        start, count = int(m.group(1)), int(m.group(2) or 1)
        begin = start - 1 if count else start
        if begin < at or begin > len(old):
            return None
        out += old[at:begin]
        at = begin
        i += 1
        while i < len(lines) and not lines[i].startswith("@@"):
            line = lines[i]
            tag, text = line[:1], line[1:]
            if tag in (" ", "-"):
                if at >= len(old) or old[at] != text:
                    return None
                if tag == " ":
                    out.append(text)
                at += 1
            elif tag == "+":
                out.append(text)
            i += 1
    return "\n".join(out + old[at:])


def _read(path: Path) -> str | None:
    """The file as the editor reads it (text_files.py): a Windows-1252 file has a diff too. None:
    binary or unreadable."""
    try:
        return decode_text(path.read_bytes())[0] if path.is_file() else ""
    except OSError:
        return None


def changes(w: Where, items: list[dict[str, Any]], live: bool = True) -> list[dict[str, Any]]:
    """A change to files, as the panel shows it: each file relative to the workspace, its diff,
    and — before it is applied (live) — the whole text before and after, for the diff view."""
    out = []
    for change in items:
        path = change.get("path") or ""
        kind = (change.get("kind") or {}).get("type") or "update"
        diff = change.get("diff") or ""
        entry: dict[str, Any] = {"path": _relative(w, path) or path, "kind": kind, "diff": diff}
        if live:
            if kind == "add" and not diff.startswith("@@"):
                entry |= {"before": "", "after": diff}
            elif kind == "delete":
                before = _read(_local(w, path))
                entry |= {"before": before if before is not None else diff, "after": ""}
            else:
                before = _read(_local(w, path))
                after = apply_diff(before, diff) if before is not None else None
                if after is not None:
                    entry |= {"before": before, "after": after}
        out.append(entry)
    return out


# --- the tools that stand in for an assistant's own (the project on the person's machine) ---

def _in_window(conv: _Conversation):
    in_window = getattr(mcp, "in_window", None)  # a core from before the windows has one window only
    return in_window(conv.window) if in_window else contextlib.nullcontext()


def _tool(server: str | None, tool: str | None) -> dict[str, Any]:
    """The editor's tool Codex calls by `tool` — {}: not one of the editor's."""
    return (mcp.tool(f"{mcp.PREFIX}{tool}") if server == mcp.NAME else None) or {}


def _stands_in(spec: dict[str, Any]) -> bool:
    """Whether that tool is in place of one of an assistant's own (stand_ins())."""
    return isinstance(spec.get("native"), str)


def _project_path(path: Any) -> str | None:
    """A stand-in's path — relative to the project, wherever it is — or None: outside it."""
    if not isinstance(path, str) or not path or path.startswith(("/", "\\")) or path[1:2] == ":":
        return None
    norm = posixpath.normpath(path.replace("\\", "/"))
    return None if norm == ".." or norm.startswith("../") else norm


def _as_it_does(spec: dict[str, Any], tool: str, args: dict[str, Any], asking: bool = False) -> dict[str, Any]:
    """A stand-in's call as the panel shows it: a command, a change to a file (its text before and
    after), or the tool it replaces ("Read"). `asking`: the user is about to answer — a file
    written whole comes with its text as it is (the stand-in's own "before"), and a path outside
    the project is said."""
    shape = spec.get("native_input")
    try:
        shown = shape(args) if callable(shape) else None
    except Exception:  # noqa: BLE001 — arguments the model got wrong: the tool itself will say so
        shown = None
    if not isinstance(shown, dict):
        return {"type": "mcp", "server": mcp.NAME, "tool": tool, "input": args}
    shown = {key: value for key, value in shown.items() if value is not None}
    path = shown.get("file_path")
    if spec["native"] == "Bash":
        return {"type": "command", "command": str(shown.get("command") or "")}
    if spec["native"] == "Edit":
        return {"type": "edit", "changes": [{"path": _project_path(path) or path, "kind": "update", "diff": "",
                                             "before": shown.get("old_string"), "after": shown.get("new_string")}]}
    if spec["native"] == "Write":
        before, read = None, spec.get("before")
        if asking and callable(read) and _project_path(path):
            with contextlib.suppress(Exception):  # unreachable now: the panel shows the new text alone
                before = read(args)
        return {"type": "edit", "changes": [{"path": _project_path(path) or path, "diff": "",
                                             "kind": "update" if before else "add",
                                             "before": before or "", "after": shown.get("content")}]}
    return {"type": "mcp", "server": mcp.NAME, "tool": spec["native"], "input": shown}


def _always(spec: dict[str, Any], args: dict[str, Any]) -> str | None:
    """What "always allow" would remember of a stand-in's command — said by the stand-in (its
    "always": where the command runs, that machine keeps its own list), or None: no such yes."""
    say = spec.get("always")
    try:
        return (say(args) or None) if callable(say) else None
    except Exception:  # noqa: BLE001
        return None


def _tool_event(conv: _Conversation, item: dict[str, Any], live: bool = True) -> dict[str, Any] | None:
    """An item Codex started that does something → the card the panel shows (None: not one)."""
    kind, iid = item.get("type"), item.get("id")
    if kind == "mcpToolCall" and conv.instead and _stands_in(spec := _tool(item.get("server"), item.get("tool"))):
        return {"kind": "tool", "id": iid, "via": f"{mcp.PREFIX}{item.get('tool')}",
                **_as_it_does(spec, item["tool"], item.get("arguments") or {})}
    if kind == "commandExecution":
        return {"kind": "tool", "id": iid, "type": "command", "command": shown_command(item.get("command") or ""),
                "cwd": _relative(conv.where, item.get("cwd")) or item.get("cwd")}
    if kind == "fileChange":
        return {"kind": "tool", "id": iid, "type": "edit",
                "changes": changes(conv.where, item.get("changes") or [], live)}
    if kind == "mcpToolCall":
        return {"kind": "tool", "id": iid, "type": "mcp", "server": item.get("server"), "tool": item.get("tool"),
                "input": item.get("arguments") or {}}
    if kind == "webSearch":
        return {"kind": "tool", "id": iid, "type": "search", "query": item.get("query") or ""}
    return None


def _mcp_text(result: Any) -> str:
    content = (result or {}).get("content") if isinstance(result, dict) else None
    return "\n".join(c.get("text", "") for c in content or [] if isinstance(c, dict) and c.get("type") == "text")


def _result_event(item: dict[str, Any]) -> dict[str, Any] | None:
    """An item that did something, finished → its result on the card."""
    kind, iid, status = item.get("type"), item.get("id"), item.get("status")
    if kind == "commandExecution":
        code = item.get("exitCode")
        return {"kind": "tool_result", "id": iid, "text": _cut(item.get("aggregatedOutput")), "exit": code,
                "error": status in ("failed", "declined") or (code not in (0, None)), "status": status}
    if kind == "fileChange":
        return {"kind": "tool_result", "id": iid, "text": "", "error": status != "completed", "status": status}
    if kind == "mcpToolCall":
        error = (item.get("error") or {}).get("message")
        return {"kind": "tool_result", "id": iid, "text": _cut(error or _mcp_text(item.get("result"))),
                "error": bool(error) or status == "failed", "status": status}
    if kind == "webSearch":
        return {"kind": "tool_result", "id": iid, "text": "", "error": False, "status": status}
    return None


def _user_text(item: dict[str, Any]) -> str:
    return "\n".join(c.get("text", "") for c in item.get("content") or [] if c.get("type") == "text")


def replay(conv: _Conversation, turns: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """An earlier conversation's items → the events the panel folds (its own request, the
    context the editor added left out)."""
    events: list[dict[str, Any]] = []
    for turn in turns:
        for item in turn.get("items") or []:
            kind = item.get("type")
            if kind == "userMessage":
                text = _user_text(item)
                events.append({"kind": "user", "text": text.split(REQUEST, 1)[-1] if REQUEST in text else text})
            elif kind == "agentMessage" and item.get("text"):
                events.append({"kind": "text", "id": item.get("id"), "text": item["text"]})
            elif kind == "plan" and item.get("text"):
                events.append({"kind": "plan", "text": item["text"]})
            elif (tool := _tool_event(conv, item, live=False)) is not None:
                events.append(tool)
                if (result := _result_event(item)) is not None:
                    events.append(result)
        if (turn.get("error") or {}).get("message") and turn.get("status") == "failed":
            events.append({"kind": "done", "ok": False, "text": turn["error"]["message"]})
    return events


def _on_notification(c: Client, method: str, params: dict[str, Any]) -> None:
    if method == "account/login/completed":
        if params.get("loginId") in (None, LOGIN.get("id")):  # not one given up before this one
            LOGIN.update(done=True, ok=bool(params.get("success")), error=params.get("error"))
        return
    conv = _by_thread(params.get("threadId"))
    if conv is None or conv.client is not c:
        return
    item = params.get("item") or {}
    match method:
        case "turn/started":
            conv.turn_id = (params.get("turn") or {}).get("id")
            conv.busy = True
        case "item/started":
            conv.items[item.get("id")] = item
            if item.get("type") == "reasoning":
                conv.emit({"kind": "thinking"})
            elif item.get("type") == "contextCompaction":
                conv.emit({"kind": "note", "text": t("codex.compacting")})
            elif (tool := _tool_event(conv, item)) is not None:
                conv.emit(tool)
        case "item/agentMessage/delta":
            conv.emit({"kind": "delta", "id": params.get("itemId"), "text": params.get("delta") or ""})
        case "item/completed":
            conv.items.pop(item.get("id"), None)
            kind = item.get("type")
            if kind == "agentMessage":
                conv.emit({"kind": "text", "id": item.get("id"), "text": item.get("text") or ""})
            elif kind == "plan":
                conv.emit({"kind": "plan", "text": item.get("text") or ""})
            elif kind == "reasoning":
                summary = "\n\n".join(s for s in item.get("summary") or [] if isinstance(s, str))
                if summary:
                    conv.emit({"kind": "reasoning", "text": summary})
            elif (result := _result_event(item)) is not None:
                conv.emit(result)
        case "turn/plan/updated":
            conv.emit({"kind": "todo", "steps": params.get("plan") or [], "explanation": params.get("explanation")})
        case "turn/completed":
            turn = params.get("turn") or {}
            conv.turn_id = None
            conv.busy = False
            error = (turn.get("error") or {}).get("message")
            conv.emit({"kind": "done", "ok": turn.get("status") != "failed", "text": error or "",
                       "status": turn.get("status")})
        case "error":
            error = (params.get("error") or {}).get("message")
            if error and not params.get("willRetry"):
                conv.emit({"kind": "log", "text": f"Codex: {error}"})
        case "serverRequest/resolved":  # answered elsewhere (the turn ended): nothing waits
            for key, ask in list(conv.pending.items()):
                if ask["rid"] == params.get("requestId"):
                    conv.pending.pop(key, None)
                    conv.emit({"kind": "decided", "id": key, "allow": False})
        case "model/rerouted":
            conv.emit({"kind": "note", "text": t("codex.rerouted", model=params.get("toModel") or "")})


MATCHING = threading.Lock()


def _running_tool(conv: _Conversation, server: str | None, meta: dict[str, Any]) -> dict[str, Any] | None:
    """The MCP tool call of `server` started and not finished that an elicitation is about. Codex
    may have several running at once: the one of the tool and the arguments the request names, not
    asked about yet. A Codex that names no tool in its request: the last one started."""
    with MATCHING:
        running = [it for it in list(conv.items.values())
                   if it.get("type") == "mcpToolCall" and it.get("server") == server and not it.get("asked")]
        if name := meta.get("tool_name"):
            running = [it for it in running if it.get("tool") == name
                       and ("tool_params" not in meta or (it.get("arguments") or {}) == (meta["tool_params"] or {}))]
        if not running:
            return None
        found = running[0 if name else -1]  # the same call twice: the one that came first
        found["asked"] = True
        return found


def _asks(c: Client, conv: _Conversation, rid: Any, params: dict[str, Any], key: str) -> dict[str, Any] | None:
    """Codex asks whether it may call a tool of an MCP server: answered here (None) — one that only
    reads, an edit while the user lets it edit alone, the plan mode's no — or what the panel asks.
    Which tool it is, and with which arguments, is what the request says: never what a call that
    happens to be running beside it does."""
    meta = params.get("_meta") or {}
    item = _running_tool(conv, params.get("serverName"), meta) or {}
    key = item.get("id") or key
    tool = meta.get("tool_name") or item.get("tool")
    args = meta["tool_params"] if isinstance(meta.get("tool_params"), dict) else item.get("arguments") or {}
    spec = _tool(params.get("serverName"), tool)
    reads = spec.get("read_only")
    if reads is True or (callable(reads) and reads(args)):
        conv.emit({"kind": "auto", "id": key})
        c.respond(rid, {"action": "accept", "content": None})
        return None
    if not (conv.instead and _stands_in(spec)):
        return {"id": key, "type": "mcp", "server": params.get("serverName"), "tool": tool, "input": args,
                "reason": params.get("message")}
    does = _as_it_does(spec, tool, args)
    far = [change["path"] for change in does.get("changes") or [] if _project_path(change["path"]) is None]
    if does["type"] == "edit" and conv.mode == "plan":  # nothing changes until the user approves the plan
        c.respond(rid, {"action": "decline", "content": None})
        return None
    if does["type"] == "edit" and conv.mode == "edits" and not far:
        conv.emit({"kind": "auto", "id": key})  # on screen before Codex goes on
        c.respond(rid, {"action": "accept", "content": None})
        return None
    return {"id": key, **_as_it_does(spec, tool, args, asking=True), "via": f"{mcp.PREFIX}{tool}", "outside": far,
            "prefix": _always(spec, args) if does["type"] == "command" else None,
            # the call as it was made: the person's machine lets through what it saw allowed
            "name": spec["native"], "asked": args}


def _on_request(c: Client, msg: dict[str, Any]) -> None:
    """An approval, or a question of the plan mode: answered now (the mode, a plugin tool that
    only reads) or by the user (/approve, /answer)."""
    method, rid, params = msg["method"], msg["id"], msg.get("params") or {}
    conv = _by_thread(params.get("threadId"))
    if conv is None or conv.client is not c:
        c.refuse(rid, "no conversation for this thread")
        return
    key = params.get("itemId") or f"request-{rid}"
    if conv.instead and method in (  # the project isn't here: nothing of Codex's own runs or writes on this machine
            "item/commandExecution/requestApproval", "item/fileChange/requestApproval", "item/permissions/requestApproval"):
        c.respond(rid, _answer(method, False, params))
        return
    match method:
        case "item/commandExecution/requestApproval":
            item = conv.items.get(key) or {}
            ask = {"id": key, "type": "command", "reason": params.get("reason"),
                   "command": shown_command(params.get("command") or item.get("command") or "")}
        case "item/fileChange/requestApproval":
            if conv.mode == "edits":  # on screen before Codex goes on (its turn may end at once)
                conv.emit({"kind": "auto", "id": key})
                c.respond(rid, {"decision": "accept"})
                return
            if conv.mode == "plan":  # nothing changes until the user approves the plan
                c.respond(rid, {"decision": "decline"})
                return
            item = conv.items.get(key) or {}
            ask = {"id": key, "type": "edit", "reason": params.get("reason"),
                   "changes": changes(conv.where, item.get("changes") or [])}
        case "mcpServer/elicitation/request":
            if ((params.get("_meta") or {}).get("codex_approval_kind") != "mcp_tool_call"):
                c.respond(rid, {"action": "decline", "content": None})  # a form: not asked here
                conv.emit({"kind": "log", "text": params.get("message") or ""})
                return
            with _in_window(conv):  # what a tool is asked here is asked of the conversation's window
                ask = _asks(c, conv, rid, params, key)
            if ask is None:
                return
            key = ask["id"]
        case "item/permissions/requestApproval":
            ask = {"id": key, "type": "permissions", "reason": params.get("reason"),
                   "permissions": params.get("permissions") or {}}
        case "item/tool/requestUserInput":
            conv.pending[key] = {"rid": rid, "method": method, "params": params}
            conv.emit({"kind": "question", "id": key, "questions": params.get("questions") or []})
            return
        case _:
            c.refuse(rid, f"{method} is not supported by Fluxa Code")
            return
    conv.pending[key] = {"rid": rid, "method": method, "params": params}
    conv.emit({"kind": "approval", **ask})


def _on_exit(c: Client) -> None:
    for conv in CONVERSATIONS.values():
        if conv.client is c:
            conv.client = None
            conv.turn_id = None
            conv.pending.clear()
            if conv.busy:
                conv.busy = False
                error = c.last_error()
                conv.emit({"kind": "exit", "code": c.proc.returncode, "text": error})


def _policy(conv: _Conversation) -> dict[str, Any]:
    """What Codex may do on its own in the mode: its sandbox and when it asks. With the project on
    the person's machine the mode doesn't change it: the mode is about the editor's tools (_asks)."""
    if conv.instead:
        return {"approvalPolicy": GRANULAR, "sandboxPolicy": {"type": "readOnly"}}
    sandbox = {"type": "workspaceWrite"} if conv.mode == "edits" else {"type": "readOnly"}
    return {"approvalPolicy": "on-request", "sandboxPolicy": sandbox}


def _config(conv: _Conversation) -> dict[str, Any] | None:
    """The thread's own settings: the editor's MCP server — and, with the project on the person's
    machine, none of Codex's own tools (_bare())."""
    found = _bare() if conv.instead else {}
    if conv.base and mcp.available():
        window = {mcp.WINDOW: conv.window} if conv.window and hasattr(mcp, "WINDOW") else {}
        found["mcp_servers"] = {mcp.NAME: {
            "url": f"{conv.base}{mcp.PATH}",
            # who is calling, for the company's vault's history (routers/mcp.py) — and in which of
            # the person's windows: its tools act on that one's project
            "http_headers": {"Authorization": f"Bearer {mcp.TOKEN}",
                             getattr(mcp, "ASSISTANT", "x-fluxa-assistant"): "codex", **window},
            **({"tool_timeout_sec": HANDS_TIMEOUT} if conv.instead else {})}}
    return found or None


def _bare() -> dict[str, Any]:
    """Codex with none of its own tools (0.173.0's). The machine's file says the same, and holds."""
    return {"features": {name: False for name in (
                "shell_tool", "view_image", "image_generation", "apps", "plugins", "tool_suggest", "skill_search",
                "sleep_tool", "goals", "memories")},
            "agents": {"enabled": False}, "web_search": "disabled", "skills": {"bundled": {"enabled": False}}}


def _thread(conv: _Conversation) -> dict[str, Any]:
    """What a thread starts with, new or resumed."""
    policy = _policy(conv)
    sandbox = {"readOnly": "read-only", "workspaceWrite": "workspace-write"}[policy["sandboxPolicy"]["type"]]
    params = {"cwd": conv.where.seen, "approvalPolicy": policy["approvalPolicy"], "sandbox": sandbox,
              "developerInstructions": stand_in_guide(conv.instead) if conv.instead else guide(conv.where.seen)}
    if config := _config(conv):
        params["config"] = config
    return params


def _offered(conv: _Conversation, c: Client) -> None:
    """With no model of the user's, the thread runs with Codex's own (its config.toml) — unless
    the account no longer offers it, and every turn would fail ("… not supported when using
    Codex with a ChatGPT account"): then with the account's default, said in the conversation."""
    if conv.model or not conv.thread_model:
        return
    try:
        offered = c.request("model/list", {"includeHidden": True}).get("data") or []
    except CodexError:
        return
    if not offered or any(m.get("id") == conv.thread_model for m in offered):
        return
    default = next((m["id"] for m in offered if m.get("isDefault")), None)
    if default:
        conv.emit({"kind": "note", "text": t("codex.modelGone", model=conv.thread_model, instead=default)})
        conv.stand_in = conv.thread_model = default


def _attach(conv: _Conversation) -> Client:
    """The conversation's thread in a running app-server: a new thread for a new conversation,
    the same one again after the app-server ended (thread/resume)."""
    c = client(conv.where)
    if conv.client is c and conv.thread_id:
        return c
    params = _thread(conv)
    if conv.asked_model:
        params["model"] = conv.asked_model
    try:
        if conv.thread_id:
            answer = c.request("thread/resume", {**params, "threadId": conv.thread_id, "excludeTurns": True})
        else:
            answer = c.request("thread/start", params)
    except CodexError as e:
        raise http_error(502, "codex.failed", error=str(e)) from e
    thread = answer.get("thread") or {}
    conv.thread_id = thread.get("id") or conv.thread_id
    conv.thread_model = answer.get("model") or thread.get("model") or conv.thread_model
    conv.client = c
    _offered(conv, c)
    conv.emit({"kind": "session", "model": conv.model or conv.thread_model})
    return c


def _stop(conv: _Conversation) -> None:
    c = conv.client
    for ask in conv.pending.values():  # what waits for the user: no
        if c:
            c.respond(ask["rid"], _answer(ask["method"], False, ask["params"]))
    conv.pending.clear()
    if c and conv.thread_id and conv.turn_id:
        with contextlib.suppress(CodexError):
            c.request("turn/interrupt", {"threadId": conv.thread_id, "turnId": conv.turn_id}, timeout=10)
    conv.busy = False


def _drop(conv: _Conversation) -> None:
    """The conversation ends: Codex lets go of its thread, so that going on with it (a resume,
    maybe from another window) takes the settings given then, not the ones it had."""
    c = conv.client
    _stop(conv)
    CONVERSATIONS.pop(conv.id, None)
    if c and c.alive() and conv.thread_id:
        with contextlib.suppress(CodexError, OSError, ValueError):
            c.request("thread/unsubscribe", {"threadId": conv.thread_id}, timeout=10)


def _make_room(window: str, resume: str | None = None) -> None:
    """Before a new conversation in `window`: the one before there ends — and, past WINDOWS kept
    at once, the one used least recently (a window closed leaves its own behind). Going on with an
    earlier one (`resume`, its thread) ends it wherever it is open: what Codex says of a thread
    goes to one conversation, and it is the one the person is looking at now."""
    for conv in [c for c in list(CONVERSATIONS.values())
                 if c.window == window or (resume and c.thread_id == resume)]:
        _drop(conv)
    while len(CONVERSATIONS) >= WINDOWS:
        _drop(min(list(CONVERSATIONS.values()), key=lambda c: c.used))


def _window_of(request: Request) -> str:
    """The person's window a call comes from (the core's routers/mcp.py) — "": the editor's only one."""
    name = getattr(mcp, "WINDOW", None)
    return request.headers.get(name, "")[:64] if name else ""


def stop_all() -> None:
    global CLIENT
    for conv in CONVERSATIONS.values():
        conv.pending.clear()
    CONVERSATIONS.clear()
    with CLIENT_LOCK:
        old, CLIENT = CLIENT, None
    if old:
        old.close()


def _get(conv_id: str) -> _Conversation:
    conv = CONVERSATIONS.get(conv_id)
    if not conv:
        raise http_error(404, "codex.lostConversation")
    conv.used = time.monotonic()
    return conv


def _answer(method: str, allow: bool, params: dict[str, Any], session: bool = False) -> dict[str, Any]:
    """The user's yes or no, as the app-server takes it for that request."""
    if method == "mcpServer/elicitation/request":
        return {"action": "accept" if allow else "decline", "content": None}
    if method == "item/permissions/requestApproval":
        return ({"permissions": params.get("permissions") or {}, "scope": "session" if session else "turn"}
                if allow else {"permissions": {}})
    if method == "item/tool/requestUserInput":
        return {"answers": {}}
    return {"decision": ("acceptForSession" if session else "accept") if allow else "decline"}


# --- earlier conversations: Codex's threads of the workspace ------------------------------

def _fold(text: str) -> tuple[str, list[int]]:
    """Lower case without accents (revisao finds revisão), and where each folded character came from."""
    out, at = [], []
    for i, ch in enumerate(text):
        for c in unicodedata.normalize("NFD", ch):
            if not unicodedata.combining(c):
                out.append(c.lower())
                at.append(i)
    return "".join(out), at


def _threads(w: Where, search: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
    params: dict[str, Any] = {"cwd": w.seen, "limit": limit, "sortKey": "updated_at"}
    if search:
        params["searchTerm"] = search
    try:
        answer = client(w).request("thread/list", params)
    except CodexError:
        return []
    # the title: its name, else the first message (the editor's context left out)
    title = lambda th: (th.get("name") or th.get("preview") or "").strip().split(REQUEST)[-1].strip()[:200]  # noqa: E731
    return [{"id": th["id"], "title": title(th), "updated": th.get("updatedAt") or th.get("createdAt") or 0}
            for th in answer.get("data") or [] if not th.get("ephemeral")]


# --- routes -------------------------------------------------------------------------------

class StartBody(BaseModel):
    model: str | None = None  # None: Codex's own default
    effort: Effort | None = None
    mode: Mode = "ask"
    resume: str | None = None  # an earlier conversation (its thread id): it goes on from there


@router.get("/available")
def available() -> dict[str, Any]:
    """Installed? Signed in, as whom?"""
    w = where(_workspace_root())
    path = codex_path(w)
    if not path:
        return {"codex": False, "path": None, "wsl": w.distro, "hosted": hosted()}
    out: dict[str, Any] = {"codex": True, "path": path, "wsl": w.distro, "version": _version(w, path),
                           "hosted": hosted()}
    try:
        account = client(w).request("account/read", {})
    except CodexError as e:
        return out | {"error": str(e)}
    info = account.get("account")
    out["auth"] = {"loggedIn": info is not None or not account.get("requiresOpenaiAuth"),
                   "email": (info or {}).get("email"), "plan": (info or {}).get("planType"),
                   "type": (info or {}).get("type")}
    return out


@router.get("/models")
def models() -> dict[str, Any]:
    """The models the user's Codex offers: [{id, name, efforts, default}]."""
    try:
        answer = client(where(_workspace_root())).request("model/list", {})
    except CodexError as e:
        raise http_error(502, "codex.failed", error=str(e)) from e
    return {"models": [{"id": m["id"], "name": m.get("displayName") or m["id"], "default": bool(m.get("isDefault")),
                        "effort": m.get("defaultReasoningEffort"),
                        "efforts": [e.get("reasoningEffort") for e in m.get("supportedReasoningEfforts") or []]}
                       for m in answer.get("data") or [] if not m.get("hidden")]}


LOGIN: dict[str, Any] = {}


def hosted() -> bool:
    """Whether this editor is on a company's server: the person's browser is on another machine,
    which the sign-in page can't come back to at Codex's localhost."""
    try:
        import access
        return access.served() is not None
    except (ImportError, AttributeError):  # an editor from before it could be served
        return False


@router.post("/login")
def login() -> dict[str, Any]:
    """Codex's own sign-in with ChatGPT: the address to open in the browser — and, where the
    browser is on another machine, the one-time code the person types on that page (Codex's device
    sign-in: the ChatGPT account has to allow it, in its security settings)."""
    login_cancel()
    kind = "chatgptDeviceCode" if hosted() else "chatgpt"
    try:
        answer = client(where(_workspace_root())).request("account/login/start", {"type": kind})
    except CodexError as e:
        raise http_error(502, "codex.failed", error=str(e)) from e
    LOGIN.update(id=answer.get("loginId"), done=False)
    if kind == "chatgpt":
        return {"url": answer.get("authUrl")}
    return {"url": answer.get("verificationUrl"), "code": answer.get("userCode")}


@router.post("/login/cancel")
def login_cancel() -> dict[str, bool]:
    """The person gave the sign-in up, or began another."""
    under_way, c = LOGIN.get("id") if not LOGIN.get("done") else None, CLIENT
    LOGIN.clear()
    if under_way and c and c.alive():
        with contextlib.suppress(CodexError):
            c.request("account/login/cancel", {"loginId": under_way}, timeout=10)
    return {"ok": True}


@router.get("/login")
def login_status() -> dict[str, Any]:
    return {"done": bool(LOGIN.get("done")), "ok": bool(LOGIN.get("ok")), "error": LOGIN.get("error"),
            **({} if LOGIN else {"given_up": True})}


@router.post("/logout")
def logout() -> dict[str, bool]:
    try:
        client(where(_workspace_root())).request("account/logout", {})
    except CodexError as e:
        raise http_error(502, "codex.failed", error=str(e)) from e
    return {"ok": True}


@router.get("/sessions")
def sessions(limit: int = 50) -> dict[str, Any]:
    """Codex's earlier conversations in the workspace, the latest first."""
    return {"sessions": _threads(where(_workspace_root()), limit=max(1, min(limit, 200)))}


@router.get("/sessions/search")
def search_sessions(q: str, limit: int = 60) -> dict[str, Any]:
    """The earlier conversations whose title — the user's first message — has `q`."""
    needle = _fold(q.strip())[0]
    if len(needle) < 2:
        return {"hits": []}
    hits = []
    for s in _threads(where(_workspace_root()), search=q.strip(), limit=max(1, min(limit, 200))):
        folded, at = _fold(s["title"])
        i = folded.find(needle)
        match = [at[i], at[i + len(needle) - 1] + 1] if i >= 0 else [0, 0]
        hits.append({"session": s["id"], "title": s["title"], "updated": s["updated"], "text": s["title"],
                     "match": match})
    return {"hits": hits}


def _base(request: Request) -> str | None:
    """The editor as Codex reaches it: this machine, the port it answers on."""
    server = request.scope.get("server")
    return f"http://127.0.0.1:{server[1]}" if server and server[1] else None


@router.post("/start")
def start(body: StartBody, request: Request) -> dict[str, str]:
    """A new conversation (the one before in this window ends: one at a time, per window) — or an
    earlier one: its messages back on screen, and the next one continues it."""
    w = where(_workspace_root())
    window = _window_of(request)
    _make_room(window, body.resume)
    conv = _Conversation(id=secrets.token_hex(8), where=w, base=_base(request), mode=body.mode, window=window,
                         instead=stand_ins(), used=time.monotonic(),
                         model=body.model or None, effort=body.effort or None)
    if body.resume:
        c = client(w)
        try:
            answer = c.request("thread/resume", {"threadId": body.resume, **_thread(conv)})
        except CodexError as e:
            raise http_error(404, "codex.notInFolder") from e
        thread = answer.get("thread") or {}
        conv.thread_id, conv.client = thread.get("id") or body.resume, c
        conv.thread_model = answer.get("model") or thread.get("model")
        conv.emit({"kind": "history", "events": replay(conv, thread.get("turns") or [])})
        _offered(conv, c)
        conv.emit({"kind": "session", "model": conv.model or conv.thread_model})
    CONVERSATIONS[conv.id] = conv
    return {"id": conv.id}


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


REQUEST = "## My request for Codex:\n"


def content(body: SendBody, request: str | None = None, skills: list[dict[str, Any]] = ()) -> list[dict[str, Any]]:
    """The message as Codex gets it (`request`: what the user typed, a prompt already expanded).
    What is open in the editor goes first, as VS Code's extension sends it."""
    text = body.text if request is None else request
    if body.file:
        s = body.selection
        context = f"# Context from my IDE setup:\n\n## Active file: {body.file}\n"
        if s:
            context += f"\n## Active selection of the file (lines {s.start}-{s.end}):\n{s.text}\n"
        text = f"{context}\n{REQUEST}{text}"
    return [{"type": "text", "text": text}, *skills,
            *({"type": "image", "url": f"data:{p.media_type};base64,{p.data}"} for p in body.images)]


def _turn(conv: _Conversation) -> dict[str, Any]:
    """This turn's parameters: the mode's policy, the model and effort, the plan mode."""
    params: dict[str, Any] = _policy(conv)
    if conv.asked_model:
        params["model"] = conv.asked_model
    if conv.effort:
        params["effort"] = conv.effort
    if conv.mode == "plan" or conv.planning:
        model = conv.model or conv.thread_model
        if model:  # the plan mode needs the model by name
            params["collaborationMode"] = {"mode": "plan" if conv.mode == "plan" else "default", "settings": {
                "model": model, "reasoning_effort": conv.effort, "developer_instructions": None}}
            conv.planning = conv.mode == "plan"
    return params


@router.post("/{conv_id}/send")
def send(conv_id: str, body: SendBody) -> dict[str, bool]:
    conv = _get(conv_id)
    if conv.busy:
        raise http_error(409, "codex.busy")
    if any(p.media_type not in IMAGES for p in body.images):
        raise http_error(400, "codex.imageTypes")
    s = body.selection
    from .prompts import resolve  # here: prompts.py imports this module
    request, skills = resolve(conv.where, body.text) if body.text.startswith("/") else (body.text, [])
    # the company's check (Claude Code's: the same), on what Codex gets — a prompt's text included
    held(body.text if request == body.text else f"{body.text}\n{request}", s and s.text, "codex")
    conv.emit({"kind": "user", "text": body.text, "images": len(body.images),
               "file": body.file and (f"{body.file}:{s.start}-{s.end}" if s else body.file)})
    c = _attach(conv)
    conv.busy = True
    try:
        answer = c.request("turn/start", {"threadId": conv.thread_id, "input": content(body, request, skills),
                                          **_turn(conv)})
    except CodexError as e:
        conv.busy = False
        conv.emit({"kind": "done", "ok": False, "text": str(e)})
        return {"ok": False}
    conv.turn_id = (answer.get("turn") or {}).get("id") or conv.turn_id
    return {"ok": True}


class SettingsBody(BaseModel):
    mode: Mode | None = None
    model: str | None = None  # "" = the default
    effort: Effort | None = None


@router.post("/{conv_id}/settings")
def settings(conv_id: str, body: SettingsBody) -> dict[str, bool]:
    """Mode, model or effort, for the rest of this conversation (Codex takes them at the next turn)."""
    conv = _get(conv_id)
    if body.mode is not None and body.mode != conv.mode:
        conv.mode = body.mode
        conv.emit({"kind": "mode", "mode": body.mode})
    if body.model is not None and (body.model or None) != conv.model:
        conv.model = body.model or None
        conv.emit({"kind": "note", "text": t("codex.model", model=conv.model or t("codex.default"))})
    if body.effort is not None and (body.effort or None) != conv.effort:
        conv.effort = body.effort or None
        conv.emit({"kind": "note", "text": t("codex.effort", effort=conv.effort or t("codex.default"))})
    return {"ok": True}


@router.post("/{conv_id}/stop")
def stop(conv_id: str) -> dict[str, bool]:
    """Stops what it is doing; the next message goes on in the same conversation."""
    conv = _get(conv_id)
    _stop(conv)
    conv.emit({"kind": "stopped"})
    return {"ok": True}


@router.get("/{conv_id}/events")
async def events(conv_id: str, after: int = 0) -> StreamingResponse:
    """Server-sent events from index `after` on (a reconnect replays what it missed)."""
    import asyncio

    conv = _get(conv_id)

    async def stream():
        i = after
        while CONVERSATIONS.get(conv_id) is conv:
            conv.used = time.monotonic()  # a panel listening: its window is open
            while i < len(conv.events):
                yield f"data: {json.dumps({'i': i, **conv.events[i]})}\n\n"
                i += 1
            await asyncio.sleep(0.1)

    return StreamingResponse(stream(), media_type="text/event-stream")


class ApproveBody(BaseModel):
    id: str
    allow: bool
    session: bool = False  # and the same again in this conversation without asking
    all_edits: bool = False  # and every edit after it: the mode becomes "edit automatically"
    always: bool = False  # a command on the person's machine, for good: kept there, by that machine (the core's remote.py)


@router.post("/{conv_id}/approve")
def approve(conv_id: str, body: ApproveBody) -> dict[str, bool]:
    conv = _get(conv_id)
    ask = conv.pending.get(body.id)
    if ask is None or ask["method"] == "item/tool/requestUserInput" or conv.client is None:
        raise http_error(404, "codex.nothingWaiting")
    conv.pending.pop(body.id, None)
    if body.allow and body.all_edits and conv.mode == "ask":
        conv.mode = "edits"
        conv.emit({"kind": "mode", "mode": "edits"})
    conv.client.respond(ask["rid"], _answer(ask["method"], body.allow, ask["params"], body.session))
    conv.emit({"kind": "decided", "id": body.id, "allow": body.allow})
    return {"ok": True}


class AnswerBody(BaseModel):
    id: str
    answers: dict[str, list[str]]  # question id → the options picked, or what the user wrote


@router.post("/{conv_id}/answer")
def answer(conv_id: str, body: AnswerBody) -> dict[str, bool]:
    """The user's answers to the questions of the plan mode."""
    conv = _get(conv_id)
    ask = conv.pending.get(body.id)
    if ask is None or ask["method"] != "item/tool/requestUserInput" or conv.client is None:
        raise http_error(404, "codex.nothingWaiting")
    conv.pending.pop(body.id, None)
    conv.client.respond(ask["rid"], {"answers": {k: {"answers": v} for k, v in body.answers.items()}})
    conv.emit({"kind": "answered", "id": body.id, "answers": body.answers})
    return {"ok": True}
