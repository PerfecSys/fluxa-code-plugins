"""A stand-in for `claude -p` for the plugin's tests (test_claude_code.py), named test_* so the
builds leave it out as they leave the tests — it has none of its own. With stream-json in and out: it speaks the protocol the
editor's assistant relies on (events on stdout, the PreToolUse hook from --settings,
control requests on stdin) and obeys these messages: "write <file> <text>", "run <command>"
(Bash) and "ps <command>" (PowerShell, as on Windows) — ask the hook, then do it —
"agent <command>": a subagent runs the command (the Agent tool, the task events and the
subagent's own tool with parent_tool_use_id, as Claude Code 2.1 prints them) — and
"quiet <command>": done without a tool of its own, as a subagent's work shows — and "tool <name> <JSON>":
a tool of the editor's own (MCP), asked to the hook like any. CE_FAKE_LOG names a file where it writes
its arguments and every line it reads. With CLAUDE_CONFIG_DIR (never the real ~/.claude) it
keeps the conversation's transcript there, as Claude Code does, and --resume goes on in it."""

import json
import os
import re
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

SESSION = {"id": "fake-session"}


def out(event: dict) -> None:
    print(json.dumps(event), flush=True)


def record(entry: dict) -> None:
    """A line of the transcript: <CLAUDE_CONFIG_DIR>/projects/<cwd, - for every other
    character>/<session>.jsonl, compact JSON with Claude Code's bookkeeping around it."""
    home = os.environ.get("CLAUDE_CONFIG_DIR")
    if not home:
        return
    folder = Path(home) / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(Path.cwd()))
    folder.mkdir(parents=True, exist_ok=True)
    line = {"parentUuid": None, "isSidechain": False, "userType": "external", "cwd": str(Path.cwd()),
            "sessionId": SESSION["id"], "version": "9.9.9", **entry, "uuid": str(uuid.uuid4()),
            "timestamp": datetime.now(timezone.utc).isoformat()}
    with open(folder / f"{SESSION['id']}.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(line, ensure_ascii=False, separators=(",", ":")) + "\n")


def say(event: dict) -> None:
    """An answer or a tool's result: printed, and kept in the transcript."""
    out(event)
    record(event)


def log(entry: dict) -> None:
    if os.environ.get("CE_FAKE_LOG"):
        with open(os.environ["CE_FAKE_LOG"], "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")


def control(msg: dict) -> None:
    request = msg["request"]
    out({"type": "control_response", "response": {
        "subtype": "success", "request_id": msg["request_id"], "response": {}}})
    if request["subtype"] == "set_permission_mode":
        out({"type": "system", "subtype": "status", "status": None,
             "permissionMode": request["mode"]})


def use(hook: str, tool_id: str, name: str, inp: dict) -> tuple[bool, str]:
    """The tool as Claude Code runs it: announced, asked to the hook, done if allowed."""
    say({"type": "assistant", "message": {"role": "assistant", "content": [
        {"type": "tool_use", "id": tool_id, "name": name, "input": inp}]}})
    asked = subprocess.run(hook, shell=True, capture_output=True, text=True, input=json.dumps(
        {"hook_event_name": "PreToolUse", "tool_name": name, "tool_input": inp,
         "tool_use_id": tool_id}))
    decision = json.loads(asked.stdout)["hookSpecificOutput"]
    if decision["permissionDecision"] != "allow":
        return False, decision["permissionDecisionReason"]
    if name.startswith("mcp__"):  # a tool of the editor's: Claude Code calls its server, the tests don't
        return True, "feito"
    if name == "Write":
        target = Path(inp["file_path"])
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(inp["content"], encoding="utf-8")
        return True, f"File created successfully at: {target}"
    if name == "PowerShell" and os.name == "nt":  # as Claude Code's own PowerShell tool
        done = subprocess.run(["powershell", "-NoProfile", "-Command", inp["command"]],
                              capture_output=True, text=True, check=False)
    else:
        done = subprocess.run(inp["command"], shell=True, capture_output=True, text=True)
    return True, done.stdout


def auth(command: str) -> None:
    """`claude auth status|login|logout`; CE_FAKE_AUTH names the file that says who is signed
    in (no file named: someone is). The sign-in page's code that works: good-code."""
    state = Path(os.environ["CE_FAKE_AUTH"]) if os.environ.get("CE_FAKE_AUTH") else None
    known = state and state.exists()
    signed = json.loads(state.read_text())["loggedIn"] if known else state is None
    match command:
        case "status":
            print(json.dumps({"loggedIn": signed, "authMethod": "claude.ai" if signed else "none",
                              "email": "ana@example.com" if signed else None,
                              "subscriptionType": "max" if signed else None}))
        case "logout":
            state.write_text(json.dumps({"loggedIn": False}))
            print("Successfully logged out from your Anthropic account.")
        case "login":
            url = "https://claude.com/cai/oauth/authorize?code=true&state=abc"
            print("Opening browser to sign in…")
            print(f"If the browser didn't open, visit: \x1b]8;;{url}\x1b\\{url}\x1b]8;;\x1b\\")
            print("Paste code here if prompted > ", end="", flush=True)
            if os.environ.get("CE_FAKE_LOGIN_BROWSER"):
                # as on Windows: the page it opened itself answers, no code pasted
                time.sleep(float(os.environ["CE_FAKE_LOGIN_BROWSER"]))
                state.write_text(json.dumps({"loggedIn": True}))
                print("\nLogin successful.")
                return
            if sys.stdin.readline().strip() != "good-code":
                print("\nOAuth error: Invalid code")
                sys.exit(1)
            state.write_text(json.dumps({"loggedIn": True}))
            print("\nLogin successful.")


def main() -> None:
    args = sys.argv[1:]
    if "--version" in args:
        print("9.9.9 (Claude Code)")
        return
    if args[:1] == ["auth"]:
        auth(args[1])
        return
    log({"argv": args, "check": os.environ.get("FLUXA_PROMPT_CHECK_URL")})
    settings = json.loads(args[args.index("--settings") + 1])
    hook = settings["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
    if "--resume" in args:
        SESSION["id"] = args[args.index("--resume") + 1]
    elif os.environ.get("CLAUDE_CONFIG_DIR"):
        SESSION["id"] = str(uuid.uuid4())  # a transcript of its own for each conversation
    out({"type": "system", "subtype": "init", "session_id": SESSION["id"], "model": "fake"})
    for line in sys.stdin:
        msg = json.loads(line)
        log({"stdin": msg})
        if msg["type"] == "control_request":
            control(msg)
            continue
        record({"type": "queue-operation", "operation": "enqueue"})  # bookkeeping, not the user's
        record({"type": "user", "message": msg["message"], "promptSource": "sdk"})
        content = msg["message"]["content"]
        text = content if isinstance(content, str) else content[-1]["text"]
        verb, _, rest = text.partition(" ")
        tool_id = f"toolu_{uuid.uuid4().hex[:12]}"  # unique, across --resume too
        if verb == "quiet":
            subprocess.run(rest, shell=True, capture_output=True)
        if verb == "agent":
            task = f"a{uuid.uuid4().hex[:16]}"
            say({"type": "assistant", "message": {"role": "assistant", "content": [
                {"type": "tool_use", "id": tool_id, "name": "Agent",
                 "input": {"description": "Rodar um comando", "prompt": rest, "subagent_type": "general-purpose"}}]}})
            out({"type": "system", "subtype": "thinking_tokens", "estimated_tokens": 50, "estimated_tokens_delta": 50})
            out({"type": "system", "subtype": "task_started", "task_id": task, "tool_use_id": tool_id,
                 "description": "Rodar um comando", "subagent_type": "general-purpose", "is_backgrounded": False,
                 "spawn_depth": 1, "task_type": "local_agent", "prompt": rest})
            out({"type": "user", "parent_tool_use_id": tool_id, "message": {"role": "user", "content": rest}})
            time.sleep(float(os.environ.get("CE_FAKE_SLOW", "0")))
            sub_id = f"toolu_{uuid.uuid4().hex[:12]}"
            out({"type": "assistant", "parent_tool_use_id": tool_id, "message": {"role": "assistant", "content": [
                {"type": "tool_use", "id": sub_id, "name": "Bash", "input": {"command": rest}}]}})
            asked = subprocess.run(hook, shell=True, capture_output=True, text=True, input=json.dumps(
                {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": rest},
                 "tool_use_id": sub_id}))
            allowed = json.loads(asked.stdout)["hookSpecificOutput"]["permissionDecision"] == "allow"
            result = subprocess.run(rest, shell=True, capture_output=True, text=True).stdout if allowed else "denied"
            out({"type": "user", "parent_tool_use_id": tool_id, "message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": sub_id, "content": result, "is_error": not allowed}]}})
            out({"type": "system", "subtype": "task_progress", "task_id": task, "tool_use_id": tool_id,
                 "description": "Running the command", "subagent_type": "general-purpose",
                 "usage": {"total_tokens": 1234, "tool_uses": 1, "duration_ms": 10}, "last_tool_name": "Bash"})
            time.sleep(float(os.environ.get("CE_FAKE_SLOW", "0")))
            out({"type": "system", "subtype": "task_notification", "task_id": task, "tool_use_id": tool_id,
                 "status": "completed", "summary": f"Saída: {result.strip()[:60]}"})
            say({"type": "user", "message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": tool_id, "content": [{"type": "text", "text": f"Saída: {result}"}],
                 "is_error": False}]}})
        if verb == "tool":  # "tool <name> <its arguments, in JSON>": a tool of the editor's (MCP)
            name, arguments = rest.split(" ", 1)
            ok, result = use(hook, tool_id, name, json.loads(arguments))
            say({"type": "user", "message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": tool_id, "content": result, "is_error": not ok}]}})
        if verb in ("write", "run", "ps"):
            if verb == "write":
                name, content = rest.split(" ", 1)
                ok, result = use(hook, tool_id, "Write",
                                 {"file_path": str(Path.cwd() / name), "content": content})
            else:
                ok, result = use(hook, tool_id, "PowerShell" if verb == "ps" else "Bash", {"command": rest})
            say({"type": "user", "message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": tool_id, "content": result,
                 "is_error": not ok}]}})
        out({"type": "stream_event", "event": {"delta": {"type": "text_delta", "text": "Pro"}}})
        say({"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "text", "text": "Pronto."}]}})
        out({"type": "result", "subtype": "success", "is_error": False, "result": "Pronto.",
             "num_turns": 1})


if __name__ == "__main__":
    main()
