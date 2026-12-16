"""POST /chat: one turn of the conversation with the model loaded in LM Studio, streamed back as
server-sent events. With a folder open, the model has the tools of tools.py: it reads by
itself, and a write or a command comes back as a proposal for the user to approve."""

import json

import httpx
from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from i18n import t

from . import settings
from .tools import APPROVAL_TOOLS, READ_ONLY_TOOLS, TOOLS, execute_read_only_tool, existing_file

router = APIRouter(prefix="/chat")

MAX_TOOL_ROUNDS = 8


class ChatMessage(BaseModel):
    role: str
    content: str | None = None
    tool_calls: list[dict] | None = None
    tool_call_id: str | None = None
    name: str | None = None


class ChatBody(BaseModel):
    messages: list[ChatMessage]
    model: str | None = None
    temperature: float = 0.3
    useTools: bool = False


def _sse(payload: dict) -> bytes:
    return f"data: {json.dumps(payload)}\n\n".encode("utf-8")


def _dump(messages: list[ChatMessage]) -> list[dict]:
    return [m.model_dump(exclude_none=True) for m in messages]


def _safe_args(raw: str | None) -> dict:
    try:
        return json.loads(raw or "{}")
    except json.JSONDecodeError:
        return {}


async def _stream_round(client, url, payload, out):
    """Stream one LM Studio round with tools enabled. Yields SSE bytes for reasoning and
    content deltas as they arrive, while accumulating any tool_calls (which stream as
    fragments that must be concatenated). On completion, stores the reconstructed
    assistant message dict in out["message"] — or an error string in out["error"]."""
    content_parts = []
    tool_acc = {}  # index -> {id, name, arguments}
    async with client.stream("POST", url, json=payload) as resp:
        if resp.status_code >= 400:
            text = await resp.aread()
            out["error"] = t("lm.http", status=resp.status_code, text=text.decode(errors="replace")[:300])
            return
        async for line in resp.aiter_lines():
            if not line or not line.startswith("data:"):
                continue
            data_str = line[5:].strip()
            if data_str == "[DONE]":
                break
            try:
                chunk = json.loads(data_str)
            except json.JSONDecodeError:
                continue
            choices = chunk.get("choices") or []
            if not choices:
                continue
            delta = choices[0].get("delta") or {}
            if delta.get("reasoning_content"):
                yield _sse({"type": "reasoning", "delta": delta["reasoning_content"]})
            if delta.get("content"):
                content_parts.append(delta["content"])
                yield _sse({"type": "content", "delta": delta["content"]})
            for tc in delta.get("tool_calls") or []:
                slot = tool_acc.setdefault(tc.get("index", 0), {"id": None, "name": None, "arguments": ""})
                if tc.get("id"):
                    slot["id"] = tc["id"]
                fn = tc.get("function") or {}
                if fn.get("name"):
                    slot["name"] = fn["name"]
                if fn.get("arguments"):
                    slot["arguments"] += fn["arguments"]

    tool_calls = [
        {
            "id": slot["id"] or f"call_{idx}",
            "type": "function",
            "function": {"name": slot["name"], "arguments": slot["arguments"]},
        }
        for idx, slot in sorted(tool_acc.items())
        if slot["name"]
    ]
    message = {"role": "assistant", "content": "".join(content_parts)}
    if tool_calls:
        message["tool_calls"] = tool_calls
    out["message"] = message


async def _plain_stream(base_url: str, model: str, body: ChatBody):
    """Original behaviour: raw passthrough of LM Studio's streamed deltas. Used when no
    workspace is open, so there is nothing for the agent to act on."""
    payload = {
        "model": model,
        "messages": _dump(body.messages),
        "temperature": body.temperature,
        "stream": True,
    }
    try:
        async with httpx.AsyncClient(timeout=None) as client:
            async with client.stream("POST", f"{base_url}/chat/completions", json=payload) as resp:
                if resp.status_code >= 400:
                    text = await resp.aread()
                    yield _sse({"type": "error", "message": t("lm.http", status=resp.status_code, text=text.decode(errors="replace")[:300])})
                    return
                async for line in resp.aiter_lines():
                    if not line:
                        continue
                    yield f"{line}\n\n".encode("utf-8")
    except httpx.HTTPError as err:
        yield _sse({"type": "error", "message": t("lm.unreachableAt", url=base_url, error=err)})


async def _tool_loop_stream(base_url: str, model: str, body: ChatBody):
    """Agentic turn: lets the model call list_dir/read_file freely, but pauses on any
    write_file/run_command call so the frontend can get human approval before acting.

    Each round is streamed, so reasoning tokens, answer text, and tool calls all reach
    the UI live instead of only at round boundaries."""
    working = _dump(body.messages)
    url = f"{base_url}/chat/completions"
    try:
        # Local models can be slow to generate a full round; only the connect
        # phase gets a short deadline, the read/generation phase is unbounded.
        timeout = httpx.Timeout(None, connect=10)
        async with httpx.AsyncClient(timeout=timeout) as client:
            for _ in range(MAX_TOOL_ROUNDS):
                payload = {
                    "model": model,
                    "messages": working,
                    "temperature": body.temperature,
                    "tools": TOOLS,
                    "stream": True,
                }
                out = {}
                async for evt in _stream_round(client, url, payload, out):
                    yield evt
                if out.get("error"):
                    yield _sse({"type": "error", "message": out["error"]})
                    return

                message = out["message"]
                tool_calls = message.get("tool_calls") or []

                if not tool_calls:
                    # Answer text was already streamed via "content" events.
                    yield _sse({"type": "done"})
                    return

                needs_approval = [tc for tc in tool_calls if tc["function"]["name"] in APPROVAL_TOOLS]
                if needs_approval:
                    # Pause the loop. Every tool_call in this message must eventually get a
                    # tool result before the conversation can resume, so we split them:
                    # approval tools become proposals the human decides on; any read-only
                    # calls mixed into the same message are executed now and their results
                    # handed to the frontend to replay alongside the human's decisions.
                    proposals = []
                    auto_results = []
                    for tc in tool_calls:
                        name = tc["function"]["name"]
                        args = _safe_args(tc["function"]["arguments"])
                        if name == "write_file":
                            proposals.append({
                                "kind": "write",
                                "toolCallId": tc["id"],
                                "path": args.get("path", ""),
                                "content": args.get("content", ""),
                                **existing_file(args.get("path", "")),
                            })
                        elif name == "run_command":
                            proposals.append({
                                "kind": "command",
                                "toolCallId": tc["id"],
                                "command": args.get("command", ""),
                            })
                        else:
                            result = execute_read_only_tool(name, args) if name in READ_ONLY_TOOLS else {"error": f"Unknown tool: {name}"}
                            auto_results.append({"role": "tool", "tool_call_id": tc["id"], "content": json.dumps(result)})
                    yield _sse({
                        "type": "awaiting_approval",
                        "assistantMessage": message,
                        "proposals": proposals,
                        "autoResults": auto_results,
                    })
                    yield _sse({"type": "done"})
                    return

                # All tool calls this round are read-only: run them and keep looping.
                working.append(message)
                for tc in tool_calls:
                    name = tc["function"]["name"]
                    args = _safe_args(tc["function"]["arguments"])
                    if name not in READ_ONLY_TOOLS:
                        result = {"error": f"Unknown tool: {name}"}
                    else:
                        yield _sse({"type": "tool_call", "name": name, "args": args})
                        result = execute_read_only_tool(name, args)
                    working.append({"role": "tool", "tool_call_id": tc["id"], "content": json.dumps(result)})

            yield _sse({"type": "error", "message": t("lm.tooManyTools")})
    except httpx.HTTPError as err:
        yield _sse({"type": "error", "message": t("lm.unreachableAt", url=base_url, error=err)})


@router.post("")
async def chat(body: ChatBody):
    cfg = settings.load()
    base_url = cfg["lmStudioUrl"].rstrip("/")
    model = body.model or cfg.get("model") or ""

    stream = _tool_loop_stream(base_url, model, body) if body.useTools else _plain_stream(base_url, model, body)
    return StreamingResponse(stream, media_type="text/event-stream")
