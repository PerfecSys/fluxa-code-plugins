"""The LM Studio plugin: its settings (taken once from the editor's config of before it was a
plugin), the models LM Studio lists, and a turn of the conversation — what the model reads goes
ahead, a write comes back as a proposal and the file stays as it was. LM Studio itself is
httpx's MockTransport."""

import json
import os
import re
import string
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

import config_store
from main import app  # loads the plugins
from ce_plugins.lm_studio import settings  # noqa: E402 — the plugin's package (plugins.py)

API = "/api/plugins/lm-studio"
HERE = Path(__file__).resolve().parent
REAL_CLIENT = httpx.AsyncClient


@pytest.fixture
def ide(tmp_path, monkeypatch):
    monkeypatch.setattr(config_store, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(config_store, "_pinned_root", None)
    workspace = tmp_path / "ws"
    workspace.mkdir()
    config_store.save_config({"workspaceRoot": str(workspace)})
    with TestClient(app) as client:
        yield client, workspace


def lm_studio(monkeypatch, handler):
    """LM Studio answers as handler(request) → httpx.Response does."""
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: REAL_CLIENT(transport=httpx.MockTransport(handler), **kw))


def streamed(*chunks):
    body = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
    return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})


def tool_call(name, args, call_id):
    return {"choices": [{"delta": {"tool_calls": [
        {"index": 0, "id": call_id, "function": {"name": name, "arguments": json.dumps(args)}}]}}]}


def events(res):
    return [json.loads(part[len("data: "):]) for part in res.text.split("\n\n") if part.startswith("data: ")]


def test_the_settings_come_once_from_the_editors_config_of_before(ide):
    client, workspace = ide
    config_store.CONFIG_PATH.write_text(json.dumps({
        "workspaceRoot": str(workspace), "lmStudioUrl": "http://pc:1234/v1", "model": "qwen", "contextLength": 4096}))

    got = client.get(f"{API}/settings").json()
    assert (got["lmStudioUrl"], got["model"], got["contextLength"]) == ("http://pc:1234/v1", "qwen", 4096)
    assert got["lmsPath"] == settings.DEFAULTS["lmsPath"]

    assert client.put(f"{API}/settings", json={"model": "llama"}).json()["model"] == "llama"
    mine = json.loads((config_store.CONFIG_PATH.parent / "lm-studio.json").read_text())
    assert (mine["lmStudioUrl"], mine["model"]) == ("http://pc:1234/v1", "llama")
    assert json.loads(config_store.CONFIG_PATH.read_text())["model"] == "qwen"  # the editor's, untouched
    # from now on, its own file
    config_store.CONFIG_PATH.write_text(json.dumps({"workspaceRoot": str(workspace), "model": "outro"}))
    assert client.get(f"{API}/settings").json()["model"] == "llama"


def test_with_nothing_from_before_the_defaults(ide):
    client, _ = ide
    got = client.get(f"{API}/settings").json()
    assert got == settings.DEFAULTS and got["model"] == "" and got["contextLength"] == 8192


def test_the_models_from_either_kind_of_answer_and_lm_studio_closed(ide, monkeypatch):
    client, _ = ide
    answers = iter([{"data": [{"id": "qwen"}, {"id": "llama"}]}, {"models": [{"key": "gemma"}]}])
    lm_studio(monkeypatch, lambda request: httpx.Response(200, json=next(answers)))
    assert client.get(f"{API}/models").json() == ["qwen", "llama"]  # OpenAI's /v1/models
    assert client.get(f"{API}/models").json() == ["gemma"]  # LM Studio's own

    def closed(request):
        raise httpx.ConnectError("connection refused")
    lm_studio(monkeypatch, closed)
    res = client.get(f"{API}/models", headers={"Accept-Language": "pt-BR"})
    assert res.status_code == 502 and "LM Studio" in res.json()["detail"]


def test_a_turn_reads_by_itself_and_a_write_waits_for_the_users_yes(ide, monkeypatch):
    client, workspace = ide
    (workspace / "a.txt").write_text("antes", encoding="utf-8")
    asked = []

    def handler(request):
        body = json.loads(request.content)
        asked.append(body)
        if len(asked) == 1:
            return streamed(tool_call("read_file", {"path": "a.txt"}, "c1"))
        return streamed({"choices": [{"delta": {"content": "Vou trocar."}}]},
                        tool_call("write_file", {"path": "a.txt", "content": "depois"}, "c2"))
    lm_studio(monkeypatch, handler)

    res = client.post(f"{API}/chat", json={"messages": [{"role": "user", "content": "troque"}], "useTools": True})
    got = events(res)

    assert asked[0]["model"] == "" and {t["function"]["name"] for t in asked[0]["tools"]} >= {"read_file", "write_file"}
    assert json.loads(asked[1]["messages"][-1]["content"]) == {"content": "antes"}  # the read went ahead
    assert {"type": "tool_call", "name": "read_file", "args": {"path": "a.txt"}} in got
    assert {"type": "content", "delta": "Vou trocar."} in got
    waiting = next(e for e in got if e["type"] == "awaiting_approval")
    mtime = (workspace / "a.txt").stat().st_mtime_ns // 1_000_000
    assert waiting["proposals"] == [
        {"kind": "write", "toolCallId": "c2", "path": "a.txt", "content": "depois", "oldContent": "antes",
         "encoding": "utf-8", "mtime": mtime}]
    assert got[-1] == {"type": "done"}
    assert (workspace / "a.txt").read_text(encoding="utf-8") == "antes"  # written only after the yes


def propose(client, monkeypatch, path, content="novo"):
    """A turn whose model reads `path` and then proposes writing `content` over it: what it read,
    and the proposal."""
    asked = []

    def handler(request):
        asked.append(json.loads(request.content))
        if len(asked) == 1:
            return streamed(tool_call("read_file", {"path": path}, "c1"))
        return streamed(tool_call("write_file", {"path": path, "content": content}, "c2"))
    lm_studio(monkeypatch, handler)
    got = events(client.post(f"{API}/chat", json={"messages": [{"role": "user", "content": "x"}], "useTools": True}))
    read = json.loads(asked[1]["messages"][-1]["content"])
    return read, next(e for e in got if e["type"] == "awaiting_approval")["proposals"][0]


def test_a_windows_1252_file_is_read_and_written_back_in_its_own_encoding(ide, monkeypatch):
    client, workspace = ide
    (workspace / "nomes.csv").write_bytes("nome;cidade\r\nJoão;São Paulo\r\n".encode("cp1252"))

    read, proposal = propose(client, monkeypatch, "nomes.csv", "nome;cidade\nJoão;Maceió\n")
    assert read == {"content": "nome;cidade\nJoão;São Paulo\n"}  # text, not «binary»
    assert proposal["oldContent"] == "nome;cidade\nJoão;São Paulo\n"  # a diff, not «new file»
    assert proposal["encoding"] == "cp1252" and "unreadable" not in proposal

    # what the panel sends on «Approve» (useChat.js): the file stays Windows-1252, with its CRLF
    res = client.put("/api/fs/file", params={"path": "nomes.csv"}, json={
        "content": proposal["content"], "encoding": proposal["encoding"], "mtime": proposal["mtime"]})
    assert res.status_code == 200
    assert (workspace / "nomes.csv").read_bytes() == "nome;cidade\r\nJoão;Maceió\r\n".encode("cp1252")


def test_approving_doesnt_write_over_a_change_made_after_the_proposal(ide, monkeypatch):
    client, workspace = ide
    target = workspace / "a.txt"
    target.write_text("antes", encoding="utf-8")
    _, proposal = propose(client, monkeypatch, "a.txt")

    target.write_text("mudou por fora", encoding="utf-8")
    later = proposal["mtime"] + 5000
    os.utime(target, ns=(later * 1_000_000, later * 1_000_000))
    res = client.put("/api/fs/file", params={"path": "a.txt"}, json={
        "content": proposal["content"], "encoding": proposal["encoding"], "mtime": proposal["mtime"]})
    assert res.status_code == 409 and res.json()["changed"]
    assert target.read_text(encoding="utf-8") == "mudou por fora"

    # a new file that someone else creates in between isn't written over either
    _, proposal = propose(client, monkeypatch, "novo.txt")
    assert (proposal["oldContent"], proposal["mtime"]) == (None, None)
    (workspace / "novo.txt").write_text("de outro", encoding="utf-8")
    res = client.put("/api/fs/file", params={"path": "novo.txt"}, json={
        "content": proposal["content"], "encoding": proposal["encoding"], "mtime": proposal["mtime"]})
    assert res.status_code == 409 and (workspace / "novo.txt").read_text(encoding="utf-8") == "de outro"


def test_a_binary_file_isnt_offered_as_a_new_one(ide, monkeypatch):
    client, workspace = ide
    (workspace / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\xff\xfe")
    read, proposal = propose(client, monkeypatch, "logo.png")
    assert read == {"error": "Binary file, cannot read as text."}
    assert proposal["unreadable"] is True and proposal["oldContent"] is None and proposal["mtime"]


def test_every_text_has_both_languages_and_the_same_parameters():
    names = lambda text: {f for _, f, _, _ in string.Formatter().parse(text) if f}
    import runpy
    pt, en = (runpy.run_path(str(HERE / "locales" / f))["MESSAGES"] for f in ("pt_BR.py", "en.py"))
    assert pt.keys() == en.keys()
    for key in pt:
        assert names(pt[key]) == names(en[key]), key
    # the interface's: the same keys in both, and every one the plugin's code asks for
    keys = lambda name: set(re.findall(r'^\s*"(lm\.\w+)":', (HERE / "locales" / name).read_text(encoding="utf-8"), re.M))
    assert keys("pt-BR.js") == keys("en.js")
    used = {k for f in HERE.glob("*.js") for k in re.findall(r'\bt\("(lm\.\w+)"', f.read_text(encoding="utf-8"))}
    assert used <= keys("pt-BR.js"), used - keys("pt-BR.js")
