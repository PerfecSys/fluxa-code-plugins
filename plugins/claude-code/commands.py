"""Which commands the assistant (Claude Code) runs without asking — the editor's side of
Claude Code's permissions: its hook asks the editor before every command.

- A command that only reads, inside the workspace, runs: `ls`, `cat`, `grep`, `head`,
  `sed -n '1,80p'`, `git status`… chained with pipes, `&&` or `;`, with errors sent to
  /dev/null. Anything else — a write, a redirection to a file, a variable, a
  substitution, a path outside — is asked.
- "Always allow" remembers a command's program and subcommand (`git status`,
  `python -m pytest`), and only where those decide what it does: never for programs
  whose arguments can do anything (`sed`, `find`, `rm`, `bash`, `python -c`...).

`posix=True`: the paths are Linux paths seen from Windows (Claude Code runs inside WSL,
the editor on Windows): they are compared as text, with no filesystem to resolve them
on, and `~` counts as outside.
"""

import posixpath
import re
import shlex
from pathlib import Path, PurePath, PurePosixPath

OPERATORS = frozenset({"|", "&&", "||", ";"})
EXPANSION = re.compile(r"[$`\n]")  # variables, substitutions, several lines: asked
# arguments decide what these do: never allowed for good, whatever the first words
ANYTHING = frozenset({
    "rm", "rmdir", "mv", "cp", "dd", "ln", "chmod", "chown", "chgrp", "truncate", "shred", "tee",
    "sudo", "su", "doas", "sh", "bash", "zsh", "fish", "dash", "eval", "exec", "env", "xargs",
    "nohup", "time", "timeout", "watch", "find", "sed", "awk", "gawk", "perl", "ruby", "node",
    "npx", "npm", "pnpm", "yarn", "pip", "pip3", "uv", "uvx", "curl", "wget", "ssh", "scp",
    "rsync", "kill", "pkill", "killall", "docker", "podman", "crontab", "systemctl", "make",
    "powershell", "pwsh", "cmd",
})
SED_PRINT = re.compile(r"^(\d+|\$)(,(\d+|\$))?p$")  # sed -n '1,80p': print lines, nothing else
FIND_ACTS = frozenset({"-exec", "-execdir", "-ok", "-okdir", "-delete", "-fprint", "-fprint0",
                       "-fprintf", "-fls"})
GIT_READS = frozenset({"status", "diff", "log", "show", "blame", "ls-files", "rev-parse"})
SUBCOMMAND = re.compile(r"^[A-Za-z][\w-]*$")


def _tokens(command: str) -> list[str] | None:
    if EXPANSION.search(command):
        return None
    lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    try:
        return list(lexer)
    except ValueError:  # an unclosed quote
        return None


def _segments(tokens: list[str]) -> list[list[str]] | None:
    """The commands of a pipeline or a chain; None if it redirects anywhere but /dev/null
    (or to another stream), reads a here-document, groups or runs in the background."""
    segments, current, i = [], [], 0
    while i < len(tokens):
        t = tokens[i]
        if t in OPERATORS:
            segments.append(current)
            current = []
        elif t in (">", ">>", "&>"):
            if tokens[i + 1:i + 2] != ["/dev/null"]:
                return None
            if current and current[-1].isdigit():  # 2>/dev/null
                current.pop()
            i += 1
        elif t == ">&":
            if not tokens[i + 1:i + 2] or not tokens[i + 1].isdigit():
                return None
            if current and current[-1].isdigit():  # 2>&1
                current.pop()
            i += 1
        elif not t.strip("()<>&|;"):  # any other punctuation: <, <<, (, ), &
            return None
        else:
            current.append(t)
        i += 1
    segments.append(current)
    return segments if all(segments) else None


def _program(word: str) -> str:
    return PurePosixPath(word.replace("\\", "/")).name


def _only_reads(words: list[str]) -> bool:
    """This one command (no operators) only reads."""
    program, args = _program(words[0]), words[1:]
    flags = [a for a in args if a.startswith("-")]
    plain = [a for a in args if not a.startswith("-")]
    match program:
        case ("ls" | "cat" | "head" | "tail" | "wc" | "grep" | "egrep" | "fgrep" | "pwd" | "which"
              | "file" | "stat" | "tree" | "du" | "df" | "cut" | "tr" | "nl" | "diff" | "echo"
              | "printf" | "basename" | "dirname" | "realpath" | "readlink" | "date" | "true"
              | "column" | "jq" | "cd"):
            return program != "cd" or len(args) <= 1
        case "rg":
            return not any(f.startswith("--pre") for f in flags)
        case "sort":
            return not any(f.startswith(("-o", "--output")) for f in flags)
        case "uniq":
            return len(plain) <= 1  # a second name is the file it writes
        case "find":
            return not FIND_ACTS & set(args)
        case "sed":
            return ("-n" in flags and set(flags) <= {"-n", "-E", "-r"} and bool(plain)
                    and SED_PRINT.match(plain[0]) is not None)
        case "git":
            return bool(args) and args[0] in GIT_READS and not any(
                f.startswith("--output") for f in flags)
        case _:
            return False


def _paths(words: list[str]) -> list[str]:
    """The arguments that name files: with a slash, a ~ or a leading dot (a --flag=value too)."""
    found = []
    for w in words[1:]:
        value = w.split("=", 1)[1] if w.startswith("-") and "=" in w else w
        if not value.startswith("-") and ("/" in value or value.startswith(("~", "."))):
            found.append(value)
    return found


def _where(here: PurePath, p: str, posix: bool) -> PurePath:
    """Where `p` points, from `here`."""
    if posix:
        if p.startswith("~"):
            return PurePosixPath("/~")  # someone's home: outside
        return PurePosixPath(posixpath.normpath(posixpath.join(str(here), p)))
    return (Path(here) / Path(p).expanduser()).resolve()


def _inside(path: PurePath, roots: tuple[PurePath, ...]) -> bool:
    return any(path == r or path.is_relative_to(r) for r in roots)


def _start(cwd: PurePath, posix: bool) -> PurePath:
    return PurePosixPath(posixpath.normpath(str(cwd))) if posix else Path(cwd).resolve()


def read_only(command: str, cwd: PurePath, roots: tuple[PurePath, ...], posix: bool = False) -> bool:
    """Only reads, and only inside `roots` (the workspace)."""
    tokens = _tokens(command)
    segments = _segments(tokens) if tokens else None
    if not segments:
        return False
    here = _start(cwd, posix)
    for words in segments:
        if "=" in words[0] or not _only_reads(words):  # FOO=bar cmd: an environment change
            return False
        for p in _paths(words):
            if not _inside(_where(here, p, posix), roots):
                return False
        if _program(words[0]) == "cd":
            here = _where(here, words[1], posix) if len(words) > 1 else PurePosixPath("/~")
            if not _inside(here, roots):
                return False
    return True


def outside(command: str, cwd: PurePath, roots: tuple[PurePath, ...], posix: bool = False) -> list[str]:
    """The files a command names outside `roots` — shown when it asks, so a command that
    reaches beyond the workspace does not pass unnoticed."""
    tokens = _tokens(command) or []
    here, found = _start(cwd, posix), []
    for words in _segments(tokens) or [tokens]:
        if not words:
            continue
        targets = _paths(words) + (words[1:2] if _program(words[0]) == "cd" else [])
        for p in dict.fromkeys(targets):
            where = _where(here, p, posix)
            if not _inside(where, roots) and str(where) != "/dev/null":
                found.append(str(where))
        if _program(words[0]) == "cd" and len(words) > 1:
            here = _where(here, words[1], posix)
    return list(dict.fromkeys(found))


def command_prefix(command: str) -> str | None:
    """What "always allow" remembers of a command: the program and its subcommand
    (`git status`, `python -m pytest`) — not its arguments. None: a chain, a pipe, a
    redirection, a substitution, or a program whose arguments can do anything."""
    tokens = _tokens(command)
    if not tokens or any(t in OPERATORS or not t.strip("()<>&|;") for t in tokens):
        return None
    program = _program(tokens[0])
    if program in ANYTHING or "=" in tokens[0]:
        return None
    if program.startswith("python"):  # only `python -m module`: -c or a script can do anything
        module = tokens[2] if len(tokens) > 2 else ""
        if tokens[1:2] != ["-m"] or not re.fullmatch(r"\w[\w.]*", module):
            return None
        head, rest = tokens[:3], tokens[3:]
    else:
        head, rest = tokens[:1], tokens[1:]
    if rest and SUBCOMMAND.match(rest[0]):
        head = [*head, rest[0]]
    return shlex.join(head)


def allowed_for_good(command: str, prefixes: list[str], cwd: PurePath,
                     roots: tuple[PurePath, ...], posix: bool = False) -> bool:
    """The command starts with a prefix the user allowed for good, is a plain command, and
    names no file outside `roots`."""
    if command_prefix(command) is None:
        return False
    words = _tokens(command) or []
    here = _start(cwd, posix)
    if any(not _inside(_where(here, p, posix), roots) for p in _paths(words)):
        return False
    return any((want := shlex.split(p)) and words[:len(want)] == want for p in prefixes)
