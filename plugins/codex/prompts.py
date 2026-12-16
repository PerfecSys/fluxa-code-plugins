"""Prompts and skills for Codex: what the panel lists, and what /name in the prompt box becomes.

- The project's: its prompts, Markdown files in .codex/prompts/ — and Claude Code's commands in
  .claude/commands/, the same kind of file — (the editor expands them: Codex has no commands of
  its own), and its skills, where Codex finds them (.agents/skills/, .codex/skills/).
- The user's: the prompts in Codex's own folder (~/.codex/prompts) and the skills Codex finds for
  the user; Codex's own skills (system) too, in the / list.
- The plugins': their skills — given to Codex as extra roots (skills/extraRoots/set) — and their
  commands (the Bíblia's /biblia:estudo), expanded by the editor as the project's.

A prompt used goes expanded (prompt_files.expand: what was typed after /name in place of
$ARGUMENTS); a skill goes as Codex's own skill input, named in the text as $name. A .skill (the
zip Claude makes) installs in the project's .agents/skills/ or in the user's ~/.codex/skills/.
"""

import json
import re
import shutil
from pathlib import Path, PureWindowsPath
from typing import Any, Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel

import prompt_files
from i18n import http_error, language
from routers.fs import _resolve_within_root, _workspace_root
from wsl_utils import wsl_target

from .codex import CodexError, Where, _local, _relative, client, where

router = APIRouter()

USE = re.compile(r"^/(\S+)(?:\s+(.*))?$", re.S)  # /name and what comes after it


def seen_path(w: Where, path: Path) -> str | None:
    """One of the editor's paths as Codex sees it: in a WSL distro, C:\\x is /mnt/c/x and the
    distro's own UNC path is its Linux path. None when it can't be reached from there."""
    if not w.wsl:
        return str(path)
    target = wsl_target(str(path))
    if target:
        return target[1] if target[0].lower() == w.distro.lower() else None
    win = PureWindowsPath(path)
    if len(win.drive) != 2 or win.drive[1] != ":":
        return None
    return f"/mnt/{win.drive[0].lower()}{win.as_posix()[2:]}"


def _plugins(w: Where) -> list[tuple[Any, Path, str | None]]:
    """The plugins switched on that bring prompts or skills: (plugin, its folder, its skills
    folder as Codex sees it)."""
    import plugins as plugin_host  # here: plugins imports the routers
    out = []
    for plugin, folder in plugin_host.claude_plugin_sources():
        skills = folder / "skills"
        out.append((plugin, folder, seen_path(w, skills) if skills.is_dir() else None))
    return out


def _prefix(plugin: Any, folder: Path) -> str:
    """How its prompts are named, <prefix>:<name>: its Claude plugin's name, as Codex names its skills."""
    try:
        meta = json.loads((folder / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
        return str(meta.get("name") or plugin.id)
    except (OSError, ValueError, AttributeError):
        return plugin.id


def _commands(folder: Path, source: str, workspace: Path | None = None) -> list[dict[str, Any]]:
    """The prompts (*.md) of a folder, for the interface's language."""
    out = []
    for f in sorted(folder.rglob("*.md")) if folder.is_dir() else []:
        shown = f.relative_to(workspace).as_posix() if workspace else None
        if p := prompt_files.entry(f, f.stem, source, shown):
            out.append({**p, "kind": "prompt", "_file": f})
    return out


def _localized(w: Where, path: str | None) -> str | None:
    """The skill's description in the interface's language (description-en in its SKILL.md, as
    Claude Code's listing shows it), when it has one: Codex gives only the plain one."""
    if not path:
        return None
    try:
        meta, _ = prompt_files.front_matter(_local(w, path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return None
    ui = language()
    return meta.get(f"description-{ui}") or meta.get(f"description-{ui.split('-')[0]}")


def _skill(s: dict[str, Any], source: str, w: Where) -> dict[str, Any]:
    face = s.get("interface") or {}
    text = (_localized(w, s.get("path")) or face.get("shortDescription") or s.get("shortDescription")
            or s.get("description") or "")
    shown = _relative(w, s.get("path")) if source == "workspace" else None
    return {"name": s["name"], "description": text[:200], "hint": "", "source": source, "path": shown,
            "lang": "", "kind": "skill", "_skill": s.get("path")}


def catalog(w: Where) -> list[dict[str, Any]]:
    """Everything / offers, the project's first; a name found twice: the first wins."""
    c = client(w)
    plugins = _plugins(w)
    roots = [seen for _, _, seen in plugins if seen]
    try:
        c.request("skills/extraRoots/set", {"extraRoots": roots})
        answer = c.request("skills/list", {"cwds": [w.seen], "forceReload": True})
    except CodexError:
        answer = {}
    skills = [s for entry in answer.get("data") or [] for s in entry.get("skills") or [] if s.get("enabled", True)]

    def of_plugin(s: dict[str, Any]) -> Any:
        path = (s.get("path") or "").replace("\\", "/")
        return next((plugin for plugin, _, seen in plugins if seen and path.startswith(seen.replace("\\", "/") + "/")), None)

    home = _local(w, c.home) if c.home else None
    found: dict[str, dict[str, Any]] = {}

    def add(entries):
        for p in entries:
            found.setdefault(p["name"], p)

    add(_commands(w.folder / ".codex" / "prompts", "workspace", w.folder))
    # Claude Code's commands of the project work here too, expanded the same way (a book's method,
    # which the Livro extension writes in .claude/commands/); Codex's own win a name found twice
    add(_commands(w.folder / ".claude" / "commands", "workspace", w.folder))
    add(_skill(s, "workspace", w) for s in skills if s.get("scope") == "repo")
    add(_commands(home / "prompts", "user") if home else [])
    add(_skill(s, "user", w) for s in skills if s.get("scope") == "user" and of_plugin(s) is None)
    add(_skill(s, "codex", w) for s in skills if s.get("scope") in ("system", "admin"))
    for plugin, folder, _ in plugins:  # the plugins': as Claude Code names them, <plugin>:<name>
        name = plugin.manifest.get("name") or plugin.id
        mine = [_skill(s, "plugin", w) for s in skills if of_plugin(s) is plugin]
        for p in _commands(folder / "commands", "plugin"):
            mine.append({**p, "name": f"{_prefix(plugin, folder)}:{p['name']}"})
        add({**p, "plugin": plugin.id, "pluginName": name} for p in mine)
    return list(found.values())


def _public(p: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in p.items() if not k.startswith("_")}


def resolve(w: Where, text: str) -> tuple[str, list[dict[str, Any]]]:
    """What Codex gets for what the user typed: a prompt (/name …) expanded, a skill as Codex's
    own input — else the text as it is."""
    m = USE.match(text)
    if not m:
        return text, []
    name, args = m.group(1), m.group(2) or ""
    p = next((p for p in catalog(w) if p["name"] == name), None)
    if p is None:
        return text, []
    if p["kind"] == "skill":
        return f"${name} {args}".strip(), [{"type": "skill", "name": name, "path": p["_skill"]}]
    try:
        body = prompt_files.front_matter(p["_file"].read_text(encoding="utf-8"))[1]
    except (OSError, UnicodeDecodeError):
        return text, []
    return prompt_files.expand(body, args), []


@router.get("/prompts")
def list_prompts() -> dict[str, Any]:
    return {"prompts": [_public(p) for p in catalog(where(_workspace_root()))]}


class PromptBody(BaseModel):
    name: str


@router.post("/prompts")
def new_prompt(body: PromptBody) -> dict[str, str]:
    """A new prompt: .codex/prompts/<name>.md, to be written in the editor."""
    name = body.name.strip().lower().removeprefix("/")
    if not prompt_files.PROMPT_NAME.match(name):
        raise http_error(400, "codex.promptName")
    workspace = _workspace_root()
    path = workspace / ".codex" / "prompts" / f"{name}.md"
    if path.exists():
        raise http_error(409, "codex.promptExists", name=name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(prompt_files.NEW_PROMPT[language()].format(name=name), encoding="utf-8")
    return {"path": path.relative_to(workspace).as_posix()}


@router.post("/prompts/starters")
def starter_prompts() -> dict[str, list[str]]:
    """Example prompts, as files the user can change (one already there stays)."""
    folder = _workspace_root() / ".codex" / "prompts"
    folder.mkdir(parents=True, exist_ok=True)
    written = []
    for name, text in prompt_files.STARTERS[language()].items():
        path = folder / f"{name}.md"
        if not path.exists():
            path.write_text(text, encoding="utf-8")
            written.append(name)
    return {"written": written}


# --- a .skill into Codex's skills ---------------------------------------------------------

def _read_skill(data: bytes) -> tuple[str, str, dict[str, bytes]]:
    try:
        return prompt_files.read_skill(data)
    except prompt_files.SkillError as e:
        raise http_error(400, f"codex.{e.code}", **e.params) from None


def _skill_folders(w: Where) -> dict[str, Path | None]:
    """Where a skill goes: the user's — Codex's own folder where it runs for this workspace (a
    WSL folder: the distro's) — or this project's only (.agents/skills, where Codex finds it)."""
    try:
        home = client(w).home
    except Exception:  # noqa: BLE001 — no Codex here: only the project's
        home = None
    return {"user": _local(w, home) / "skills" if home else None, "workspace": w.folder / ".agents" / "skills"}


async def _skill_data(request: Request, path: str | None) -> bytes:
    """The .skill: a file in the workspace (`path`), else the request's body (one picked on the computer)."""
    if not path:
        return await request.body()
    file = _resolve_within_root(path)
    if not file.is_file():
        raise http_error(404, "fs.notFound")
    if file.stat().st_size > prompt_files.SKILL_LIMIT:
        raise http_error(400, "codex.skillTooBig")
    return file.read_bytes()


@router.post("/skills/inspect")
async def inspect_skill(request: Request, path: str | None = None) -> dict[str, Any]:
    """What the .skill is, and where it's installed already."""
    name, description, _ = _read_skill(await _skill_data(request, path))
    folders = _skill_folders(where(_workspace_root()))
    return {"name": name, "description": prompt_files.gist(description),
            "installed": {k: bool(f and (f / name / "SKILL.md").is_file()) for k, f in folders.items()}}


@router.post("/skills/install")
async def install_skill(request: Request, scope: Literal["user", "workspace"], path: str | None = None,
                        replace: bool = False) -> dict[str, Any]:
    """Unpacks the .skill into skills/<name>/ — the user's or the project's."""
    name, _, files = _read_skill(await _skill_data(request, path))
    base = _skill_folders(where(_workspace_root()))[scope]
    if base is None:
        raise http_error(400, "codex.skillNoHome")
    target = base / name
    if target.exists() and not replace:
        raise http_error(409, "codex.skillExists", name=name)
    staging = base / f".{name}.novo"
    shutil.rmtree(staging, ignore_errors=True)
    for rel, data in files.items():
        out = staging / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(data)
    shutil.rmtree(target, ignore_errors=True)
    staging.rename(target)
    return {"name": name, "scope": scope}
