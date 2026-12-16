"""Which commands the assistant runs without asking (commands.py): what only reads
inside the workspace runs; everything else — and every way around it — is asked."""

from pathlib import Path, PurePosixPath

import pytest

import main  # noqa: F401 — loads the plugins (ce_plugins.*)
from ce_plugins.claude_code.commands import allowed_for_good, command_prefix, outside, read_only  # noqa: E402

PY = "/venv/bin/python"


@pytest.fixture
def ws(tmp_path):
    (tmp_path / "ws" / "apps" / "loja").mkdir(parents=True)
    (tmp_path / "pkg").mkdir()
    return tmp_path / "ws", (tmp_path / "ws", tmp_path / "pkg")


@pytest.mark.parametrize("command", [
    "ls",
    "ls -la apps/loja",
    "cat apps/loja/app.toml",
    "wc -l apps/loja/*/form.yaml && ls forms 2>/dev/null",
    "grep -rn 'def f' apps | head -20",
    "sed -n '1,80p' apps/loja/app.toml",
    "sed -n 5p apps/loja/app.toml",
    "find apps -name '*.yaml' | sort | uniq -c",
    "git status --short; git diff apps",
    "cd apps && ls loja",
    "ls 2>&1 | wc -l",
])
def test_what_only_reads_inside_runs(ws, command):
    cwd, roots = ws
    assert read_only(command, cwd, roots)


def test_python_never_only_reads(ws):
    cwd, roots = ws
    assert not read_only(f"{PY} -m pytest", cwd, roots)
    assert not read_only(f"{PY} script.py", cwd, roots)


@pytest.mark.parametrize("command", [
    "cat ~/.ssh/id_rsa",  # outside the workspace
    "cat ../secret.txt",
    "grep -r x /etc",
    "grep --file=/etc/passwd x apps",
    "cd .. && ls",
    "cd /tmp && cat x",
    "ls $HOME",  # expansions: asked
    "cat `echo /etc/passwd`",
    "echo $(id)",
    "cat apps/x > apps/y",  # writes
    "ls >> log.txt",
    "sort -o apps/x apps/y",
    "uniq apps/a apps/b",
    "sed -i 's/a/b/' apps/loja/app.toml",
    "sed -n 'w out' apps/loja/app.toml",
    "sed -n '1p;e rm -rf x' apps/loja/app.toml",
    "find apps -delete",
    "find apps -exec rm {} ;",
    "rg --pre ./x.sh foo",
    "git push",
    "git branch -D main",
    "git diff --output=x",
    f"{PY} -c 'import os'",
    "rm -rf apps",
    "ls; rm -rf apps",
    "ls && (rm -rf apps)",
    "cat < /etc/passwd",
    "ls &",
    "FOO=bar ls",
    "cat 'unclosed",
    "ls\nrm -rf apps",
])
def test_everything_else_is_asked(ws, command):
    cwd, roots = ws
    assert not read_only(command, cwd, roots)


def test_a_symlink_out_of_the_workspace_is_outside(ws, tmp_path):
    cwd, roots = ws
    (tmp_path / "outside.txt").write_text("x")
    try:
        (cwd / "link.txt").symlink_to(tmp_path / "outside.txt")
    except OSError:  # Windows, without the right to make symlinks (developer mode)
        pytest.skip("can't make a symlink here")
    assert not read_only("cat ./link.txt", cwd, roots)


@pytest.mark.parametrize(("command", "prefix"), [
    (f"{PY} -m pytest -q tests", f"{PY} -m pytest"),
    ("git status --short", "git status"),
    ("ls apps/loja", "ls"),
    ("echo hi", "echo hi"),
    ("sed -n '1,80p' x", None),  # its arguments decide what it does
    ("find . -name x", None),
    ("rm x", None),
    (f"{PY} -c 'print(1)'", None),
    (f"{PY} script.py", None),
    ("bash -c 'ls'", None),
    ("ls && rm -rf apps", None),
    ("ls > x", None),
    ("ls $X", None),
])
def test_always_allow_remembers_program_and_subcommand(command, prefix):
    assert command_prefix(command) == prefix


def test_allowed_for_good_still_stays_inside(ws):
    cwd, roots = ws
    allowed = ["git log", f"{PY} -m pytest"]
    assert allowed_for_good(f"{PY} -m pytest -q tests", allowed, cwd, roots)
    assert allowed_for_good("git log --oneline -5", allowed, cwd, roots)
    assert not allowed_for_good("git log -- /etc/passwd", allowed, cwd, roots)
    assert not allowed_for_good("git push", allowed, cwd, roots)
    assert not allowed_for_good("git log && rm -rf apps", allowed, cwd, roots)
    assert Path(cwd).exists()


def test_what_a_command_names_outside_is_listed(ws, tmp_path):
    cwd, roots = ws
    assert outside("ls apps && cat apps/loja/app.toml 2>/dev/null", cwd, roots) == []
    assert outside("diff -r ../trabalho2 apps", cwd, roots) == [str(tmp_path / "trabalho2")]
    assert outside("cd .. && ls ./other", cwd, roots) == [str(tmp_path), str(tmp_path / "other")]
    assert outside("rm -rf ~/x", cwd, roots) == [str(Path.home() / "x")]


def test_linux_paths_seen_from_windows_are_compared_as_text():
    """Claude Code inside WSL, the editor on Windows: nothing to resolve the paths on."""
    cwd = PurePosixPath("/home/ana/proj")
    roots = (cwd,)
    assert read_only("cat src/a.py && ls ./docs 2>/dev/null", cwd, roots, posix=True)
    assert read_only("cd src && grep -rn x .", cwd, roots, posix=True)
    assert not read_only("cat ../outro/a.py", cwd, roots, posix=True)
    assert not read_only("cat ~/proj/a.py", cwd, roots, posix=True)  # someone's home: outside
    assert not read_only("cd /etc && cat passwd", cwd, roots, posix=True)
    assert allowed_for_good("git log -3", ["git log"], cwd, roots, posix=True)
    assert not allowed_for_good("git log -- /etc/passwd", ["git log"], cwd, roots, posix=True)
