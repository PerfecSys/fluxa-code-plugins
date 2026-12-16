"""The Claude Code plugin: Claude Code's conversation on screen, and every change it wants
to make asked in the editor first. test_fake_claude.py plays Claude Code (the real one
would spend the user's subscription); its hook answers through files, as the real one does."""

import io
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path, PurePosixPath, PureWindowsPath

import pytest
from fastapi.testclient import TestClient

import config_store
from main import app  # loads the plugins
from ce_plugins.claude_code import agent as agent_router, settings  # noqa: E402 — the plugin's modules

FAKE = Path(__file__).with_name("test_fake_claude.py")


@pytest.fixture
def ide(tmp_path, monkeypatch):
    monkeypatch.setattr(config_store, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(agent_router, "SPOOL", tmp_path / "spool")
    workspace = tmp_path / "ws"
    workspace.mkdir()
    config_store.save_config({"workspaceRoot": str(workspace)})
    fake = tmp_path / "claude"
    if os.name == "nt":  # Windows runs no #! script: the fake goes through this Python itself
        launch = agent_router._args
        monkeypatch.setattr(agent_router, "_args", lambda w, args, env: launch(w, args, env)
                            if w.wsl else [sys.executable, str(FAKE), *args])
        fake = FAKE
    else:
        fake.write_text(f"#!/bin/sh\nexec {sys.executable} {FAKE} \"$@\"\n")
        fake.chmod(0o755)
    monkeypatch.setenv("CE_CLAUDE", str(fake))
    with TestClient(app) as client:
        yield client, workspace


def _wait(agent_id: str, kind: str, count: int = 1, timeout: float = 20) -> list[dict]:
    """The events of the conversation once `count` of `kind` have arrived."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        events = agent_router.AGENTS[agent_id].events
        if sum(e["kind"] == kind for e in events) >= count:
            return list(events)
        time.sleep(0.05)
    raise AssertionError(f"no {kind} event: {agent_router.AGENTS[agent_id].events}")


def _log(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_the_diff_of_a_windows_1252_file_shows_what_was_there(ide):
    """A file Excel saved (Windows-1252, CRLF): the panel's diff has its text, as the editor
    reads it — not an empty «before», as if the file were new."""
    client, workspace = ide
    (workspace / "nomes.csv").write_bytes("nome\r\nJoão\r\n".encode("cp1252"))
    aid = client.post("/api/plugins/claude-code/start", json={}).json()["id"]
    client.post(f"/api/plugins/claude-code/{aid}/send", json={"text": "write nomes.csv x"})
    ask = next(e for e in _wait(aid, "approval") if e["kind"] == "approval")
    assert ask["name"] == "Write" and ask["before"] == "nome\nJoão\n"
    client.post(f"/api/plugins/claude-code/{aid}/approve", json={"id": ask["id"], "allow": False})
    _wait(aid, "done")


def test_an_edit_waits_for_the_user_and_happens_only_if_allowed(ide):
    client, workspace = ide
    found = client.get("/api/plugins/claude-code/available").json()
    assert found["claude"] and found["version"] == "9.9.9 (Claude Code)" and found["wsl"] is None
    assert found["auth"]["loggedIn"] is True
    aid = client.post("/api/plugins/claude-code/start", json={}).json()["id"]
    assert client.post(f"/api/plugins/claude-code/{aid}/send", json={"text": "write a.txt oi"}).json()["ok"]
    ask = next(e for e in _wait(aid, "approval") if e["kind"] == "approval")
    assert ask["name"] == "Write" and ask["path"] == "a.txt" and ask["before"] == ""
    assert not (workspace / "a.txt").exists()  # nothing happens before the answer
    assert client.post(f"/api/plugins/claude-code/{aid}/send", json={"text": "x"}).status_code == 409
    client.post(f"/api/plugins/claude-code/{aid}/approve", json={"id": ask["id"], "allow": True})
    events = _wait(aid, "done")
    assert (workspace / "a.txt").read_text() == "oi"
    assert [e["kind"] for e in events] == ["user", "session", "tool", "approval", "decided",
                                           "tool_result", "delta", "text", "done"]
    client.post(f"/api/plugins/claude-code/{aid}/send", json={"text": "write b.txt nao"})
    ask = [e for e in _wait(aid, "approval", 2) if e["kind"] == "approval"][-1]
    client.post(f"/api/plugins/claude-code/{aid}/approve", json={"id": ask["id"], "allow": False})
    result = [e for e in _wait(aid, "done", 2) if e["kind"] == "tool_result"][-1]
    assert result["error"] and "said no" in result["text"]
    assert not (workspace / "b.txt").exists()

@pytest.mark.skipif(os.name == "nt", reason="the launcher of the test is a shell script")
def test_where_the_machine_sets_a_launcher_claude_code_starts_through_it(ide, tmp_path, monkeypatch):
    # on a company's server the assistants run as another user (CE_ASSISTANT_RUN): to the plugin
    # it is the same process — here the launcher only notes what it was asked and runs it
    client, workspace = ide
    launcher = tmp_path / "launcher"
    launcher.write_text(f'#!/bin/sh\necho "$@" >> "{tmp_path}/launched"\nshift 2\nexec "$@"\n')
    launcher.chmod(0o755)
    monkeypatch.setenv("CE_ASSISTANT_RUN", f"{launcher} --as assistant")
    agent_router._version.cache_clear()
    assert client.get("/api/plugins/claude-code/available").json()["version"] == "9.9.9 (Claude Code)"
    aid = client.post("/api/plugins/claude-code/start", json={}).json()["id"]
    client.post(f"/api/plugins/claude-code/{aid}/send", json={"text": "write a.txt oi"})
    ask = next(e for e in _wait(aid, "approval") if e["kind"] == "approval")
    client.post(f"/api/plugins/claude-code/{aid}/approve", json={"id": ask["id"], "allow": True})
    _wait(aid, "done")
    assert (workspace / "a.txt").read_text() == "oi"  # the stream, the hook and the edit: as ever
    launched, through = (tmp_path / "launched").read_text(), f"--as assistant {tmp_path}/claude "
    assert f"{through}--version" in launched and f"{through}auth status" in launched  # every start of it
    assert f"{through}-p " in launched  # the conversation's own
    agent_router._version.cache_clear()


def test_outside_the_workspace_asks_and_edits_can_be_allowed_for_good(ide):
    client, workspace = ide
    aid = client.post("/api/plugins/claude-code/start", json={}).json()["id"]
    client.post(f"/api/plugins/claude-code/{aid}/send", json={"text": "write ../fora.txt x"})
    ask = next(e for e in _wait(aid, "approval") if e["kind"] == "approval")
    assert ask["path"] is None and ask["outside"] == [str(workspace.parent / "fora.txt")]
    client.post(f"/api/plugins/claude-code/{aid}/approve", json={"id": ask["id"], "allow": False})
    _wait(aid, "done")
    assert not (workspace.parent / "fora.txt").exists()
    client.post(f"/api/plugins/claude-code/{aid}/send", json={"text": "write c.txt 1"})
    ask = [e for e in _wait(aid, "approval", 2) if e["kind"] == "approval"][-1]
    client.post(f"/api/plugins/claude-code/{aid}/approve", json={"id": ask["id"], "allow": True, "all_edits": True})
    _wait(aid, "done", 2)
    client.post(f"/api/plugins/claude-code/{aid}/send", json={"text": "write d.txt 2"})
    events = _wait(aid, "done", 3)
    assert events[-5]["kind"] == "auto"  # no question this time
    assert (workspace / "d.txt").read_text() == "2"


def test_stop_ends_the_process_and_the_next_message_resumes(ide):
    client, workspace = ide
    aid = client.post("/api/plugins/claude-code/start", json={}).json()["id"]
    client.post(f"/api/plugins/claude-code/{aid}/send", json={"text": "write e.txt 1"})
    _wait(aid, "approval")
    client.post(f"/api/plugins/claude-code/{aid}/stop")
    agent = agent_router.AGENTS[aid]
    assert agent.proc is None and not agent.busy and agent.session_id == "fake-session"
    assert not (workspace / "e.txt").exists()
    client.post(f"/api/plugins/claude-code/{aid}/send", json={"text": "write f.txt 2"})
    ask = [e for e in _wait(aid, "approval", 2) if e["kind"] == "approval"][-1]
    client.post(f"/api/plugins/claude-code/{aid}/approve", json={"id": ask["id"], "allow": True})
    _wait(aid, "done")
    assert (workspace / "f.txt").read_text() == "2"


def test_plan_mode_changes_nothing_but_the_plan(ide, tmp_path, monkeypatch):
    client, workspace = ide
    plans = tmp_path / "home" / ".claude" / "plans"
    monkeypatch.setenv("CE_FAKE_LOG", str(tmp_path / "fake.log"))
    aid = client.post("/api/plugins/claude-code/start", json={"mode": "plan"}).json()["id"]
    client.post(f"/api/plugins/claude-code/{aid}/send", json={"text": "write a.txt x"})
    result = next(e for e in _wait(aid, "done") if e["kind"] == "tool_result")
    assert result["error"] and "plan mode" in result["text"]
    client.post(f"/api/plugins/claude-code/{aid}/send", json={"text": f"write {plans}/p.md # Plano\n- a.txt"})
    plan = next(e for e in _wait(aid, "done", 2) if e["kind"] == "plan")
    assert plan["text"] == "# Plano\n- a.txt"
    client.post(f"/api/plugins/claude-code/{aid}/settings", json={"mode": "ask"})  # approved
    _wait(aid, "mode")
    log = _log(tmp_path / "fake.log")
    argv = log[0]["argv"]
    assert argv[argv.index("--permission-mode") + 1] == "plan"
    assert {"subtype": "set_permission_mode", "mode": "default"} in [
        e["stdin"]["request"] for e in log if e.get("stdin", {}).get("type") == "control_request"]


def test_model_and_mode_change_live_the_effort_with_a_new_process(ide, tmp_path, monkeypatch):
    client, _ = ide
    monkeypatch.setenv("CE_FAKE_LOG", str(tmp_path / "fake.log"))
    aid = client.post("/api/plugins/claude-code/start", json={"model": "sonnet", "effort": "low"}).json()["id"]
    client.post(f"/api/plugins/claude-code/{aid}/send", json={"text": "oi"})
    _wait(aid, "done")
    client.post(f"/api/plugins/claude-code/{aid}/settings", json={"model": "opus", "mode": "edits"})
    client.post(f"/api/plugins/claude-code/{aid}/settings", json={"effort": "high"})
    client.post(f"/api/plugins/claude-code/{aid}/send", json={"text": "de novo"})
    _wait(aid, "done", 2)
    log = _log(tmp_path / "fake.log")
    first, second = [e["argv"] for e in log if "argv" in e]
    assert first[first.index("--model") + 1] == "sonnet" and "--resume" not in first
    requests = [e["stdin"]["request"] for e in log
                if e.get("stdin", {}).get("type") == "control_request"]
    assert {"subtype": "set_model", "model": "opus"} in requests
    assert second[second.index("--effort") + 1] == "high"
    assert second[second.index("--resume") + 1] == "fake-session"
    assert second[second.index("--permission-mode") + 1] == "acceptEdits"


def test_the_plugins_skills_go_to_claude_code_for_this_conversation(ide, tmp_path, monkeypatch):
    client, _ = ide
    monkeypatch.setenv("CE_FAKE_LOG", str(tmp_path / "fake.log"))
    aid = client.post("/api/plugins/claude-code/start", json={}).json()["id"]
    client.post(f"/api/plugins/claude-code/{aid}/send", json={"text": "oi"})
    _wait(aid, "done")
    argv = next(e["argv"] for e in _log(tmp_path / "fake.log") if "argv" in e)
    dirs = [argv[i + 1] for i, a in enumerate(argv) if a == "--plugin-dir"]
    bancos = Path(__file__).resolve().parent.parent / "bancos" / "claude"
    assert str(bancos) in dirs  # the Bancos plugin's skills — nothing written into the project
    assert (bancos / ".claude-plugin" / "plugin.json").is_file()
    assert {p.parent.name for p in (bancos / "skills").glob("*/SKILL.md")} >= {
        "usar-bancos", "oracle", "postgres", "sqlite", "analisar-tabela", "consulta-lenta", "documentar-esquema"}
    assert "--tools" not in argv  # its own tools, as always: no plugin's tool stands in for them


def test_tools_that_stand_in_for_claude_codes_own_switch_those_off(ide, tmp_path, monkeypatch):
    """A hosted editor whose project is on the person's machine: a plugin's tools say which of
    Claude Code's own each replaces ("native"), and Claude Code starts with none of its own."""
    import plugins
    client, _ = ide
    monkeypatch.setenv("CE_FAKE_LOG", str(tmp_path / "fake.log"))
    others = plugins.agent_tools
    monkeypatch.setattr(plugins, "agent_tools", lambda: {**others(), "maquina_ler_arquivo": {
        "name": "maquina_ler_arquivo", "native": "Read", "read_only": True, "description": "", "run": lambda args: ""}})
    aid = client.post("/api/plugins/claude-code/start", json={}).json()["id"]
    client.post(f"/api/plugins/claude-code/{aid}/send", json={"text": "oi"})
    _wait(aid, "done")
    argv = next(e["argv"] for e in _log(tmp_path / "fake.log") if "argv" in e)
    assert argv[argv.index("--tools") + 1] == ""
    told = argv[argv.index("--append-system-prompt") + 1]
    assert "NOT on the machine you run on" in told and "mcp__editor__maquina_ler_arquivo (for Read)" in told


def test_claude_code_is_told_the_interfaces_language(ide, tmp_path, monkeypatch):
    """A person whose interface is in English writes in English in a project, with skills and
    tools, described in Portuguese: without being told, Claude Code answers in Portuguese."""
    client, _ = ide
    monkeypatch.setenv("CE_FAKE_LOG", str(tmp_path / "fake.log"))
    for accept in ("en-US,en;q=0.9", "pt-BR,pt;q=0.9"):
        aid = client.post("/api/plugins/claude-code/start", json={}, headers={"Accept-Language": accept}).json()["id"]
        client.post(f"/api/plugins/claude-code/{aid}/send", json={"text": "oi"}, headers={"Accept-Language": accept})
        _wait(aid, "done")
    english, portuguese = [e["argv"][e["argv"].index("--append-system-prompt") + 1]
                           for e in _log(tmp_path / "fake.log") if "argv" in e]
    assert "interface is in\nEnglish: answer in English, unless the user writes to you in\nanother language" in english
    assert "interface is in\nBrazilian Portuguese: answer in Brazilian Portuguese" in portuguese


def _machine(done: list) -> dict:
    """A hosted editor's tools for a project on the person's machine (the enterprise's maquina
    plugin): each says which of Claude Code's own it replaces, and how its arguments read as it."""
    def tool(name, native, shape, **more):
        return {"name": name, "native": native, "native_input": shape, "description": "",
                "run": lambda args: done.append((name, args)) or "feito", **more}
    return {t["name"]: t for t in (
        tool("maquina_ler_arquivo", "Read", lambda a: {"file_path": a["arquivo"]}, read_only=True),
        tool("maquina_editar_arquivo", "Edit",
             lambda a: {"file_path": a["arquivo"], "old_string": a["de"], "new_string": a["para"]}),
        tool("maquina_escrever_arquivo", "Write", lambda a: {"file_path": a["arquivo"], "content": a["conteudo"]},
             before=lambda a: "como estava\n"),
        tool("maquina_rodar_comando", "Bash", lambda a: {"command": a["comando"]}))}


def _say(client, aid, name: str, args: dict) -> None:
    client.post(f"/api/plugins/claude-code/{aid}/send", json={"text": f"tool mcp__editor__{name} {json.dumps(args)}"})


def test_a_tool_that_stands_in_shows_and_is_ruled_as_the_one_it_replaces(ide, monkeypatch):
    import plugins
    client, workspace = ide
    monkeypatch.setattr(plugins, "agent_tools", lambda: _machine([]))
    aid = client.post("/api/plugins/claude-code/start", json={}).json()["id"]

    _say(client, aid, "maquina_ler_arquivo", {"arquivo": "loja/pedidos.py"})  # reading goes ahead
    events = _wait(aid, "done")
    shown = next(e for e in events if e["kind"] == "tool")
    assert (shown["name"], shown["input"], shown["path"]) == ("Read", {"file_path": "loja/pedidos.py"}, "loja/pedidos.py")
    assert shown["via"] == "mcp__editor__maquina_ler_arquivo"
    assert "approval" not in [e["kind"] for e in events] and "auto" in [e["kind"] for e in events]

    edit = {"arquivo": "loja/pedidos.py", "de": "> 200", "para": ">= 200"}
    _say(client, aid, "maquina_editar_arquivo", edit)  # an edit: the panel's diff, and the call as it was made
    ask = [e for e in _wait(aid, "approval") if e["kind"] == "approval"][-1]
    assert ask["name"] == "Edit" and ask["path"] == "loja/pedidos.py" and ask["outside"] == []
    assert ask["input"] == {"file_path": "loja/pedidos.py", "old_string": "> 200", "new_string": ">= 200"}
    assert ask["via"] == "mcp__editor__maquina_editar_arquivo" and ask["asked"] == edit
    client.post(f"/api/plugins/claude-code/{aid}/approve", json={"id": ask["id"], "allow": True})
    _wait(aid, "done", 2)

    _say(client, aid, "maquina_escrever_arquivo", {"arquivo": "README.md", "conteudo": "novo\n"})
    ask = [e for e in _wait(aid, "approval", 2) if e["kind"] == "approval"][-1]
    assert ask["name"] == "Write" and ask["before"] == "como estava\n"  # read where the project is, for the diff
    client.post(f"/api/plugins/claude-code/{aid}/approve", json={"id": ask["id"], "allow": True})
    _wait(aid, "done", 3)

    _say(client, aid, "maquina_escrever_arquivo", {"arquivo": "../fora.txt", "conteudo": "x"})
    ask = [e for e in _wait(aid, "approval", 3) if e["kind"] == "approval"][-1]
    assert ask["path"] is None and ask["outside"] == ["../fora.txt"] and ask["before"] is None
    client.post(f"/api/plugins/claude-code/{aid}/approve", json={"id": ask["id"], "allow": False})
    _wait(aid, "done", 4)
    assert not (workspace / "loja").exists()  # nothing of it is this machine's


def test_a_command_on_the_persons_machine_always_asks(ide, monkeypatch):
    """`ls` here runs without asking, and so does a command allowed for good: both are read
    against this machine's folders. On the person's machine nothing is known of them — and
    there, nothing runs but by the person's yes."""
    import plugins
    client, _ = ide
    monkeypatch.setattr(plugins, "agent_tools", lambda: _machine([]))
    agent_router.save_settings({"claudeAllow": ["ls"]})
    aid = client.post("/api/plugins/claude-code/start", json={}).json()["id"]
    _say(client, aid, "maquina_rodar_comando", {"comando": "ls"})
    ask = next(e for e in _wait(aid, "approval") if e["kind"] == "approval")
    assert ask["name"] == "Bash" and ask["input"] == {"command": "ls"} and ask["prefix"] is None
    assert ask["asked"] == {"comando": "ls"}
    client.post(f"/api/plugins/claude-code/{aid}/approve", json={"id": ask["id"], "allow": True})
    _wait(aid, "done")


def test_the_plugin_lends_its_reading_of_commands_to_an_editor_whose_assistants_run_elsewhere(ide):
    """The core's remote.py: the hands of a machine whose assistants run on the company's server
    run without asking a command that only reads, or one allowed for good — by this plugin's
    reading of it and its own list, on that machine."""
    import remote
    _, workspace = ide
    (workspace / "src").mkdir(exist_ok=True)
    reader = remote.commands
    assert reader.free("git status --short && ls src | head -5", workspace)
    assert reader.free("cat src/a.py 2>/dev/null", workspace)
    for asks in ("touch x", "python -m unittest", "cat ../fora.txt", "cat ~/.ssh/id_rsa", "echo $HOME",
                 "ls > lista.txt", "env", "git push", "FOO=1 ls"):
        assert not reader.free(asks, workspace), asks

    assert reader.prefix("python -m unittest -q tests") == "python -m unittest"
    assert reader.prefix("python -c 'import os'") is None and reader.prefix("ls | wc -l") is None
    assert reader.always("python -m unittest -q tests") == "python -m unittest"  # "always allow", said there
    assert agent_router.load_settings()["claudeAllow"] == ["python -m unittest"]
    assert reader.free("python -m unittest", workspace) and reader.free("python -m unittest -v tests", workspace)
    assert not reader.free("python -m unittest ../fora", workspace) and not reader.free("python -m pip install x", workspace)
    assert reader.always("rm -rf build") is None and agent_router.load_settings()["claudeAllow"] == ["python -m unittest"]


def test_always_allow_for_a_command_on_the_persons_machine_is_that_machines_to_keep(ide, monkeypatch):
    import plugins
    client, _ = ide
    machine = _machine([])
    machine["maquina_rodar_comando"]["always"] = lambda args: "make" if args["comando"].startswith("make") else None
    monkeypatch.setattr(plugins, "agent_tools", lambda: machine)
    aid = client.post("/api/plugins/claude-code/start", json={}).json()["id"]
    _say(client, aid, "maquina_rodar_comando", {"comando": "make teste"})
    ask = next(e for e in _wait(aid, "approval") if e["kind"] == "approval")
    assert ask["prefix"] == "make"  # what that machine says it would keep: the panel's "always allow make"
    client.post(f"/api/plugins/claude-code/{aid}/approve", json={"id": ask["id"], "allow": True, "always": True})
    _wait(aid, "done")
    assert agent_router.load_settings()["claudeAllow"] == []  # nothing joins this machine's list
    _say(client, aid, "maquina_rodar_comando", {"comando": "make teste"})  # and here it still asks: that machine decides
    ask = [e for e in _wait(aid, "approval", 2) if e["kind"] == "approval"][-1]
    client.post(f"/api/plugins/claude-code/{aid}/approve", json={"id": ask["id"], "allow": True})
    _wait(aid, "done", 2)

    machine["maquina_rodar_comando"]["read_only"] = lambda args: True  # that machine: "this one needs no yes"
    _say(client, aid, "maquina_rodar_comando", {"comando": "make teste"})
    events = _wait(aid, "done", 3)
    assert len([e for e in events if e["kind"] == "approval"]) == 2 and events[-5]["kind"] == "auto"


def test_the_modes_hold_for_the_tools_that_stand_in(ide, monkeypatch):
    import plugins
    client, _ = ide
    monkeypatch.setattr(plugins, "agent_tools", lambda: _machine([]))
    edit = {"arquivo": "a.py", "de": "1", "para": "2"}
    aid = client.post("/api/plugins/claude-code/start", json={"mode": "edits"}).json()["id"]
    _say(client, aid, "maquina_editar_arquivo", edit)  # "edit automatically": the edit goes ahead
    events = _wait(aid, "done")
    assert "approval" not in [e["kind"] for e in events] and "auto" in [e["kind"] for e in events]
    _say(client, aid, "maquina_rodar_comando", {"comando": "make"})  # a command still asks
    ask = [e for e in _wait(aid, "approval") if e["kind"] == "approval"][-1]
    client.post(f"/api/plugins/claude-code/{aid}/approve", json={"id": ask["id"], "allow": True})
    _wait(aid, "done", 2)

    aid = client.post("/api/plugins/claude-code/start", json={"mode": "plan"}).json()["id"]
    _say(client, aid, "maquina_editar_arquivo", edit)  # plan mode: nothing changes
    events = _wait(aid, "done")
    refused = next(e for e in events if e["kind"] == "tool_result")
    assert refused["error"] and "plan mode" in refused["text"]


def test_each_of_the_persons_windows_keeps_its_own_conversation(ide, tmp_path, monkeypatch):
    """A hosted editor serving the person's own editor, with two windows open there, each on its
    project (the core's remote.py): a conversation started in one doesn't end the other's, and
    its tools act on its own window — the MCP requests and this plugin's own calls of them say it."""
    import plugins
    from routers import mcp
    client, _ = ide
    monkeypatch.setenv("CE_FAKE_LOG", str(tmp_path / "fake.log"))
    seen = []
    machine = _machine([])
    machine["maquina_rodar_comando"]["read_only"] = lambda args: seen.append(mcp.window.get()) or False
    machine["maquina_rodar_comando"]["always"] = lambda args: seen.append(mcp.window.get()) or None
    monkeypatch.setattr(plugins, "agent_tools", lambda: machine)

    def start(window=None):
        return client.post("/api/plugins/claude-code/start", json={},
                           headers={mcp.WINDOW: window} if window else {}).json()["id"]

    a, b = start("janela-a"), start("janela-b")
    assert a in agent_router.AGENTS and b in agent_router.AGENTS  # both at once
    _say(client, b, "maquina_rodar_comando", {"comando": "make"})
    ask = next(e for e in _wait(b, "approval") if e["kind"] == "approval")
    assert seen == ["janela-b", "janela-b"]  # asked for b's window: whether it needs a yes, what "always" keeps
    client.post(f"/api/plugins/claude-code/{b}/approve", json={"id": ask["id"], "allow": True})
    _wait(b, "done")
    argv = next(e["argv"] for e in _log(tmp_path / "fake.log") if "argv" in e)
    server = json.loads(argv[argv.index("--mcp-config") + 1])["mcpServers"][mcp.NAME]
    assert server["headers"][mcp.WINDOW] == "janela-b"  # its tools, for b's window

    again = start("janela-a")  # a's window starts another: a's earlier one ends, b's doesn't
    assert a not in agent_router.AGENTS and again in agent_router.AGENTS and b in agent_router.AGENTS

    monkeypatch.setattr(agent_router, "WINDOWS", 2)  # a window closed leaves its conversation: a bound
    client.post(f"/api/plugins/claude-code/{again}/stop")  # a's window still in use; b's quiet since
    c = start("janela-c")
    assert set(agent_router.AGENTS) == {again, c}  # b's, the one used least recently, ended

    alone = start()  # an editor with one window, as always: one conversation at a time
    assert set(agent_router.AGENTS) == {c, alone}
    other = start()
    assert set(agent_router.AGENTS) == {c, other}


def test_a_conversation_at_rest_on_the_server_lets_its_process_go_and_goes_on_from_where_it_was(ide, tmp_path,
                                                                                                    monkeypatch):
    """A hosted editor whose assistants work on the person's machine: a conversation that has
    waited IDLE seconds for a message ends its process — nothing on screen says so — and the next
    message --resumes it. One waiting for the user's answer keeps its process; so does one on a
    project of the machine it runs on, where a command or a subagent may outlive a message."""
    import plugins
    client, _ = ide
    monkeypatch.setenv("CE_FAKE_LOG", str(tmp_path / "fake.log"))
    monkeypatch.setattr(plugins, "agent_tools", lambda: _machine([]))
    monkeypatch.setattr(agent_router, "IDLE", 0.5)
    aid = client.post("/api/plugins/claude-code/start", json={}).json()["id"]
    agent = agent_router.AGENTS[aid]
    client.post(f"/api/plugins/claude-code/{aid}/send", json={"text": "oi"})
    _wait(aid, "done")
    first = agent.proc
    assert first is not None and agent.rests and agent.session_id == "fake-session"
    first.wait(10)  # at rest: its process ended
    assert agent.proc is None and agent_router.AGENTS.get(aid) is agent and not agent.busy
    time.sleep(0.3)
    assert not {"exit", "stopped"} & {e["kind"] for e in agent.events}  # the screen says nothing of it

    client.post(f"/api/plugins/claude-code/{aid}/send", json={"text": "de novo"})
    _wait(aid, "done", 2)
    argvs = [e["argv"] for e in _log(tmp_path / "fake.log") if "argv" in e]
    assert len(argvs) == 2 and "--resume" not in argvs[0]
    assert argvs[1][argvs[1].index("--resume") + 1] == "fake-session"  # the same conversation

    _say(client, aid, "maquina_rodar_comando", {"comando": "make"})
    ask = next(e for e in _wait(aid, "approval") if e["kind"] == "approval")
    waiting = agent.proc
    time.sleep(1.5)  # three rests long: the person hasn't answered yet
    assert agent.proc is waiting and waiting.poll() is None
    client.post(f"/api/plugins/claude-code/{aid}/approve", json={"id": ask["id"], "allow": False})
    _wait(aid, "done", 3)

    monkeypatch.setattr(plugins, "agent_tools", lambda: {})  # Claude Code's own tools, on a project here
    here = client.post("/api/plugins/claude-code/start", json={}).json()["id"]
    client.post(f"/api/plugins/claude-code/{here}/send", json={"text": "oi"})
    _wait(here, "done")
    kept = agent_router.AGENTS[here].proc
    time.sleep(1.5)
    assert not agent_router.AGENTS[here].rests and agent_router.AGENTS[here].proc is kept and kept.poll() is None


def test_a_path_of_the_editor_as_claude_code_in_wsl_sees_it():
    inside = agent_router.Where(folder=Path("//wsl.localhost/Ubuntu/home/x"), distro="Ubuntu", seen="/home/x")
    native = agent_router.Where(folder=Path("/home/x"), seen="/home/x")
    exe = PureWindowsPath(r"C:\Users\ana\AppData\Local\Temp\_MEI42\plugins\bancos\claude")
    assert agent_router.seen_path(inside, exe) == "/mnt/c/Users/ana/AppData/Local/Temp/_MEI42/plugins/bancos/claude"
    assert agent_router.seen_path(inside, PureWindowsPath(r"\\wsl.localhost\Ubuntu\opt\p")) == "/opt/p"
    assert agent_router.seen_path(inside, PureWindowsPath(r"\\wsl$\ubuntu\opt\p")) == "/opt/p"
    assert agent_router.seen_path(native, Path("/opt/p")) == str(Path("/opt/p"))  # as it is
    # another distro or a network share: Claude Code in Ubuntu can't reach it
    assert agent_router.seen_path(inside, PureWindowsPath(r"\\wsl.localhost\Debian\opt\p")) is None
    assert agent_router.seen_path(inside, PureWindowsPath(r"\\server\share\p")) is None


def test_the_open_file_and_images_go_with_the_message(ide, tmp_path, monkeypatch):
    client, _ = ide
    monkeypatch.setenv("CE_FAKE_LOG", str(tmp_path / "fake.log"))
    aid = client.post("/api/plugins/claude-code/start", json={}).json()["id"]
    picture = {"media_type": "image/png", "data": "iVBORw0KGgo="}
    client.post(f"/api/plugins/claude-code/{aid}/send", json={
        "text": "o que isto faz?", "file": "src/app.py",
        "selection": {"start": 3, "end": 4, "text": "def f():\n    pass"}, "images": [picture]})
    user = next(e for e in _wait(aid, "done") if e["kind"] == "user")
    assert user["file"] == "src/app.py:3-4" and user["images"] == 1
    client.post(f"/api/plugins/claude-code/{aid}/send", json={"text": "/explicar x", "file": "a.py"})
    _wait(aid, "done", 2)
    first, command = [e["stdin"]["message"]["content"] for e in _log(tmp_path / "fake.log")
                      if e.get("stdin", {}).get("type") == "user"]
    context, image, text = first
    assert "src/app.py (lines 3-4 selected)" in context["text"]
    assert image["source"] == {"type": "base64", **picture}
    assert text == {"type": "text", "text": "o que isto faz?"} and command == "/explicar x"
    bad = {"text": "x", "images": [{"media_type": "image/svg+xml", "data": "PHN2Zz4="}]}
    assert client.post(f"/api/plugins/claude-code/{aid}/send", json=bad).status_code == 400


def test_reading_runs_and_a_command_allowed_for_good_too(ide):
    client, workspace = ide
    aid = client.post("/api/plugins/claude-code/start", json={}).json()["id"]
    client.post(f"/api/plugins/claude-code/{aid}/send", json={"text": "run ls"})
    events = _wait(aid, "done")
    assert "approval" not in [e["kind"] for e in events] and events[-5]["kind"] == "auto"
    client.post(f"/api/plugins/claude-code/{aid}/send", json={"text": "run mkdir -p out"})
    ask = [e for e in _wait(aid, "approval") if e["kind"] == "approval"][-1]
    assert ask["prefix"] == "mkdir" and ask["outside"] == []
    client.post(f"/api/plugins/claude-code/{aid}/approve", json={"id": ask["id"], "allow": True, "always": True})
    _wait(aid, "done", 2)
    assert settings.load()["claudeAllow"] == ["mkdir"]
    client.post(f"/api/plugins/claude-code/{aid}/send", json={"text": "run mkdir -p out2"})
    events = _wait(aid, "done", 3)
    assert events[-5]["kind"] == "auto" and (workspace / "out2").is_dir()
    client.post(f"/api/plugins/claude-code/{aid}/send", json={"text": "run mkdir out3; mkdir ../out4"})
    ask = [e for e in _wait(aid, "approval", 2) if e["kind"] == "approval"][-1]
    assert ask["outside"] == [str(workspace.parent / "out4")]


def test_a_powershell_command_always_asks_even_editing_by_itself(ide):
    """Claude Code on Windows has PowerShell: its commands aren't read as a POSIX shell's,
    so none goes ahead on its own — not even one that only reads."""
    client, workspace = ide
    aid = client.post("/api/plugins/claude-code/start", json={"mode": "edits"}).json()["id"]
    client.post(f"/api/plugins/claude-code/{aid}/send", json={"text": "ps ls"})
    ask = next(e for e in _wait(aid, "approval") if e["kind"] == "approval")
    assert ask["name"] == "PowerShell" and ask["prefix"] is None
    client.post(f"/api/plugins/claude-code/{aid}/approve", json={"id": ask["id"], "allow": True})
    _wait(aid, "done")
    write = ("Set-Content livro.yaml 'capitulos: []' -NoNewline" if os.name == "nt"  # PowerShell
             else "printf 'capitulos: []' > livro.yaml")  # the fake runs it in sh elsewhere
    client.post(f"/api/plugins/claude-code/{aid}/send", json={"text": f"ps {write}"})
    ask = [e for e in _wait(aid, "approval", 2) if e["kind"] == "approval"][-1]
    client.post(f"/api/plugins/claude-code/{aid}/approve", json={"id": ask["id"], "allow": True})
    result = [e for e in _wait(aid, "done", 2) if e["kind"] == "tool_result"][-1]
    assert not result["error"] and (workspace / "livro.yaml").read_text() == "capitulos: []"


def test_a_hook_still_waiting_ends_with_its_conversation(tmp_path):
    """_drop removes the conversation's folder: a hook still waiting for an answer stops
    then, blocking its tool — on Windows nothing else stops it (Claude Code's process goes
    alone), and it would wait forever."""
    spool = tmp_path / "spool"
    spool.mkdir()
    if os.name == "nt":
        (spool / "hook.ps1").write_text(agent_router.HOOK_PS1, encoding="utf-8")
        args = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(spool / "hook.ps1"), str(spool)]
    else:
        (spool / "hook.sh").write_text(agent_router.HOOK_SH, encoding="utf-8")
        args = ["sh", str(spool / "hook.sh"), str(spool)]
    hook = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)
    try:
        hook.stdin.write(b"{}")
        hook.stdin.close()
        deadline = time.monotonic() + 20
        while not list(spool.glob("*.req")) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert list(spool.glob("*.req"))  # it asked, and waits
        shutil.rmtree(spool)
        assert hook.wait(timeout=10) == 2
    finally:
        hook.kill()


@pytest.mark.skipif(os.name == "nt", reason="/tmp/claude-<uid>: Linux and macOS")
def test_claude_codes_own_scratch_folder_is_not_outside(ide):
    client, workspace = ide
    project = "".join(c if c.isalnum() else "-" for c in str(workspace.resolve()))
    folder = Path(f"/tmp/claude-{os.getuid()}") / project
    aid = client.post("/api/plugins/claude-code/start", json={}).json()["id"]
    try:
        client.post(f"/api/plugins/claude-code/{aid}/send", json={"text": f"write {folder}/notas.md ok"})
        events = _wait(aid, "done")
        assert "approval" not in [e["kind"] for e in events]
        assert (folder / "notas.md").read_text() == "ok"
    finally:
        (folder / "notas.md").unlink(missing_ok=True)


def test_prompts_are_claude_code_commands(ide, tmp_path, monkeypatch):
    client, workspace = ide
    mine = tmp_path / "home_claude"
    monkeypatch.setattr(agent_router, "USER_CLAUDE", mine)
    (workspace / ".claude" / "commands").mkdir(parents=True)
    (workspace / ".claude" / "commands" / "oi.md").write_text(
        "---\ndescription: Diz oi\nargument-hint: <nome>\n---\nOi $ARGUMENTS\n")
    (mine / "skills" / "limpa").mkdir(parents=True)
    (mine / "skills" / "limpa" / "SKILL.md").write_text("---\nname: limpa\n---\nLimpa o código.\n", encoding="utf-8")
    found = {p["name"]: p for p in client.get("/api/plugins/claude-code/prompts").json()["prompts"]}
    assert found["oi"] == {"name": "oi", "description": "Diz oi", "hint": "<nome>",
                           "source": "workspace", "path": ".claude/commands/oi.md", "lang": ""}
    assert found["limpa"]["path"] is None and found["clear"]["local"]
    assert found["clear"]["description"] == "Começar uma conversa nova"
    assert client.post("/api/plugins/claude-code/prompts/starters").json()["written"] == [
        "revisar", "explicar", "testes"]
    assert client.post("/api/plugins/claude-code/prompts/starters").json()["written"] == []
    # the interface in English: the built-ins described in English, the examples written in English
    config_store.save_config({**config_store.load_config(), "language": "en"})
    found = {p["name"]: p for p in client.get("/api/plugins/claude-code/prompts").json()["prompts"]}
    assert found["clear"]["description"] == "Start a new conversation"
    assert client.post("/api/plugins/claude-code/prompts/starters").json()["written"] == ["review", "explain", "tests"]
    assert (workspace / ".claude" / "commands" / "review.md").read_text().startswith("---\ndescription: Review")
    config_store.save_config({**config_store.load_config(), "language": "pt-BR"})
    assert client.post("/api/plugins/claude-code/prompts", json={"name": "Minha Tela"}).status_code == 400
    assert client.post("/api/plugins/claude-code/prompts", json={"name": "/tela"}).json() == {
        "path": ".claude/commands/tela.md"}
    assert client.post("/api/plugins/claude-code/prompts", json={"name": "tela"}).status_code == 409
    assert client.post("/api/plugins/claude-code/instructions").json() == {"path": "CLAUDE.md"}


def _skill(files: dict[str, str]) -> bytes:
    """A .skill: a zip, as Claude makes it."""
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    return data.getvalue()


BRIEFING = {"briefing/SKILL.md": "---\nname: briefing\ndescription: Prepara um briefing.\n---\n# Briefing\n",
            "briefing/exemplos/um.md": "um"}


def test_a_skill_file_installs_for_the_user_or_for_the_project(ide, tmp_path, monkeypatch):
    client, workspace = ide
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    mine = tmp_path / "home_claude"
    monkeypatch.setattr(agent_router, "USER_CLAUDE", mine)
    (workspace / "briefing.skill").write_bytes(_skill(BRIEFING))

    seen = client.post("/api/plugins/claude-code/skills/inspect", params={"path": "briefing.skill"}).json()
    assert seen == {"name": "briefing", "description": "Prepara um briefing.",
                    "installed": {"user": False, "workspace": False}}
    assert client.post("/api/plugins/claude-code/skills/install", params={"path": "briefing.skill", "scope": "user"}).json() == {
        "name": "briefing", "scope": "user"}
    assert (mine / "skills" / "briefing" / "exemplos" / "um.md").read_text() == "um"
    found = {p["name"]: p for p in client.get("/api/plugins/claude-code/prompts").json()["prompts"]}
    assert found["briefing"]["source"] == "user" and found["briefing"]["description"] == "Prepara um briefing."

    # there already: only with replace; from the computer (the request's body), for the project
    again = client.post("/api/plugins/claude-code/skills/install", params={"path": "briefing.skill", "scope": "user"})
    assert again.status_code == 409
    changed = _skill({**BRIEFING, "briefing/SKILL.md": "---\nname: briefing\n---\nNova.\n"})
    assert client.post("/api/plugins/claude-code/skills/install", params={"scope": "user", "replace": "true"},
                       content=changed).status_code == 200
    assert "Nova." in (mine / "skills" / "briefing" / "SKILL.md").read_text()
    client.post("/api/plugins/claude-code/skills/install", params={"scope": "workspace"}, content=changed)
    assert (workspace / ".claude" / "skills" / "briefing" / "SKILL.md").is_file()
    assert client.post("/api/plugins/claude-code/skills/inspect", content=changed).json()["installed"] == {
        "user": True, "workspace": True}


def test_a_bad_skill_file_is_refused(ide, tmp_path, monkeypatch):
    client, workspace = ide
    monkeypatch.setattr(agent_router, "USER_CLAUDE", tmp_path / "home_claude")
    bad = {
        "não é zip": b"texto",
        "sem SKILL.md": _skill({"x/README.md": "oi"}),
        "fora da pasta": _skill({"x/SKILL.md": "---\nname: x\n---\n", "x/../../fora.txt": "!"}),
        "nome inválido": _skill({"Minha Skill/SKILL.md": "# sem nome no cabeçalho"}),
    }
    for why, data in bad.items():
        assert client.post("/api/plugins/claude-code/skills/install", params={"scope": "user"}, content=data).status_code == 400, why
    assert not (tmp_path / "home_claude").exists() and not (tmp_path / "fora.txt").exists()


def test_signing_in_from_the_panel_with_the_code_the_page_shows(ide, tmp_path, monkeypatch):
    client, _ = ide
    monkeypatch.setenv("CE_FAKE_AUTH", str(tmp_path / "auth.json"))
    assert client.get("/api/plugins/claude-code/available").json()["auth"]["loggedIn"] is False
    started = client.post("/api/plugins/claude-code/login").json()
    assert started["running"] and started["url"].startswith("https://claude.com/cai/oauth")
    wrong = client.post("/api/plugins/claude-code/login/code", json={"code": "nope"}).json()
    assert not wrong["running"] and not wrong["ok"] and "Invalid code" in wrong["output"]
    client.post("/api/plugins/claude-code/login")
    done = client.post("/api/plugins/claude-code/login/code", json={"code": "good-code"}).json()
    assert done["ok"] and done["auth"]["loggedIn"] and done["auth"]["plan"] == "max"
    assert client.post("/api/plugins/claude-code/logout").json()["loggedIn"] is False


def test_a_sign_in_the_browser_finishes_by_itself_ends_signed_in(ide, tmp_path, monkeypatch):
    # Windows: Claude Code opens the page itself and takes the answer from the browser
    client, _ = ide
    monkeypatch.setenv("CE_FAKE_AUTH", str(tmp_path / "auth.json"))
    monkeypatch.setenv("CE_FAKE_LOGIN_BROWSER", "0.3")
    assert client.post("/api/plugins/claude-code/login").json()["running"]
    deadline = time.monotonic() + 10
    while (state := client.get("/api/plugins/claude-code/login").json())["running"] and time.monotonic() < deadline:
        time.sleep(0.1)
    assert state["ok"] and state["auth"]["loggedIn"]
    assert client.post("/api/plugins/claude-code/login/code", json={"code": "late"}).status_code == 409


# --- a WSL folder opened from Windows: the pieces, without Windows ------------------------

def _wsl_agent(tmp_path):
    w = agent_router.Where(folder=Path("//wsl.localhost/Ubuntu/home/ana/proj"),
                           distro="Ubuntu", seen="/home/ana/proj")
    return agent_router._Agent(id="x", where=w, spool=tmp_path)


def test_a_wsl_workspace_is_seen_by_its_linux_path(tmp_path):
    agent = _wsl_agent(tmp_path)
    assert agent_router._relative(agent, "/home/ana/proj/src/a.py") == "src/a.py"
    assert agent_router._relative(agent, "/home/ana/other/a.py") is None
    assert agent_router._local(agent, "/home/ana/.claude/plans/p.md") == Path(
        "\\\\wsl.localhost\\Ubuntu\\home\\ana\\.claude\\plans\\p.md")
    assert agent_router._in_scratch(agent, "/tmp/claude-1000/-home-ana-proj/n.md")
    assert not agent_router._in_scratch(agent, "/tmp/claude-1000/-home-ana-other/n.md")
    assert agent_router._for_wsl(Path("C:\\Users\\Ana Maria\\AppData\\Local\\Temp\\x")) == \
        "/mnt/c/Users/Ana Maria/AppData/Local/Temp/x"
    args = agent_router._args(agent.where, ["-p", "--verbose"], {"BROWSER": "true"})
    assert args[:6] == ["wsl.exe", "-d", "Ubuntu", "--cd", "/home/ana/proj", "--exec"]
    assert args[-4:] == ["BROWSER=true", "claude", "-p", "--verbose"]


def test_a_wsl_workspace_reads_and_asks_by_linux_paths(tmp_path):
    agent = _wsl_agent(tmp_path)
    reads = {"tool_name": "Bash", "tool_input": {"command": "cat src/a.py | head"}}
    assert agent_router._decide(agent, reads)["hookSpecificOutput"]["permissionDecision"] == "allow"
    reads_file = {"tool_name": "Read", "tool_input": {"file_path": "/home/ana/proj/README.md"}}
    assert agent_router._decide(agent, reads_file)["hookSpecificOutput"]["permissionDecision"] == "allow"
    from ce_plugins.claude_code.commands import outside
    assert outside("cat ../segredo ~/x", PurePosixPath("/home/ana/proj"),
                   (PurePosixPath("/home/ana/proj"),), posix=True) == ["/home/ana/segredo", "/~"]


# --- earlier conversations: Claude Code's transcripts -----------------------------------

def _line(**entry) -> str:
    return json.dumps({"isSidechain": False, "sessionId": "s", **entry}, separators=(",", ":"))


def _transcript(folder: Path, session: str, lines: list[str], age: float = 0) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{session}.jsonl"
    path.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")
    when = time.time() - age
    os.utime(path, (when, when))
    return path


def _user(content, **more) -> str:
    return _line(type="user", message={"role": "user", "content": content}, **more)


def _assistant(*blocks, **more) -> str:
    return _line(type="assistant", message={"role": "assistant", "content": list(blocks)}, **more)


def _with_home(workspace: Path, home: Path) -> Path:
    """The settings point Claude Code at `home` (CLAUDE_CONFIG_DIR); its folder for the workspace."""
    settings.save({"claudeEnv": f"# os transcripts\nCLAUDE_CONFIG_DIR={home}"})
    return home / "projects" / "".join(c if c.isalnum() else "-" for c in str(workspace.resolve()))


def test_what_the_user_wrote_is_found_in_every_earlier_conversation(ide, tmp_path):
    client, workspace = ide
    folder = _with_home(workspace, tmp_path / "claude-home")
    _transcript(folder, "older", [
        _user("Faça a Revisão do capítulo 3"),
        _assistant({"type": "text", "text": "a revisão do Claude não conta"}),
        _user([{"type": "tool_result", "tool_use_id": "t", "content": "revisao num resultado"}]),
        _user("outra coisa"),
    ], age=3600)
    _transcript(folder, "newer", [_user("pede a REVISAO geral\nde tudo")], age=60)

    hits = client.get("/api/plugins/claude-code/sessions/search", params={"q": "revisao"}).json()["hits"]
    assert [(h["session"], h["text"]) for h in hits] == [
        ("newer", "pede a REVISAO geral\nde tudo"), ("older", "Faça a Revisão do capítulo 3")]
    newer, older = hits
    assert newer["text"][slice(*newer["match"])] == "REVISAO"
    assert older["text"][slice(*older["match"])] == "Revisão" and older["title"] == "Faça a Revisão do capítulo 3"
    assert client.get("/api/plugins/claude-code/sessions/search", params={"q": " r "}).json() == {"hits": []}
    assert client.get("/api/plugins/claude-code/sessions/search", params={"q": "nada disso"}).json() == {"hits": []}


def test_a_conversation_in_the_panel_is_listed_and_picked_up_later(ide, tmp_path, monkeypatch):
    client, workspace = ide
    monkeypatch.setenv("CE_FAKE_LOG", str(tmp_path / "fake.log"))
    folder = _with_home(workspace, tmp_path / "claude-home")
    assert client.get("/api/plugins/claude-code/sessions").json() == {"sessions": []}
    aid = client.post("/api/plugins/claude-code/start", json={}).json()["id"]
    client.post(f"/api/plugins/claude-code/{aid}/send", json={
        "text": "o que   isto faz?\nexplica", "file": "src/app.py",
        "selection": {"start": 3, "end": 4, "text": "def f():\n    pass"}})
    _wait(aid, "done")
    client.post(f"/api/plugins/claude-code/{aid}/send", json={"text": "write a.txt oi"})
    ask = next(e for e in _wait(aid, "approval") if e["kind"] == "approval")
    client.post(f"/api/plugins/claude-code/{aid}/approve", json={"id": ask["id"], "allow": True})
    _wait(aid, "done", 2)
    session = agent_router.AGENTS[aid].session_id
    assert (folder / f"{session}.jsonl").is_file()

    listed = client.get("/api/plugins/claude-code/sessions").json()["sessions"]
    assert [(s["id"], s["title"], s["messages"]) for s in listed] == [
        (session, "o que isto faz? explica", 2)]
    assert abs(listed[0]["updated"] - time.time()) < 60

    again = client.post("/api/plugins/claude-code/start", json={"resume": session}).json()["id"]
    assert aid not in agent_router.AGENTS  # one conversation at a time
    [history] = agent_router.AGENTS[again].events
    assert history["kind"] == "history"
    shown = history["events"]
    assert [e["kind"] for e in shown] == ["user", "text", "user", "tool", "tool_result", "text"]
    assert shown[0] == {"kind": "user", "text": "o que   isto faz?\nexplica", "file": "src/app.py:3-4",
                        "images": 0}
    assert shown[3]["name"] == "Write" and shown[3]["path"] == "a.txt"
    assert not shown[4]["error"] and shown[5]["text"] == "Pronto."
    client.post(f"/api/plugins/claude-code/{again}/send", json={"text": "e agora?"})
    _wait(again, "done")
    argv = [e["argv"] for e in _log(tmp_path / "fake.log") if "argv" in e][-1]
    assert argv[argv.index("--resume") + 1] == session
    assert client.get("/api/plugins/claude-code/sessions").json()["sessions"][0]["messages"] == 3
    assert client.post("/api/plugins/claude-code/start", json={"resume": "nope"}).status_code == 404
    assert client.post("/api/plugins/claude-code/start", json={"resume": "../../etc/passwd"}).status_code == 404


def test_the_list_has_what_the_user_wrote_newest_first(ide, tmp_path):
    client, workspace = ide
    folder = _with_home(workspace, tmp_path / "claude-home")
    ide_context = {"type": "text", "text": "<ide_opened_file>The user has src/a.py open in the "
                   "editor. It may or may not be related to the request.</ide_opened_file>"}
    _transcript(folder, "older", [
        _line(type="queue-operation", operation="enqueue"),
        _user([ide_context, {"type": "text", "text": "  Primeira\n pergunta  "}], promptSource="sdk"),
        _user([{"type": "text", "text": "Base directory for this skill: ..."}], isMeta=True),
        _assistant({"type": "text", "text": "Resposta."}),
        _user("<task-notification>\n<task-id>x</task-id>\n</task-notification>", promptSource="system"),
        _user("de novo"),
    ], age=7200)
    _transcript(folder, "newer", [
        _user("<local-command-caveat>Caveat: ...</local-command-caveat>", isMeta=True),
        _user("<command-name>/clear</command-name>\n<command-message>clear</command-message>\n"
              "<command-args></command-args>"),
        _user("<local-command-stdout></local-command-stdout>"),
        _user([{"type": "text", "text": "Segunda conversa " + "x" * 200}]),
        _line(type="attachment", attachment={"type": "queued_command", "origin": {"kind": "human"},
                                             "prompt": [{"type": "text", "text": "e mais isto"}]}),
    ], age=60)
    _transcript(folder, "command", [
        _user("<command-message>explicar</command-message>\n<command-name>/explicar</command-name>\n"
              "<command-args>src/a.py</command-args>"),
        _user([{"type": "text", "text": "Explique src/a.py…"}], isMeta=True),
    ], age=3600)
    _transcript(folder, "empty", [], age=0)
    _transcript(folder, "broken", ["{nada disso", "\x00\x01", '{"type": "user", "message": 3}'], age=0)
    _transcript(folder, "subagent", [_user("trabalho de um sub-agente", isSidechain=True),
                                      _assistant({"type": "text", "text": "ok"}, isSidechain=True)])
    _transcript(folder.parent / "-outro-projeto", "elsewhere", [_user("de outra pasta")])
    listed = client.get("/api/plugins/claude-code/sessions").json()["sessions"]
    assert [(s["id"], s["messages"]) for s in listed] == [("newer", 3), ("command", 1), ("older", 2)]
    newer, command, older = (s["title"] for s in listed)
    assert newer.startswith("Segunda conversa xxx") and newer.endswith("…") and len(newer) == 120
    assert command == "/explicar src/a.py" and older == "Primeira pergunta"
    assert listed[0]["updated"] > listed[1]["updated"] > listed[2]["updated"]
    assert [s["id"] for s in client.get("/api/plugins/claude-code/sessions?limit=1").json()["sessions"]] == ["newer"]


def test_an_earlier_conversation_comes_back_as_a_live_one_shows(ide, tmp_path):
    client, workspace = ide
    folder = _with_home(workspace, tmp_path / "claude-home")
    selected = ("<ide_opened_file>The user has src/a.py (lines 2-3 selected) open in the editor. "
                "It may or may not be related to the request.</ide_opened_file>\n"
                "<ide_selection>x = 1</ide_selection>")
    picture = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "iVBO"}}
    target = str(workspace.resolve() / "b.txt")
    _transcript(folder, "s1", [
        _user([{"type": "text", "text": selected}, picture, {"type": "text", "text": "conserta"}]),
        _line(type="attachment", attachment={"type": "environment"}),
        _assistant({"type": "thinking", "thinking": "hmm"}),
        _assistant({"type": "text", "text": "Vou editar."}),
        _assistant({"type": "tool_use", "id": "t1", "name": "Write",
                    "input": {"file_path": target, "content": "oi"}}),
        _user([{"type": "tool_result", "tool_use_id": "t1", "content": [{"type": "text", "text": "ok"}]}],
              toolUseResult={"type": "create"}),
        _assistant({"type": "tool_use", "id": "t2", "name": "Bash", "input": {"command": "rm -rf x"}}),
        _user([{"type": "tool_result", "tool_use_id": "t2", "content": "the user said no",
                "is_error": True},
               {"type": "text", "text": "[Request interrupted by user for tool use]"}]),
        _assistant({"type": "text", "text": "sub-agente"}, isSidechain=True),
        _line(type="system", subtype="compact_boundary", content="Conversation compacted"),
        _user("This session is being continued from a previous conversation…", isCompactSummary=True),
        _user("de novo"),
        _assistant({"type": "text", "text": "Failed to authenticate"}, isApiErrorMessage=True),
        "{quebrada",
    ])
    aid = client.post("/api/plugins/claude-code/start", json={"resume": "s1"}).json()["id"]
    agent = agent_router.AGENTS[aid]
    assert agent.session_id == "s1" and agent.proc is None and not agent.busy
    shown = agent.events[0]["events"]
    assert shown == [
        {"kind": "user", "text": "conserta", "file": "src/a.py:2-3", "images": 1},
        {"kind": "text", "text": "Vou editar."},
        {"kind": "tool", "id": "t1", "name": "Write", "input": {"file_path": target, "content": "oi"},
         "path": "b.txt"},
        {"kind": "tool_result", "id": "t1", "text": "ok", "error": False},
        {"kind": "tool", "id": "t2", "name": "Bash", "input": {"command": "rm -rf x"}, "path": None},
        {"kind": "tool_result", "id": "t2", "text": "the user said no", "error": True},
        {"kind": "stopped"},
        {"kind": "note", "text": "A conversa foi resumida aqui."},
        {"kind": "user", "text": "de novo", "file": None, "images": 0},
        {"kind": "done", "ok": False, "text": "Failed to authenticate"},
    ]
    assert not agent.pending  # nothing waits for an answer


def test_a_long_conversation_shows_its_end(ide, tmp_path, monkeypatch):
    client, workspace = ide
    folder = _with_home(workspace, tmp_path / "claude-home")
    monkeypatch.setattr(agent_router, "MAX_REPLAY", 5)
    turns = [line for n in range(4) for line in (
        _user(f"pergunta {n}"), _assistant({"type": "text", "text": f"resposta {n}"}))]
    _transcript(folder, "longa", turns)
    aid = client.post("/api/plugins/claude-code/start", json={"resume": "longa"}).json()["id"]
    shown = agent_router.AGENTS[aid].events[0]["events"]
    assert shown[0] == {"kind": "note", "text": "O começo da conversa ficou fora da tela (2 mensagens "
                                                "suas) — o Claude Code continua lembrando dele."}
    assert [e["text"] for e in shown[1:]] == ["pergunta 2", "resposta 2", "pergunta 3", "resposta 3"]


def test_claude_codes_folder_names_and_where_it_keeps_them(tmp_path, monkeypatch):
    project = agent_router._project_name
    assert project("C:\\Users\\ana\\Documents\\projetos\\Loja Nova\\loja_v2") == \
        "C--Users-ana-Documents-projetos-Loja-Nova-loja-v2"
    assert project("/tmp/claude-1000/-home-ana-proj") == "-tmp-claude-1000--home-ana-proj"
    assert project("/home/ana/Ação 🚀") == "-home-ana-A--o---"  # as JavaScript counts: 🚀 is two
    monkeypatch.setattr(config_store, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    native = agent_router.Where(folder=tmp_path, seen=str(tmp_path))
    assert agent_router._claude_home(native) == Path.home() / ".claude"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "env-home"))
    assert agent_router._claude_home(native) == tmp_path / "env-home"
    settings.save({"claudeEnv": f"CLAUDE_CONFIG_DIR={tmp_path / 'mine'}"})
    assert agent_router._claude_home(native) == tmp_path / "mine"  # the settings win, as in its env


def test_a_wsl_workspace_reads_the_distros_transcripts(tmp_path, monkeypatch):
    monkeypatch.setattr(config_store, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(agent_router, "_WSL_HOMES", {})
    asked = []

    def run(args, **kw):
        asked.append(args)
        said = "Welcome to Ubuntu!\n/home/ana\n"  # a profile's greeting, then $HOME, $CLAUDE_CONFIG_DIR
        return agent_router.subprocess.CompletedProcess(args, 0, said, "")

    monkeypatch.setattr(agent_router.subprocess, "run", run)
    w = _wsl_agent(tmp_path).where
    unc = "\\\\wsl.localhost\\Ubuntu"
    [(folder, cut)] = agent_router._projects(w)
    expected = Path(f"{unc}\\home\\ana\\.claude\\projects\\-home-ana-proj")
    # on Windows in the long form (\\\\?\\UNC\\…), which reads past 260 characters
    assert PureWindowsPath(str(folder)) == PureWindowsPath(str(agent_router._long(expected)))
    assert not cut
    assert asked[0][:5] == ["wsl.exe", "-d", "Ubuntu", "--exec", "bash"]
    agent_router._projects(w)
    assert len(asked) == 1  # asked once per distro
    settings.save({"claudeEnv": "CLAUDE_CONFIG_DIR=~/.config/claude"})
    assert agent_router._claude_home(w) == Path(f"{unc}\\home\\ana\\.config\\claude")
    monkeypatch.setattr(agent_router, "_WSL_HOMES", {"Ubuntu": ("/home/ana", "/opt/claude")})
    settings.save({"claudeEnv": ""})
    assert agent_router._claude_home(w) == Path(f"{unc}\\opt\\claude")  # the distro's own setting


def test_a_long_path_finds_its_cut_folder_and_only_its_own(tmp_path, monkeypatch):
    monkeypatch.setattr(config_store, "CONFIG_PATH", tmp_path / "config.json")
    home = tmp_path / "claude-home"
    settings.save({"claudeEnv": f"CLAUDE_CONFIG_DIR={home}"})
    seen = "/home/ana/" + "pasta-com-nome-comprido/" * 9 + "livro"
    w = agent_router.Where(folder=tmp_path, seen=seen)
    name = agent_router._project_name(seen)
    assert len(name) > agent_router.LONG_NAME
    # on Windows past the 260 characters of a plain path, as Claude Code writes it there (A55)
    projects = agent_router._long(home / "projects")
    _transcript(projects / f"{name[:200]}-k3x9", "mine", [_user("meu", cwd=seen)])
    _transcript(projects / f"{name[:200]}-a7b2", "other", [_user("outro", cwd=seen + "2")])
    assert [s["id"] for s in agent_router._sessions(w)] == ["mine"]


def test_a_subagents_work_shows_inside_its_agent_call(ide):
    client, workspace = ide
    aid = client.post("/api/plugins/claude-code/start", json={}).json()["id"]
    client.post(f"/api/plugins/claude-code/{aid}/send", json={"text": "agent ls"})
    events = _wait(aid, "done")
    kinds = [e["kind"] for e in events]
    call = next(e for e in events if e["kind"] == "tool" and e["name"] == "Agent")
    task = next(e for e in events if e["kind"] == "task")
    assert task["id"] == call["id"] and task["description"] == "Rodar um comando" and task["background"] is False
    step = next(e for e in events if e["kind"] == "tool" and e["name"] == "Bash")
    assert step["parent"] == call["id"]  # the subagent's tool, inside the Agent call
    assert next(e for e in events if e["kind"] == "tool_result" and e["id"] == step["id"])["parent"] == call["id"]
    assert "approval" not in kinds  # reading runs by itself, in a subagent too
    progress = next(e for e in events if e["kind"] == "task_progress")
    assert (progress["id"], progress["last"], progress["tokens"], progress["tools"]) == (call["id"], "Bash", 1234, 1)
    done = next(e for e in events if e["kind"] == "task_done")
    assert done["id"] == call["id"] and done["status"] == "completed" and done["summary"].startswith("Saída:")
    assert next(e for e in events if e["kind"] == "thinking")["tokens"] == 50
    assert kinds.index("task") < kinds.index("task_progress") < kinds.index("task_done") < kinds.index("done")


def test_the_settings_come_once_from_the_editors_config_of_before(ide):
    client, workspace = ide
    config_store.CONFIG_PATH.write_text(json.dumps({
        "workspaceRoot": str(workspace), "claudeModel": "opus", "claudeAllow": ["git status"], "claudeMode": "plan"}))

    got = client.get("/api/plugins/claude-code/settings").json()
    assert (got["claudeModel"], got["claudeAllow"], got["claudeMode"]) == ("opus", ["git status"], "plan")
    assert got["claudeSendKey"] == "enter"  # the default of what it hadn't

    saved = client.put("/api/plugins/claude-code/settings", json={"claudeEffort": "high"}).json()
    assert (saved["claudeModel"], saved["claudeEffort"]) == ("opus", "high")
    assert client.put("/api/plugins/claude-code/settings", json={"claudeMode": "sozinho"}).status_code == 422
    mine = json.loads((config_store.CONFIG_PATH.parent / "claude-code.json").read_text())
    assert mine["claudeEffort"] == "high" and mine["claudeAllow"] == ["git status"]
    assert "claudeEffort" not in json.loads(config_store.CONFIG_PATH.read_text())  # the editor's, untouched


def test_every_message_has_both_languages_and_the_same_parameters():
    import runpy
    import string
    names = lambda text: {f for _, f, _, _ in string.Formatter().parse(text) if f}
    here = Path(__file__).resolve().parent
    pt, en = (runpy.run_path(str(here / "locales" / f))["MESSAGES"] for f in ("pt_BR.py", "en.py"))
    assert pt.keys() == en.keys()
    for key in pt:
        assert names(pt[key]) == names(en[key]), key


def _company_rules(monkeypatch, **rules):
    """The company's policy as the core's vault would give it, and what it would note."""
    import vault
    monkeypatch.setattr(vault, "policy", lambda refresh=False: {
        **vault.OPEN, **rules, "locked": False, "sources": ["Vendas"], "known": True})
    noted = []
    monkeypatch.setattr(vault, "record", lambda *a, **k: noted.append((a, k)))
    return noted


def test_a_message_the_company_forbids_never_reaches_claude_code(ide, tmp_path, monkeypatch):
    client, workspace = ide
    monkeypatch.setenv("CE_FAKE_LOG", str(tmp_path / "fake.log"))
    noted = _company_rules(monkeypatch, prompt_detectors=["cpf"], prompt_terms=["Projeto Atlas"])
    aid = client.post("/api/plugins/claude-code/start", json={}).json()["id"]

    held = client.post(f"/api/plugins/claude-code/{aid}/send", json={"text": "o cliente 529.982.247-25 reclamou"})
    assert held.status_code == 403
    assert "CPF" in held.json()["detail"] and "529" not in held.json()["detail"]
    # what is selected in the editor goes to Claude Code too: it is checked with the message
    (workspace / "a.py").write_text("# projeto atlas\n")
    selected = {"text": "explique", "file": "a.py", "selection": {"start": 1, "end": 1, "text": "# projeto atlas"}}
    assert client.post(f"/api/plugins/claude-code/{aid}/send", json=selected).status_code == 403
    agent = agent_router.AGENTS[aid]
    assert agent.events == [] and agent.proc is None  # nothing on screen, no Claude Code started
    assert [k["facts"]["reason"] for _, k in noted] == ["cpf", "term"]
    assert {k["kind"] for _, k in noted} == {"prompt"}

    assert client.post(f"/api/plugins/claude-code/{aid}/send", json={"text": "oi"}).json()["ok"]
    _wait(aid, "done")
    (started,) = [e for e in _log(tmp_path / "fake.log") if "argv" in e]
    # the machine's own hook (a UserPromptSubmit of the company's) knows where to check
    assert started["check"].endswith("/api/mcp/prompt")
