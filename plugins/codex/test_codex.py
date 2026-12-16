"""The Codex plugin: Codex's conversation on screen, and what its sandbox doesn't allow asked in
the editor first. test_fake_codex.py plays `codex app-server` (the real one would spend the
user's plan) and logs what it receives."""

import json
import os
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import config_store
from main import app  # loads the plugins
from ce_plugins.codex import codex  # noqa: E402 — the plugin's module

FAKE = Path(__file__).with_name("test_fake_codex.py")
API = "/api/plugins/codex"


@pytest.fixture
def ide(tmp_path, monkeypatch):
    monkeypatch.setattr(config_store, "CONFIG_PATH", tmp_path / "config.json")
    workspace = tmp_path / "ws"
    workspace.mkdir()
    (workspace / "nota.txt").write_text("linha um\nlinha dois\n", encoding="utf-8")
    config_store.save_config({"workspaceRoot": str(workspace)})
    if os.name == "nt":  # Windows runs no #! script: the fake goes through this Python itself
        monkeypatch.setattr(codex, "_command", lambda w, path, args: [sys.executable, str(FAKE), *args])
        fake = FAKE
    else:
        fake = tmp_path / "codex"
        fake.write_text(f"#!/bin/sh\nexec {sys.executable} {FAKE} \"$@\"\n")
        fake.chmod(0o755)
    monkeypatch.setenv("CE_CODEX", str(fake))
    monkeypatch.setenv("FAKE_CODEX_LOG", str(tmp_path / "log.jsonl"))
    monkeypatch.setenv("FAKE_CODEX_HOME", str(tmp_path / "codex-home"))
    codex._version.cache_clear()
    with TestClient(app) as client:
        yield client, workspace, tmp_path / "log.jsonl"
    codex.stop_all()


def _wait(conv_id: str, kind: str, count: int = 1, timeout: float = 20) -> list[dict]:
    """The events of the conversation once `count` of `kind` have arrived."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        events = codex.CONVERSATIONS[conv_id].events
        if sum(e["kind"] == kind for e in events) >= count:
            return list(events)
        time.sleep(0.05)
    raise AssertionError(f"no {kind} event: {codex.CONVERSATIONS[conv_id].events}")


def _log(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines()]


def _sent(path: Path, method: str) -> list[dict]:
    return [m.get("params") or {} for m in _log(path) if m.get("method") == method]


def _answers(path: Path) -> list[dict]:
    """What the editor answered to the fake's own requests."""
    return [m["result"] for m in _log(path) if "method" not in m and "result" in m]


def _start(client, window="", **body) -> str:
    """A conversation started — from the person's window `window`, where there are several."""
    return client.post(f"{API}/start", json=body, headers={codex.mcp.WINDOW: window} if window else None).json()["id"]


def test_available_says_who_is_signed_in(ide):
    client, _, _ = ide
    found = client.get(f"{API}/available").json()
    assert found["codex"] is True and found["version"] == "codex-cli 9.9.9"
    assert found["auth"] == {"loggedIn": True, "email": "eu@x.com", "plan": "plus", "type": "chatgpt"}
    models = client.get(f"{API}/models").json()["models"]
    assert models == [{"id": "gpt-x", "name": "GPT-X", "default": True, "effort": "high", "efforts": ["low", "high"]}]


def test_signed_out_and_the_sign_in(ide, monkeypatch):
    client, _, _ = ide
    monkeypatch.setenv("FAKE_CODEX_LOGGED_OUT", "1")
    codex.stop_all()  # a new app-server, with the variable
    assert client.get(f"{API}/available").json()["auth"]["loggedIn"] is False
    assert client.post(f"{API}/login").json() == {"url": "https://auth.example/entrar"}
    deadline = time.monotonic() + 10
    while not client.get(f"{API}/login").json()["done"] and time.monotonic() < deadline:
        time.sleep(0.05)
    assert client.get(f"{API}/login").json() == {"done": True, "ok": True, "error": None}


def test_without_codex_it_says_so(ide, monkeypatch, tmp_path):
    client, _, _ = ide
    monkeypatch.delenv("CE_CODEX")
    monkeypatch.setenv("PATH", str(tmp_path / "nada"))
    monkeypatch.setattr(codex.Path, "home", classmethod(lambda cls: tmp_path / "casa"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))  # no Codex app either (Windows)
    assert client.get(f"{API}/available").json()["codex"] is False
    conv = _start(client)
    answer = client.post(f"{API}/{conv}/send", json={"text": "oi"})
    assert answer.status_code == 424 and "Codex" in answer.json()["detail"]


def test_a_conversation_streams_the_answer(ide, monkeypatch):
    client, workspace, log = ide
    monkeypatch.setattr(codex.mcp, "available", lambda: True)
    conv = _start(client)
    assert client.post(f"{API}/{conv}/send", json={"text": "oi"}).json() == {"ok": True}
    events = _wait(conv, "done")
    assert [e["text"] for e in events if e["kind"] == "delta"] == ["Ol", "á"]
    assert any(e["kind"] == "text" and e["text"] == "Olá" for e in events)
    assert next(e for e in events if e["kind"] == "session")["model"] == "gpt-x"
    started = _sent(log, "thread/start")[0]
    assert started["cwd"] == str(workspace.resolve()) and started["sandbox"] == "read-only"
    assert started["approvalPolicy"] == "on-request" and str(workspace.resolve()) in started["developerInstructions"]
    # the plugins' tools: the editor's MCP server, with the token only this run knows
    server = started["config"]["mcp_servers"]["editor"]
    assert server["url"].endswith("/api/mcp") and server["http_headers"] == {
        "Authorization": f"Bearer {codex.mcp.TOKEN}", "x-fluxa-assistant": "codex"}
    turn = _sent(log, "turn/start")[0]
    assert turn["sandboxPolicy"] == {"type": "readOnly"} and turn["approvalPolicy"] == "on-request"
    assert turn["input"] == [{"type": "text", "text": "oi"}] and "collaborationMode" not in turn

@pytest.mark.skipif(os.name == "nt", reason="the launcher of the test is a shell script")
def test_where_the_machine_sets_a_launcher_codex_starts_through_it(ide, tmp_path, monkeypatch):
    # on a company's server the assistants run as another user (CE_ASSISTANT_RUN): to the plugin
    # it is the same process — here the launcher only notes what it was asked and runs it
    launcher = tmp_path / "launcher"
    launcher.write_text(f'#!/bin/sh\necho "$@" >> "{tmp_path}/launched"\nshift 2\nexec "$@"\n')
    launcher.chmod(0o755)
    monkeypatch.setenv("CE_ASSISTANT_RUN", f"{launcher} --as assistant")
    client, _workspace, _log_file = ide
    codex.stop_all()
    conv = _start(client)
    client.post(f"{API}/{conv}/send", json={"text": "oi"})
    _wait(conv, "done")
    launched = (tmp_path / "launched").read_text().splitlines()
    assert f"--as assistant {tmp_path}/codex app-server" in launched
    codex.stop_all()


def test_the_open_file_and_an_image_go_with_the_message(ide):
    client, _, log = ide
    conv = _start(client)
    client.post(f"{API}/{conv}/send", json={
        "text": "explique", "file": "a.py", "selection": {"start": 2, "end": 3, "text": "x = 1"},
        "images": [{"media_type": "image/png", "data": "QUJD"}]})
    _wait(conv, "done")
    text, image = _sent(log, "turn/start")[0]["input"]
    assert text["text"].startswith("# Context from my IDE setup:\n\n## Active file: a.py\n")
    assert "(lines 2-3):\nx = 1\n" in text["text"] and text["text"].endswith("## My request for Codex:\nexplique")
    assert image == {"type": "image", "url": "data:image/png;base64,QUJD"}
    assert codex.CONVERSATIONS[conv].events[0] == {"kind": "user", "text": "explique", "images": 1, "file": "a.py:2-3"}
    bad = client.post(f"{API}/{conv}/send", json={"text": "x", "images": [{"media_type": "image/bmp", "data": "x"}]})
    assert bad.status_code == 400


def test_an_edit_waits_for_the_user_with_the_diff(ide):
    client, workspace, log = ide
    conv = _start(client)
    client.post(f"{API}/{conv}/send", json={"text": "edite"})
    events = _wait(conv, "approval")
    ask = next(e for e in events if e["kind"] == "approval")
    assert ask["type"] == "edit" and ask["id"] == "patch-1"
    assert ask["changes"] == [{"path": "nota.txt", "kind": "update", "diff": "@@ -2 +2 @@\n-linha dois\n+linha 2\n",
                               "before": "linha um\nlinha dois\n", "after": "linha um\nlinha 2\n"}]
    assert (workspace / "nota.txt").read_text() == "linha um\nlinha dois\n"  # nothing yet
    client.post(f"{API}/{conv}/approve", json={"id": "patch-1", "allow": True})
    events = _wait(conv, "done")
    assert (workspace / "nota.txt").read_text() == "linha um\nlinha 2\n"
    assert {"kind": "decided", "id": "patch-1", "allow": True} in events
    assert next(e for e in events if e["kind"] == "tool_result")["error"] is False
    assert _answers(log) == [{"decision": "accept"}]
    # answered: nothing waits any more
    assert client.post(f"{API}/{conv}/approve", json={"id": "patch-1", "allow": True}).status_code == 404


def test_allowing_every_edit_switches_to_edit_alone(ide):
    client, workspace, log = ide
    conv = _start(client)
    client.post(f"{API}/{conv}/send", json={"text": "edite"})
    _wait(conv, "approval")
    client.post(f"{API}/{conv}/approve", json={"id": "patch-1", "allow": True, "all_edits": True})
    _wait(conv, "done")
    assert codex.CONVERSATIONS[conv].mode == "edits"
    (workspace / "nota.txt").write_text("linha um\nlinha dois\n", encoding="utf-8")
    client.post(f"{API}/{conv}/send", json={"text": "edite"})
    events = _wait(conv, "done", 2)
    assert {"kind": "auto", "id": "patch-1"} in events  # the second one: no question
    assert _sent(log, "turn/start")[1]["sandboxPolicy"] == {"type": "workspaceWrite"}


def test_a_denied_command_does_not_run(ide):
    client, workspace, log = ide
    conv = _start(client)
    client.post(f"{API}/{conv}/send", json={"text": "rode"})
    ask = next(e for e in _wait(conv, "approval") if e["kind"] == "approval")
    assert ask == {"kind": "approval", "id": "exec-1", "type": "command", "reason": "Posso gravar?",
                   "command": "echo 4 > quatro.txt"}  # without the shell Codex wraps it in
    tool = next(e for e in codex.CONVERSATIONS[conv].events if e["kind"] == "tool")
    assert tool["command"] == "echo 4 > quatro.txt" and tool["cwd"] == "."
    client.post(f"{API}/{conv}/approve", json={"id": "exec-1", "allow": False})
    events = _wait(conv, "done")
    assert not (workspace / "quatro.txt").exists()
    assert _answers(log) == [{"decision": "decline"}]
    assert next(e for e in events if e["kind"] == "tool_result")["status"] == "declined"


def test_a_command_allowed_for_the_conversation(ide):
    client, workspace, log = ide
    conv = _start(client)
    client.post(f"{API}/{conv}/send", json={"text": "rode"})
    _wait(conv, "approval")
    client.post(f"{API}/{conv}/approve", json={"id": "exec-1", "allow": True, "session": True})
    _wait(conv, "done")
    assert (workspace / "quatro.txt").read_text() == "4\n"
    assert _answers(log) == [{"decision": "acceptForSession"}]


def test_a_plugin_tool_that_only_reads_goes_ahead_and_one_that_writes_asks(ide, monkeypatch):
    client, _, log = ide
    specs = {"mcp__editor__ler": {"read_only": True}, "mcp__editor__gravar": {"read_only": False}}
    monkeypatch.setattr(codex.mcp, "tool", specs.get)
    conv = _start(client)
    client.post(f"{API}/{conv}/send", json={"text": "ferramenta ler"})
    events = _wait(conv, "done")
    assert {"kind": "auto", "id": "mcp-1"} in events
    assert next(e for e in events if e["kind"] == "tool_result")["text"] == "feito"
    client.post(f"{API}/{conv}/send", json={"text": "ferramenta gravar"})
    ask = next(e for e in _wait(conv, "approval") if e["kind"] == "approval")
    assert ask["type"] == "mcp" and ask["tool"] == "gravar" and ask["input"] == {"conexao": "x"}
    client.post(f"{API}/{conv}/approve", json={"id": "mcp-1", "allow": False})
    events = _wait(conv, "done", 2)
    assert _answers(log) == [{"action": "accept", "content": None}, {"action": "decline", "content": None}]
    assert [e["error"] for e in events if e["kind"] == "tool_result"] == [False, True]


def test_the_plan_mode_its_questions_and_the_way_back(ide):
    client, _, log = ide
    conv = _start(client, mode="plan")
    client.post(f"{API}/{conv}/send", json={"text": "pergunte"})
    question = next(e for e in _wait(conv, "question") if e["kind"] == "question")
    assert question["id"] == "q-1" and question["questions"][0]["options"][1]["label"] == "Direita"
    assert client.post(f"{API}/{conv}/approve", json={"id": "q-1", "allow": True}).status_code == 404  # a question
    client.post(f"{API}/{conv}/answer", json={"id": "q-1", "answers": {"lado": ["Direita"]}})
    events = _wait(conv, "done")
    assert any(e["kind"] == "text" and e["text"] == "Escolheu Direita" for e in events)
    assert _answers(log) == [{"answers": {"lado": {"answers": ["Direita"]}}}]
    client.post(f"{API}/{conv}/send", json={"text": "plano"})
    events = _wait(conv, "done", 2)
    assert {"kind": "plan", "text": "# Plano\n\n- um passo"} in events
    # approved: the plan mode ends once, said at the next turn, and then nothing more is said
    client.post(f"{API}/{conv}/settings", json={"mode": "ask"})
    for n, text in enumerate(("oi", "oi"), start=3):
        client.post(f"{API}/{conv}/send", json={"text": text})
        _wait(conv, "done", n)
    modes = [turn.get("collaborationMode") for turn in _sent(log, "turn/start")]
    plan = {"mode": "plan", "settings": {"model": "gpt-x", "reasoning_effort": None, "developer_instructions": None}}
    assert modes == [plan, plan, {**plan, "mode": "default"}, None]
    assert all(turn["sandboxPolicy"] == {"type": "readOnly"} for turn in _sent(log, "turn/start"))


def test_stop_interrupts_the_turn(ide):
    client, _, log = ide
    conv = _start(client)
    client.post(f"{API}/{conv}/send", json={"text": "demore"})
    deadline = time.monotonic() + 10
    while codex.CONVERSATIONS[conv].turn_id is None and time.monotonic() < deadline:
        time.sleep(0.05)
    assert client.post(f"{API}/{conv}/send", json={"text": "outra"}).status_code == 409  # still working
    client.post(f"{API}/{conv}/stop")
    events = _wait(conv, "done")
    assert _sent(log, "turn/interrupt") == [{"threadId": "th-1", "turnId": "tu-1"}]
    assert {"kind": "stopped"} in events and next(e for e in events if e["kind"] == "done")["status"] == "interrupted"


def test_model_and_effort_go_with_the_next_turn(ide):
    client, _, log = ide
    conv = _start(client, model="gpt-x", effort="low")
    client.post(f"{API}/{conv}/send", json={"text": "oi"})
    _wait(conv, "done")
    client.post(f"{API}/{conv}/settings", json={"model": "", "effort": "high"})
    client.post(f"{API}/{conv}/send", json={"text": "oi"})
    _wait(conv, "done", 2)
    first, second = _sent(log, "turn/start")
    assert (first["model"], first["effort"]) == ("gpt-x", "low")
    assert "model" not in second and second["effort"] == "high"
    assert _sent(log, "thread/start")[0]["model"] == "gpt-x"


def test_a_codex_default_the_account_no_longer_offers_gives_way_to_its_default(ide, monkeypatch):
    client, _, log = ide
    monkeypatch.setenv("FAKE_CODEX_CONFIG_MODEL", "gpt-velho")  # config.toml's, retired
    conv = _start(client)
    client.post(f"{API}/{conv}/send", json={"text": "oi"})
    events = _wait(conv, "done")
    note = next(e for e in events if e["kind"] == "note")
    assert "gpt-velho" in note["text"] and "gpt-x" in note["text"]
    assert next(e for e in events if e["kind"] == "session")["model"] == "gpt-x"
    client.post(f"{API}/{conv}/settings", json={"model": ""})  # back to "Codex's default": still one it offers
    client.post(f"{API}/{conv}/send", json={"text": "oi"})
    _wait(conv, "done", 2)
    assert [t["model"] for t in _sent(log, "turn/start")] == ["gpt-x", "gpt-x"]


def test_an_earlier_conversation_comes_back_and_goes_on(ide):
    client, workspace, log = ide
    sessions = client.get(f"{API}/sessions").json()["sessions"]
    assert [(s["id"], s["title"]) for s in sessions] == [("th-old", "olhe a.py"), ("th-revisao", "Revisão do capítulo")]
    hits = client.get(f"{API}/sessions/search", params={"q": "revisao"}).json()["hits"]
    assert hits == []  # Codex's own search: as it is (the fake's: exact)
    hits = client.get(f"{API}/sessions/search", params={"q": "Revisão"}).json()["hits"]
    assert [(h["session"], h["match"]) for h in hits] == [("th-revisao", [0, 7])]
    conv = _start(client, resume="th-old")
    history = next(e for e in codex.CONVERSATIONS[conv].events if e["kind"] == "history")["events"]
    assert history[0] == {"kind": "user", "text": "olhe a.py"}  # the editor's context left out
    assert [e["kind"] for e in history] == ["user", "tool", "tool_result", "text"]
    assert history[1]["command"] == "cat a.py" and history[2]["text"] == "print(1)\n"
    client.post(f"{API}/{conv}/send", json={"text": "oi"})
    _wait(conv, "done")
    assert _sent(log, "thread/start") == [] and _sent(log, "turn/start")[0]["threadId"] == "th-old"
    assert _sent(log, "thread/resume")[0]["cwd"] == str(workspace.resolve())


def test_the_app_server_ending_is_said_and_the_next_message_goes_on(ide):
    client, _, log = ide
    conv = _start(client)
    client.post(f"{API}/{conv}/send", json={"text": "oi"})
    _wait(conv, "done")
    client.post(f"{API}/{conv}/send", json={"text": "morra"})
    exit_event = next(e for e in _wait(conv, "exit") if e["kind"] == "exit")
    assert exit_event["code"] == 3 and "o fim" in exit_event["text"]
    client.post(f"{API}/{conv}/send", json={"text": "oi"})
    _wait(conv, "done", 2)
    assert _sent(log, "thread/resume") == [{**_sent(log, "thread/resume")[0], "threadId": "th-1", "excludeTurns": True}]


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_the_prompts_and_skills_of_the_project_the_user_and_the_plugins(ide, tmp_path):
    client, workspace, log = ide
    _write(workspace / ".codex" / "prompts" / "revisar.md", "---\ndescription: Revisar\nargument-hint: [foco]\n---\nRevise. $ARGUMENTS\n")
    _write(workspace / ".agents" / "skills" / "deploy" / "SKILL.md", "---\nname: deploy\ndescription: Publicar\n---\nPublique.\n")
    _write(tmp_path / "codex-home" / "prompts" / "meu.md", "---\ndescription: O meu\n---\nOi\n")
    _write(tmp_path / "codex-home" / "skills" / "minha" / "SKILL.md", "---\nname: minha\ndescription: Minha skill\n---\nx\n")
    prompts = {p["name"]: p for p in client.get(f"{API}/prompts").json()["prompts"]}
    assert prompts["revisar"] | {} == {"name": "revisar", "description": "Revisar", "hint": "[foco]", "source": "workspace",
                                        "path": ".codex/prompts/revisar.md", "lang": "", "kind": "prompt"}
    assert (prompts["deploy"]["source"], prompts["deploy"]["kind"], prompts["deploy"]["path"]) == (
        "workspace", "skill", ".agents/skills/deploy/SKILL.md")
    assert prompts["meu"]["source"] == "user" and prompts["minha"]["source"] == "user"
    assert prompts["skill-creator"]["source"] == "codex"
    # the plugins': their skills through Codex's extra roots, their commands for the interface's language
    roots = _sent(log, "skills/extraRoots/set")[-1]["extraRoots"]
    assert any(r.replace("\\", "/").endswith("plugins/bancos/claude/skills") for r in roots)
    bible = [p for p in prompts.values() if p.get("plugin") == "biblia"]
    assert {"biblia:estudo", "biblia:estudo-biblico"} <= {p["name"] for p in bible}
    assert "biblia:study" not in prompts  # written for English
    assert prompts["bancos:usar-bancos"]["kind"] == "skill" and prompts["bancos:usar-bancos"]["plugin"] == "bancos"
    assert "_file" not in prompts["revisar"] and "_skill" not in prompts["deploy"]


def test_claude_codes_commands_of_the_project_work_in_codex_too(ide):
    client, workspace, log = ide
    _write(workspace / ".claude" / "commands" / "entrevista.md", "---\ndescription: Começa um livro\n---\nFaça a entrevista. $ARGUMENTS\n")
    _write(workspace / ".claude" / "commands" / "revisar.md", "---\ndescription: O do Claude\n---\nClaude.\n")
    _write(workspace / ".codex" / "prompts" / "revisar.md", "---\ndescription: O do Codex\n---\nCodex.\n")
    prompts = {p["name"]: p for p in client.get(f"{API}/prompts").json()["prompts"]}
    assert (prompts["entrevista"]["source"], prompts["entrevista"]["path"]) == ("workspace", ".claude/commands/entrevista.md")
    assert prompts["revisar"]["description"] == "O do Codex"  # a name found twice: Codex's own
    conv = _start(client)
    client.post(f"{API}/{conv}/send", json={"text": "/entrevista do farol"})
    _wait(conv, "done")
    assert _sent(log, "turn/start")[0]["input"] == [{"type": "text", "text": "Faça a entrevista. do farol"}]


def test_a_skills_description_follows_the_interfaces_language(ide):
    client, workspace, _ = ide
    _write(workspace / ".agents" / "skills" / "deploy" / "SKILL.md",
           "---\nname: deploy\ndescription: Publicar\ndescription-en: Publish\n---\nPublique.\n")
    shown = lambda: {p["name"]: p for p in client.get(f"{API}/prompts").json()["prompts"]}["deploy"]["description"]
    for language, description in (("en", "Publish"), ("pt-BR", "Publicar")):
        config_store.save_config({**config_store.load_config(), "language": language})
        assert shown() == description


def test_a_prompt_goes_expanded_and_a_skill_as_codexs_own(ide):
    client, workspace, log = ide
    _write(workspace / ".codex" / "prompts" / "revisar.md", "---\ndescription: Revisar\n---\nRevise o código. Foco: $ARGUMENTS\n")
    skill = workspace / ".agents" / "skills" / "deploy" / "SKILL.md"
    _write(skill, "---\nname: deploy\ndescription: Publicar\n---\nPublique.\n")
    conv = _start(client)
    client.post(f"{API}/{conv}/send", json={"text": "/revisar os testes"})
    _wait(conv, "done")
    client.post(f"{API}/{conv}/send", json={"text": "/deploy agora"})
    _wait(conv, "done", 2)
    client.post(f"{API}/{conv}/send", json={"text": "/nada disso"})
    _wait(conv, "done", 3)
    first, second, third = (turn["input"] for turn in _sent(log, "turn/start"))
    assert first == [{"type": "text", "text": "Revise o código. Foco: os testes"}]
    assert second == [{"type": "text", "text": "$deploy agora"}, {"type": "skill", "name": "deploy", "path": str(skill)}]
    assert third == [{"type": "text", "text": "/nada disso"}]  # not a prompt: as typed
    # on screen, what the user typed
    assert [e["text"] for e in codex.CONVERSATIONS[conv].events if e["kind"] == "user"] == [
        "/revisar os testes", "/deploy agora", "/nada disso"]


def test_a_new_prompt_and_the_examples(ide):
    client, workspace, _ = ide
    assert client.post(f"{API}/prompts", json={"name": "/Meu-Prompt"}).json() == {"path": ".codex/prompts/meu-prompt.md"}
    assert "$ARGUMENTS" in (workspace / ".codex" / "prompts" / "meu-prompt.md").read_text()
    assert client.post(f"{API}/prompts", json={"name": "meu-prompt"}).status_code == 409
    assert client.post(f"{API}/prompts", json={"name": "não vale"}).status_code == 400
    written = client.post(f"{API}/prompts/starters").json()["written"]
    assert written and all((workspace / ".codex" / "prompts" / f"{n}.md").is_file() for n in written)


def test_a_skill_file_installs_for_the_project_or_the_user(ide, tmp_path):
    import io
    import zipfile
    client, workspace, _ = ide
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as z:
        z.writestr("relatorio/SKILL.md", "---\nname: relatorio\ndescription: Faz relatórios. E mais.\n---\nx\n")
        z.writestr("relatorio/modelo.txt", "m")
    body = data.getvalue()
    info = client.post(f"{API}/skills/inspect", content=body).json()
    assert info == {"name": "relatorio", "description": "Faz relatórios.", "installed": {"user": False, "workspace": False}}
    assert client.post(f"{API}/skills/install", params={"scope": "workspace"}, content=body).json()["scope"] == "workspace"
    assert (workspace / ".agents" / "skills" / "relatorio" / "modelo.txt").read_text() == "m"
    client.post(f"{API}/skills/install", params={"scope": "user"}, content=body)
    assert (tmp_path / "codex-home" / "skills" / "relatorio" / "SKILL.md").is_file()
    assert client.post(f"{API}/skills/install", params={"scope": "user"}, content=body).status_code == 409
    bad = client.post(f"{API}/skills/inspect", content=b"nada")
    assert bad.status_code == 400 and ".zip" in bad.json()["detail"]


def test_shown_command_takes_the_shell_off():
    assert codex.shown_command("/usr/bin/zsh -lc 'ls -la; cat a.txt'") == "ls -la; cat a.txt"
    assert codex.shown_command('bash -lc "echo \\"oi\\""') == 'echo "oi"'
    assert codex.shown_command('"C:\\\\Windows\\\\pwsh.exe" -NoProfile -Command "Get-ChildItem"') == "Get-ChildItem"
    assert codex.shown_command("git status") == "git status"
    assert codex.shown_command("echo 'unclosed") == "echo 'unclosed"


def test_apply_diff():
    before = "a\nb\nc\n"
    assert codex.apply_diff(before, "@@ -2 +2,2 @@\n b\n+b2\n") == "a\nb\nb2\nc\n"
    assert codex.apply_diff(before, "@@ -1,2 +1 @@\n-a\n b\n@@ -3 +2 @@\n-c\n+C\n") == "b\nC\n"
    assert codex.apply_diff("", "@@ -0,0 +1,2 @@\n+x\n+y\n") == "x\ny\n"
    assert codex.apply_diff(before, "@@ -2 +2 @@\n-z\n+y\n") is None  # it doesn't fit


def test_the_codex_of_vs_codes_extension_newest_first(tmp_path):
    name = "codex.exe" if os.name == "nt" else "codex"
    for version in ("26.909.1", "26.1021.22027", "26.1001.5"):
        exe = tmp_path / ".vscode-server" / "extensions" / f"openai.chatgpt-{version}-linux-x64" / "bin" / "linux-x86_64" / name
        exe.parent.mkdir(parents=True)
        exe.write_text("")
    assert "26.1021.22027" in codex._extension_codex(tmp_path)
    assert codex._extension_codex(tmp_path / "vazio") is None


def test_the_codex_of_the_codex_app_newest_first(tmp_path):
    bin_dir = tmp_path / "OpenAI" / "Codex" / "bin"
    for n, folder in enumerate(("9614f1d9b40d9c4f", "77fbd4d52e601e0a", "34ab3e1324cc55b5")):
        (bin_dir / folder).mkdir(parents=True)
        if folder == "77fbd4d52e601e0a":
            (bin_dir / folder / "rg.exe").write_text("")  # a helper's folder, no codex in it
            continue
        exe = bin_dir / folder / "codex.exe"
        exe.write_text("")
        os.utime(exe, (1_000_000 + n, 1_000_000 + n))
    assert codex._app_codex(tmp_path) == str(bin_dir / "34ab3e1324cc55b5" / "codex.exe")
    assert codex._app_codex(tmp_path / "vazio") is None


def test_a_message_the_company_forbids_never_reaches_codex(ide, monkeypatch, tmp_path):
    import vault
    client, _, log = ide
    monkeypatch.setattr(vault, "policy", lambda refresh=False: {
        **vault.OPEN, "prompt_detectors": ["secret"], "prompt_terms": [], "locked": False,
        "sources": [], "known": True})
    monkeypatch.setattr(vault, "record", lambda *a, **k: None)
    conv = _start(client)
    held = client.post(f"{API}/{conv}/send", json={"text": "use a chave sk-ant-api03-" + "x" * 40})
    assert held.status_code == 403 and "sk-ant" not in held.json()["detail"]
    assert codex.CONVERSATIONS[conv].events == []
    assert not any(m.get("method") == "turn/start" for m in _log(log)) if log.exists() else True
    assert client.post(f"{API}/{conv}/send", json={"text": "oi"}).json()["ok"]
    _wait(conv, "done")


# --- on a company's server, with the project on the person's machine ----------------------

@pytest.fixture
def machine(ide, monkeypatch):
    """A hosted editor whose plugins' tools stand in for an assistant's own (the enterprise's
    maquina): what each was asked is kept with the window it was asked in."""
    import plugins
    asked = []

    def free(args):
        asked.append(("free", codex.mcp.window.get()))
        return args.get("comando") == "git status"

    def before(args):
        asked.append(("before", codex.mcp.window.get()))
        return "linha dois\n" if args["arquivo"] == "nota.txt" else ""

    tools = {
        "maquina_ler": {"native": "Read", "read_only": True, "native_input": lambda a: {"file_path": a["arquivo"], "offset": None}},
        "maquina_editar": {"native": "Edit", "native_input": lambda a: {
            "file_path": a["arquivo"], "old_string": a["de"], "new_string": a["para"]}},
        "maquina_escrever": {"native": "Write", "before": before,
                             "native_input": lambda a: {"file_path": a["arquivo"], "content": a["conteudo"]}},
        "maquina_rodar": {"native": "Bash", "read_only": free, "always": lambda a: a["comando"].split()[0],
                          "native_input": lambda a: {"command": a["comando"]}},
        "bancos_gravar": {},
    }
    monkeypatch.setattr(plugins, "agent_tools", lambda: tools)
    return (*ide, asked)


def _ask(conv: str, count: int = 1) -> dict:
    return [e for e in _wait(conv, "approval", count) if e["kind"] == "approval"][-1]


EDIT = '{"arquivo": "nota.txt", "de": "linha dois", "para": "linha 2"}'


@pytest.mark.parametrize("mode", ["ask", "edits", "plan"])
def test_with_the_project_elsewhere_codex_has_nothing_of_its_own_in_any_mode(machine, mode):
    client, _, log, _ = machine
    conv = _start(client, mode=mode)
    client.post(f"{API}/{conv}/send", json={"text": "oi"})
    _wait(conv, "done")
    (thread,), (turn,) = _sent(log, "thread/start"), _sent(log, "turn/start")
    assert thread["approvalPolicy"] == turn["approvalPolicy"] == codex.GRANULAR
    assert thread["sandbox"] == "read-only" and turn["sandboxPolicy"] == {"type": "readOnly"}
    config = thread["config"]
    assert config["features"]["shell_tool"] is False and config["features"]["apps"] is False
    assert config["web_search"] == "disabled" and config["agents"] == {"enabled": False}
    assert config["mcp_servers"]["editor"]["tool_timeout_sec"] > 660  # a command of the machine's may take that
    assert "mcp__editor__maquina_rodar (for Bash)" in thread["developerInstructions"]
    assert str(machine[1]) not in thread["developerInstructions"]  # the folder here isn't the project


@pytest.mark.parametrize("text", ["edite", "rode"])
@pytest.mark.parametrize("mode", ["ask", "edits"])
def test_what_codex_would_do_on_the_server_itself_is_refused_without_asking(machine, text, mode):
    client, workspace, log, _ = machine
    conv = _start(client, mode=mode)
    client.post(f"{API}/{conv}/send", json={"text": text})
    events = _wait(conv, "done")
    assert _answers(log) == [{"decision": "decline"}]
    assert not [e for e in events if e["kind"] in ("approval", "auto")]
    assert "linha dois" in (workspace / "nota.txt").read_text() and not (workspace / "quatro.txt").exists()


def test_an_edit_on_the_persons_machine_asks_as_an_edit_and_says_the_very_call(machine):
    client, _, log, _ = machine
    conv = _start(client)
    client.post(f"{API}/{conv}/send", json={"text": f"ferramenta maquina_editar {EDIT}"})
    ask = _ask(conv)
    assert ask["type"] == "edit" and ask["outside"] == []
    assert ask["changes"] == [{"path": "nota.txt", "kind": "update", "diff": "", "before": "linha dois", "after": "linha 2"}]
    # what the person's machine compares with the call that comes (the core's remote.py)
    assert ask["name"] == "Edit" and ask["asked"] == json.loads(EDIT)
    card = next(e for e in codex.CONVERSATIONS[conv].events if e["kind"] == "tool")
    assert card["type"] == "edit" and card["via"] == "mcp__editor__maquina_editar"
    client.post(f"{API}/{conv}/approve", json={"id": ask["id"], "allow": True})
    _wait(conv, "done")
    assert _answers(log) == [{"action": "accept", "content": None}]


def test_a_file_written_whole_shows_what_was_there(machine):
    client, _, _, _ = machine
    conv = _start(client)
    for at, (name, kind, before) in enumerate([("nota.txt", "update", "linha dois\n"), ("nova.txt", "add", "")], 1):
        client.post(f"{API}/{conv}/send", json={"text": f'ferramenta maquina_escrever {{"arquivo": "{name}", "conteudo": "x"}}'})
        change, = _ask(conv, at)["changes"]
        assert (change["path"], change["kind"], change["before"], change["after"]) == (name, kind, before, "x")
        client.post(f"{API}/{conv}/approve", json={"id": "mcp-1", "allow": False})
        _wait(conv, "done", at)


def test_edit_alone_lets_edits_go_and_never_a_command_nor_another_plugins_tool(machine):
    client, _, log, _ = machine
    conv = _start(client, mode="edits")
    client.post(f"{API}/{conv}/send", json={"text": f"ferramenta maquina_editar {EDIT}"})
    assert {"kind": "auto", "id": "mcp-1"} in _wait(conv, "done")
    client.post(f"{API}/{conv}/send", json={"text": 'ferramenta maquina_rodar {"comando": "rm x"}'})
    ask = _ask(conv)
    assert (ask["type"], ask["command"], ask["name"], ask["prefix"]) == ("command", "rm x", "Bash", "rm")
    client.post(f"{API}/{conv}/approve", json={"id": ask["id"], "allow": False})
    _wait(conv, "done", 2)
    client.post(f"{API}/{conv}/send", json={"text": "ferramenta bancos_gravar"})
    ask = _ask(conv, 2)
    assert ask["type"] == "mcp" and "asked" not in ask
    client.post(f"{API}/{conv}/approve", json={"id": ask["id"], "allow": False})
    _wait(conv, "done", 3)
    assert [a["action"] for a in _answers(log)] == ["accept", "decline", "decline"]


@pytest.mark.parametrize("path", ["/etc/passwd", "../fora.txt", "C:/fora.txt", "a/../../fora.txt"])
def test_edit_alone_still_asks_for_a_file_outside_the_project(machine, path):
    client, _, _, _ = machine
    conv = _start(client, mode="edits")
    client.post(f"{API}/{conv}/send", json={"text": f'ferramenta maquina_editar {{"arquivo": "{path}", "de": "a", "para": "b"}}'})
    assert _ask(conv)["outside"] == [path]


def test_the_plan_mode_changes_nothing_on_the_persons_machine(machine):
    client, _, log, _ = machine
    conv = _start(client, mode="plan")
    client.post(f"{API}/{conv}/send", json={"text": f"ferramenta maquina_editar {EDIT}"})
    events = _wait(conv, "done")
    assert _answers(log) == [{"action": "decline", "content": None}]
    assert not [e for e in events if e["kind"] == "approval"]


def test_a_call_that_reads_running_beside_never_lets_one_that_writes_through(machine):
    client, _, log, _ = machine
    conv = _start(client)
    client.post(f"{API}/{conv}/send", json={"text": f"ferramenta maquina_editar {EDIT} junto maquina_ler"})
    ask = _ask(conv)  # not taken for the read, the last one started
    assert ask["id"] == "mcp-1" and ask["name"] == "Edit" and _answers(log) == []


def test_each_window_has_its_own_conversation_and_its_tools_are_asked_in_it(machine):
    client, _, log, asked = machine
    one, two = _start(client, "w1"), _start(client, "w2")
    assert set(codex.CONVERSATIONS) == {one, two}
    client.post(f"{API}/{two}/send", json={"text": 'ferramenta maquina_rodar {"comando": "git status"}'})
    assert {"kind": "auto", "id": "mcp-1"} in _wait(two, "done")  # the machine says it only reads
    assert asked == [("free", "w2")]
    headers = _sent(log, "thread/start")[0]["config"]["mcp_servers"]["editor"]["http_headers"]
    assert headers[codex.mcp.WINDOW] == "w2" and headers[codex.mcp.ASSISTANT] == "codex"
    again = _start(client, "w2")  # a new conversation there: that window's ends, the other's stays
    assert set(codex.CONVERSATIONS) == {one, again}
    assert _sent(log, "thread/unsubscribe") == [{"threadId": "th-1"}]
    for n in range(codex.WINDOWS):
        _start(client, f"x{n}")
    assert len(codex.CONVERSATIONS) == codex.WINDOWS and one not in codex.CONVERSATIONS


def test_on_a_server_the_sign_in_is_by_a_code_and_may_be_given_up(ide, monkeypatch):
    import vault
    client, _, log = ide
    with monkeypatch.context() as only:  # the machine's file names the server this editor is
        assert codex.hosted() is False
        only.setattr(vault, "managed", lambda: {"server": {"url": "https://x"}})
        assert codex.hosted() is True
    monkeypatch.setattr(codex, "hosted", lambda: True)
    assert client.get(f"{API}/available").json()["hosted"] is True
    assert client.post(f"{API}/login").json() == {"url": "https://auth.example/codigo", "code": "ABCD-1234"}
    assert _sent(log, "account/login/start") == [{"type": "chatgptDeviceCode"}]
    assert client.get(f"{API}/login").json() == {"done": False, "ok": False, "error": None}
    client.post(f"{API}/login/cancel")
    assert _sent(log, "account/login/cancel") == [{"loginId": "l-2"}]
    assert client.get(f"{API}/login").json()["given_up"] is True


def test_going_on_with_a_conversation_left_in_another_window_brings_it_here(machine):
    """A window closed leaves its conversation behind, still holding the thread: resumed in another
    one, what Codex says goes to that one, and its tools act there."""
    client, _, log, _ = machine
    closed = _start(client, "w1")
    client.post(f"{API}/{closed}/send", json={"text": "oi"})
    _wait(closed, "done")
    here = _start(client, "w2", resume=codex.CONVERSATIONS[closed].thread_id)
    assert set(codex.CONVERSATIONS) == {here}
    client.post(f"{API}/{here}/send", json={"text": "oi"})
    assert any(e["kind"] == "text" and e["text"] == "Olá" for e in _wait(here, "done"))
    assert _sent(log, "thread/unsubscribe") == [{"threadId": "th-1"}]  # let go first: the settings below are taken
    headers = _sent(log, "thread/resume")[0]["config"]["mcp_servers"]["editor"]["http_headers"]
    assert headers[codex.mcp.WINDOW] == "w2"


def test_the_diff_of_a_windows_1252_file(tmp_path):
    """An edit to a file Excel saved (Windows-1252, CRLF) shows its diff, as the editor reads it."""
    (tmp_path / "nomes.csv").write_bytes("nome\r\nJoão\r\n".encode("cp1252"))
    (tmp_path / "logo.png").write_bytes(b"\x89PNG\x00\xff")
    w = codex.where(tmp_path)
    got = codex.changes(w, [
        {"path": str(w.folder / "nomes.csv"), "kind": {"type": "update"}, "diff": "@@ -2 +2 @@\n-João\n+Joana\n"},
        {"path": str(w.folder / "logo.png"), "kind": {"type": "update"}, "diff": "@@ -1 +1 @@\n-a\n+b\n"}])
    assert (got[0]["before"], got[0]["after"]) == ("nome\nJoão\n", "nome\nJoana\n")
    assert "before" not in got[1]  # binary: the diff alone



def test_the_same_act_has_the_same_words_as_in_claude_codes_panel():
    """Allowing an edit, running a command, the «edit on its own» mode: the two assistants side by
    side in the column say each with the same words, in both languages."""
    import re
    here = Path(__file__).resolve().parent
    same = ["allowEdit", "allow", "allowAndEdit", "approveEdits", "deny", "run", "alwaysAllow",
            "allowed", "denied", "auto", "modeEdits", "modeEditsShort"]
    for lang in ("pt-BR.js", "en.js"):
        def words(plugin, prefix):
            text = (here.parent / plugin / "locales" / lang).read_text(encoding="utf-8")
            return {k: v for k, v in re.findall(rf'"{prefix}\.(\w+)":\s*"((?:[^"\\]|\\.)*)"', text)}
        claude, codex_ = words("claude-code", "agent"), words("codex", "codex")
        assert {k: claude[k] for k in same} == {k: codex_[k] for k in same}, lang
