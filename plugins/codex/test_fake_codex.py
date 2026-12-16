"""A stand-in for `codex app-server` in the tests (the real one would spend the user's plan):
the same JSON-RPC, a message a line, and a script for each turn by what the message says —
"oi" answers, "edite" changes nota.txt (asking first), "rode" runs a command (asking first),
"ferramenta <name>" calls a tool of the editor's MCP server, "pergunte" asks the plan mode's
questions, "plano" writes a plan, "demore" waits to be interrupted, "morra" ends the process.
Skills: the project's (.agents/skills, .codex/skills), the user's and the system's (in
$FAKE_CODEX_HOME/skills) and the extra roots' (named <its Claude plugin's name>:<folder>).
Everything it receives goes to $FAKE_CODEX_LOG (a JSON object a line). Named test_* so the
builds leave it out."""

import glob
import json
import os
import sys
import time

LOG = os.environ.get("FAKE_CODEX_LOG")
THREAD = {"model": "gpt-x"}
HOME = os.environ.get("FAKE_CODEX_HOME", "/tmp/fake-codex-home")
ROOTS: list[str] = []  # skills/extraRoots/set
SIGNED_IN = [not os.environ.get("FAKE_CODEX_LOGGED_OUT")]  # account/logout and the login change it
turns = 0
server_requests = 900


def log(msg):
    if LOG:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(msg) + "\n")


def send(msg):
    sys.stdout.write(json.dumps(msg) + "\n")
    sys.stdout.flush()


def notify(method, **params):
    send({"method": method, "params": params})


def read():
    line = sys.stdin.readline()
    if not line:
        sys.exit(0)
    msg = json.loads(line)
    log(msg)
    return msg


def ask(method, params):
    """A request of the server's: the client's answer (other messages meanwhile handled)."""
    global server_requests
    server_requests += 1
    rid = server_requests
    send({"id": rid, "method": method, "params": params})
    while True:
        msg = read()
        if msg.get("id") == rid and "method" not in msg:
            notify("serverRequest/resolved", threadId=params["threadId"], requestId=rid)
            return msg.get("result") or {}
        handle(msg)


def item(kind, tid, turn, it):
    notify(f"item/{kind}", threadId=tid, turnId=turn, item=it)


def run_turn(tid, turn, text, cwd):
    notify("turn/started", threadId=tid, turn={"id": turn, "status": "inProgress", "items": []})
    status, error = "completed", None
    base = {"threadId": tid, "turnId": turn, "startedAtMs": 0}
    if "edite" in text:
        path = os.path.join(cwd, "nota.txt")
        change = {"path": path, "kind": {"type": "update", "move_path": None}, "diff": "@@ -2 +2 @@\n-linha dois\n+linha 2\n"}
        it = {"type": "fileChange", "id": "patch-1", "changes": [change], "status": "inProgress"}
        item("started", tid, turn, it)
        decision = ask("item/fileChange/requestApproval", {**base, "itemId": "patch-1", "reason": None})["decision"]
        if decision in ("accept", "acceptForSession"):
            with open(path, encoding="utf-8") as f:
                body = f.read()
            with open(path, "w", encoding="utf-8") as f:
                f.write(body.replace("linha dois", "linha 2"))
        item("completed", tid, turn, {**it, "status": "completed" if decision.startswith("accept") else "declined"})
    elif "rode" in text:
        command = "/bin/zsh -lc 'echo 4 > quatro.txt'"
        it = {"type": "commandExecution", "id": "exec-1", "command": command, "cwd": cwd, "status": "inProgress",
              "commandActions": [], "aggregatedOutput": None, "exitCode": None}
        item("started", tid, turn, it)
        decision = ask("item/commandExecution/requestApproval",
                       {**base, "itemId": "exec-1", "command": command, "cwd": cwd, "reason": "Posso gravar?"})["decision"]
        if decision in ("accept", "acceptForSession"):
            with open(os.path.join(cwd, "quatro.txt"), "w", encoding="utf-8") as f:
                f.write("4\n")
            item("completed", tid, turn, {**it, "status": "completed", "aggregatedOutput": "", "exitCode": 0})
        else:
            item("completed", tid, turn, {**it, "status": "declined"})
    elif "ferramenta" in text:
        tool = text.split("ferramenta", 1)[1].split()[0]
        # "ferramenta <name> {…}": its arguments; "junto <name>": another call running beside it, started after it
        given = text[text.index("{"):text.rindex("}") + 1] if "{" in text else '{"conexao": "x"}'
        arguments = json.loads(given)
        it = {"type": "mcpToolCall", "id": "mcp-1", "server": "editor", "tool": tool, "status": "inProgress",
              "arguments": arguments, "result": None, "error": None}
        item("started", tid, turn, it)
        meta = {"codex_approval_kind": "mcp_tool_call", "tool_params": arguments}
        if "junto" in text:
            beside = text.split("junto", 1)[1].split()[0]
            item("started", tid, turn, {**it, "id": "mcp-2", "tool": beside, "arguments": {}})
            meta["tool_name"] = tool  # what Codex 0.173.0 says of each request
        action = ask("mcpServer/elicitation/request", {
            "threadId": tid, "turnId": turn, "serverName": "editor", "mode": "form", "requestedSchema": {},
            "message": f'Allow the editor MCP server to run tool "{tool}"?', "_meta": meta})["action"]
        if action == "accept":
            item("completed", tid, turn, {**it, "status": "completed",
                                          "result": {"content": [{"type": "text", "text": "feito"}]}})
        else:
            item("completed", tid, turn, {**it, "status": "failed", "error": {"message": "user rejected MCP tool call"}})
    elif "pergunte" in text:
        answers = ask("item/tool/requestUserInput", {**base, "itemId": "q-1", "isBlocking": True, "questions": [
            {"id": "lado", "header": "Lado", "question": "Qual lado?", "options": [
                {"label": "Esquerda", "description": "a de sempre"}, {"label": "Direita", "description": "a outra"}]}]})
        picked = answers["answers"]["lado"]["answers"][0]
        item("completed", tid, turn, {"type": "agentMessage", "id": "m-q", "text": f"Escolheu {picked}"})
    elif "plano" in text:
        item("completed", tid, turn, {"type": "plan", "id": f"{turn}-plan", "text": "# Plano\n\n- um passo"})
    elif "demore" in text:
        while True:
            msg = read()
            if msg.get("method") == "turn/interrupt":
                send({"id": msg["id"], "result": {}})
                status = "interrupted"
                break
            handle(msg)
    elif "morra" in text:
        sys.stderr.write("\x1b[31mERROR\x1b[0m o fim\n")
        sys.stderr.flush()
        os._exit(3)
    else:
        item("started", tid, turn, {"type": "agentMessage", "id": "m-1", "text": ""})
        for part in ("Ol", "á"):
            notify("item/agentMessage/delta", threadId=tid, turnId=turn, itemId="m-1", delta=part)
        item("completed", tid, turn, {"type": "agentMessage", "id": "m-1", "text": "Olá"})
    notify("turn/completed", threadId=tid, turn={"id": turn, "status": status, "error": error, "items": []})


def skill(path, scope, name=None):
    path = os.path.normpath(path)  # as Codex gives it: the system's separators (glob mixes them on Windows)
    with open(path, encoding="utf-8") as f:
        text = f.read()
    meta = dict(line.split(": ", 1) for line in text.split("---")[1].strip().splitlines() if ": " in line)
    folder = os.path.basename(os.path.dirname(path))
    return {"name": name or meta.get("name") or folder, "description": meta.get("description", ""), "path": path,
            "scope": scope, "enabled": True, "interface": None}


def skills(cwd):
    out = [skill(p, "repo") for base in (".agents", ".codex") for p in sorted(glob.glob(f"{cwd}/{base}/skills/*/SKILL.md"))]
    out += [skill(p, "user") for p in sorted(glob.glob(f"{HOME}/skills/*/SKILL.md"))]
    for root in ROOTS:
        try:
            with open(os.path.join(os.path.dirname(root), ".claude-plugin", "plugin.json"), encoding="utf-8") as f:
                prefix = json.load(f)["name"] + ":"
        except (OSError, ValueError, KeyError):
            prefix = ""
        for p in sorted(glob.glob(f"{root}/*/SKILL.md")):
            out.append(skill(p, "user", prefix + os.path.basename(os.path.dirname(p))))
    out.append({"name": "skill-creator", "description": "Cria skills", "path": f"{HOME}/skills/.system/skill-creator/SKILL.md",
                "scope": "system", "enabled": True})
    return out


def handle(msg):
    global turns
    method, mid, params = msg.get("method"), msg.get("id"), msg.get("params") or {}
    if method is None or mid is None:
        return
    if method == "initialize":
        send({"id": mid, "result": {"userAgent": "fake", "codexHome": HOME, "platformOs": "linux"}})
    elif method == "skills/extraRoots/set":
        ROOTS[:] = params.get("extraRoots") or []
        send({"id": mid, "result": {}})
    elif method == "skills/list":
        send({"id": mid, "result": {"data": [{"cwd": c, "errors": [], "skills": skills(c)} for c in params.get("cwds") or []]}})
    elif method == "account/read":
        account = {"type": "chatgpt", "email": "eu@x.com", "planType": "plus"} if SIGNED_IN[0] else None
        send({"id": mid, "result": {"account": account, "requiresOpenaiAuth": True}})
    elif method == "model/list":
        send({"id": mid, "result": {"data": [
            {"id": "gpt-x", "displayName": "GPT-X", "isDefault": True, "hidden": False, "defaultReasoningEffort": "high",
             "supportedReasoningEfforts": [{"reasoningEffort": "low"}, {"reasoningEffort": "high"}]},
            {"id": "escondido", "displayName": "Escondido", "hidden": True}]}})
    elif method == "thread/start":
        THREAD["cwd"] = params.get("cwd")
        model = os.environ.get("FAKE_CODEX_CONFIG_MODEL", "gpt-x")  # config.toml's
        send({"id": mid, "result": {"thread": {"id": "th-1", "model": model, "turns": []}, "model": model}})
    elif method == "thread/resume":
        THREAD["cwd"] = params.get("cwd")
        turns_ = [] if params.get("excludeTurns") else [{"id": "old-1", "status": "completed", "items": [
            {"type": "userMessage", "id": "u-1", "content": [{"type": "text", "text":
                "# Context from my IDE setup:\n\n## Active file: a.py\n\n## My request for Codex:\nolhe a.py"}]},
            {"type": "commandExecution", "id": "exec-0", "command": "/bin/bash -lc 'cat a.py'", "cwd": params.get("cwd"),
             "status": "completed", "aggregatedOutput": "print(1)\n", "exitCode": 0},
            {"type": "agentMessage", "id": "m-0", "text": "Ele imprime 1."}]}]
        send({"id": mid, "result": {"thread": {"id": params["threadId"], "model": "gpt-x", "turns": turns_}, "model": "gpt-x"}})
    elif method == "thread/list":
        data = [{"id": "th-old", "preview": "# Context from my IDE setup:\n\n## My request for Codex:\nolhe a.py",
                 "updatedAt": 1793546000, "ephemeral": False},
                {"id": "th-revisao", "preview": "Revisão do capítulo", "updatedAt": 1793545000, "ephemeral": False}]
        term = (params.get("searchTerm") or "").lower()
        send({"id": mid, "result": {"data": [d for d in data if term in d["preview"].lower()]}})
    elif method == "turn/start":
        turns += 1
        turn = f"tu-{turns}"
        send({"id": mid, "result": {"turn": {"id": turn, "status": "inProgress", "items": []}}})
        text = "".join(i.get("text", "") for i in params.get("input") or [] if i.get("type") == "text")
        run_turn(params["threadId"], turn, text, THREAD.get("cwd") or os.getcwd())
    elif method == "turn/interrupt":
        send({"id": mid, "result": {}})
    elif method == "account/login/start" and params.get("type") == "chatgptDeviceCode":
        send({"id": mid, "result": {"type": "chatgptDeviceCode", "loginId": "l-2", "userCode": "ABCD-1234",
                                    "verificationUrl": "https://auth.example/codigo"}})  # nobody types it
    elif method in ("account/login/cancel", "thread/unsubscribe"):
        send({"id": mid, "result": {}})
    elif method == "account/login/start":
        send({"id": mid, "result": {"type": "chatgpt", "loginId": "l-1", "authUrl": "https://auth.example/entrar"}})
        time.sleep(0.05)
        SIGNED_IN[0] = True
        notify("account/login/completed", loginId="l-1", success=True, error=None)
    elif method == "account/logout":
        SIGNED_IN[0] = False
        send({"id": mid, "result": {}})
    else:
        send({"id": mid, "error": {"code": -32601, "message": f"unknown {method}"}})


if __name__ == "__main__":
    if "--version" in sys.argv:
        print("codex-cli 9.9.9")
        sys.exit(0)
    while True:
        handle(read())
