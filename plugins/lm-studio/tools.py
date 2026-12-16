"""Tool definitions the model can call during an agentic chat turn.

`list_dir` and `read_file` are read-only and executed immediately by the
backend. `write_file` is never executed automatically — the chat loop pauses
and hands the proposal to the frontend, which only calls the real
`PUT /api/fs/file` endpoint once the user approves it.
"""

from fastapi import HTTPException

from routers.fs import IGNORED_DIRS, _max_read_bytes, _mtime, _resolve_within_root, decode_text

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "list_dir",
            "description": "List files and folders inside a directory of the open workspace.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": 'Path relative to the workspace root. Use "" for the root.',
                    },
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read the full text content of a file in the open workspace.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Path relative to the workspace root."},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": (
                "Propose creating a new file or overwriting an existing one in the workspace. "
                "This does NOT write to disk immediately — the user is shown a diff and must "
                "approve it first. You may call this several times in one turn to scaffold "
                "multiple files at once; they are reviewed together."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Path relative to the workspace root."},
                    "content": {"type": "string", "description": "Full new content of the file."},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_command",
            "description": (
                "Propose running a shell command in the workspace root (e.g. 'npm install', "
                "'git init', 'python -m pytest'). This does NOT run immediately — the user must "
                "approve it first. The tool result contains the exit code and combined "
                "stdout/stderr, which you should read before deciding what to do next."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "The shell command to run."},
                },
                "required": ["command"],
            },
        },
    },
]

READ_ONLY_TOOLS = {"list_dir", "read_file"}
WRITE_TOOLS = {"write_file"}
# Tools that must never run without explicit human approval.
APPROVAL_TOOLS = {"write_file", "run_command"}


def execute_read_only_tool(name: str, args: dict) -> dict:
    try:
        if name == "list_dir":
            rel = args.get("path", "") or ""
            target = _resolve_within_root(rel)
            if not target.is_dir():
                return {"error": f"Not a directory: {rel}"}
            entries = []
            for entry in sorted(target.iterdir(), key=lambda p: (p.is_file(), p.name.lower())):
                if entry.name in IGNORED_DIRS or entry.name.startswith("."):
                    continue
                entries.append({"name": entry.name, "type": "dir" if entry.is_dir() else "file"})
            return {"entries": entries}

        if name == "read_file":
            rel = args.get("path", "") or ""
            target = _resolve_within_root(rel)
            if not target.is_file():
                return {"error": f"File not found: {rel}"}
            if target.stat().st_size > _max_read_bytes():
                return {"error": "File too large to read."}
            # the editor's rule (text_files.py): a Windows-1252 file is text, as in the editor
            content, _ = decode_text(target.read_bytes())
            if content is None:
                return {"error": "Binary file, cannot read as text."}
            return {"content": content}

        return {"error": f"Unknown tool: {name}"}
    except HTTPException as err:
        return {"error": err.detail}


def existing_file(path: str) -> dict:
    """What a write proposal replaces, as the editor reads it: `oldContent` (None: a new file),
    its `encoding` — the approved text goes back in it, a Windows-1252 file stays Windows-1252 —
    and the `mtime` it was read at, so that approving doesn't write over a change made since
    (PUT /api/fs/file answers 409). A binary file, or one too large to read, is `unreadable`:
    there is nothing to show as a diff, and it isn't a new file."""
    try:
        target = _resolve_within_root(path or "")
    except HTTPException:
        return {"oldContent": None, "encoding": "utf-8", "mtime": None}
    mtime = _mtime(target) if target.is_file() else None  # before the text, as the editor does
    if mtime is None:
        return {"oldContent": None, "encoding": "utf-8", "mtime": None}
    try:
        if target.stat().st_size > _max_read_bytes():
            raise OSError
        content, encoding = decode_text(target.read_bytes())
    except OSError:
        content, encoding = None, ""
    if content is None:
        return {"oldContent": None, "encoding": "utf-8", "mtime": mtime, "unreadable": True}
    return {"oldContent": content, "encoding": encoding, "mtime": mtime}
