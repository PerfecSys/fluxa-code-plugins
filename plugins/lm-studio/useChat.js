import { useState, useCallback, useRef } from "/dist/fluxaway.js";
import { t } from "/i18n.js";

const SYSTEM_PROMPT =
  "You are a coding assistant embedded in a local code editor, with a workspace folder open. " +
  "Be concise. When you propose code in your reply text, use fenced code blocks with a language tag. " +
  "Tools:\n" +
  "- list_dir and read_file run instantly — use them to look around before making changes.\n" +
  "- write_file proposes creating/overwriting a file. It does NOT write to disk; the user sees a " +
  "diff and approves or rejects.\n" +
  "- run_command proposes a shell command (e.g. 'npm install', 'git init'), run in the project " +
  "root after the user approves. Read the returned exit code and output before continuing.\n" +
  "IMPORTANT: propose only ONE write_file (or one run_command) per turn, then STOP and wait for " +
  "its tool result before the next step. Do not emit several large files in a single response — " +
  "local models truncate when they try to, which corrupts the output. Build a project one file at " +
  "a time. If something is rejected, adapt instead of repeating the same proposal.";

function buildOutgoing(history, extra) {
  return [
    { role: "system", content: SYSTEM_PROMPT },
    ...(extra ? [{ role: "system", content: extra }] : []),
    ...history,
  ];
}

export function useChat({ model, workspaceOpen, onFilesChanged }) {
  const [messages, setMessages] = useState([]);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState(null);
  const [proposal, setProposal] = useState(null); // { assistantMessage, baseHistory, items: [{toolCallId, path, content, oldContent, encoding, mtime, unreadable, decision}] }
  const historyRef = useRef([]); // protocol history sent to the backend, without the system prompt

  // Append a streaming delta to the last message if it's the same streaming role,
  // otherwise start a fresh streaming bubble. Keeps reasoning and answer text in
  // separate blocks even when they arrive back to back.
  const appendDelta = useCallback((role, delta) => {
    setMessages((m) => {
      const last = m[m.length - 1];
      if (last && last.role === role && last.streaming) {
        const copy = [...m];
        copy[copy.length - 1] = { ...last, content: last.content + delta };
        return copy;
      }
      return [...m, { role, content: delta, streaming: true }];
    });
  }, []);

  const finalizeStreaming = useCallback(() => {
    setMessages((m) => m.map((x) => (x.streaming ? { ...x, streaming: false } : x)));
  }, []);

  const runTurn = useCallback(async (history, extra) => {
    setPending(true);
    setError(null);
    let turnContent = "";   // answer text accumulated this turn (for history)
    let paused = false;     // set when we stop for approval (history handled elsewhere)

    try {
      const res = await fetch("/api/plugins/lm-studio/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          messages: buildOutgoing(history, extra),
          model,
          useTools: !!workspaceOpen,
        }),
      });
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const chunks = buffer.split("\n\n");
        buffer = chunks.pop() ?? "";

        for (const chunk of chunks) {
          const line = chunk.trim();
          if (!line.startsWith("data:")) continue;
          const dataStr = line.slice(5).trim();
          if (!dataStr || dataStr === "[DONE]") continue;

          let payload;
          try { payload = JSON.parse(dataStr); } catch { continue; }

          // Plain streaming path (useTools=false): raw OpenAI delta shape.
          const rawDelta = payload.choices?.[0]?.delta?.content;
          if (rawDelta) {
            turnContent += rawDelta;
            appendDelta("assistant", rawDelta);
            continue;
          }

          switch (payload.type) {
            case "reasoning":
              appendDelta("reasoning", payload.delta);
              break;
            case "content":
              turnContent += payload.delta;
              appendDelta("assistant", payload.delta);
              break;
            case "tool_call":
              finalizeStreaming();
              setMessages((m) => [...m, { role: "tool-status", content: t("lm.reading", { path: payload.args?.path || "", tool: payload.name }) }]);
              break;
            case "awaiting_approval":
              paused = true;
              finalizeStreaming();
              setProposal({
                assistantMessage: payload.assistantMessage,
                baseHistory: history,
                autoResults: payload.autoResults ?? [],
                items: payload.proposals.map((p) => ({ ...p, decision: null })),
              });
              break;
            case "error":
              finalizeStreaming();
              setError(payload.message);
              break;
            case "done":
              finalizeStreaming();
              break;
          }
        }
      }
      if (!paused && turnContent) {
        historyRef.current = [...history, { role: "assistant", content: turnContent }];
      }
    } catch (err) {
      setError(err.message);
    } finally {
      finalizeStreaming();
      setPending(false);
    }
  }, [model, workspaceOpen, appendDelta, finalizeStreaming]);

  const sendMessage = useCallback((userText, extraContext) => {
    if (!userText.trim() || pending) return;
    const nextHistory = [...historyRef.current, { role: "user", content: userText }];
    historyRef.current = nextHistory;
    setMessages((m) => [...m, { role: "user", content: userText }]);
    runTurn(nextHistory, extraContext);
  }, [runTurn, pending]);

  const resolveWrite = useCallback(async (item) => {
    if (item.decision !== "approved") {
      setMessages((m) => [...m, { role: "tool-status", content: t("lm.writeRejected", { path: item.path }) }]);
      return { ok: false, error: "User rejected this change." };
    }
    // In the file's own encoding, and only over the version the diff showed: a file that changed
    // on disk since the proposal (or appeared, for a new one) answers 409 and stays as it is.
    let res = null, detail = "";
    try {
      res = await fetch(`/api/fs/file?path=${encodeURIComponent(item.path)}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ content: item.content, encoding: item.encoding || "utf-8", mtime: item.mtime ?? null }),
      });
      if (!res.ok) detail = (await res.json().catch(() => ({}))).detail || "";
    } catch (err) { detail = err.message; }
    if (res?.ok) {
      setMessages((m) => [...m, { role: "tool-status", content: t("lm.written", { path: item.path }) }]);
      return { ok: true, path: item.path };
    }
    if (res?.status === 409) {
      setMessages((m) => [...m, { role: "tool-status", content: t("lm.writeChanged", { path: item.path }) }]);
      return { ok: false, error: "The file changed on disk after this proposal; nothing was written. Read it again before proposing a change." };
    }
    setMessages((m) => [...m, { role: "tool-status", content: detail ? t("lm.writeFailedWhy", { path: item.path, detail }) : t("lm.writeFailed", { path: item.path }) }]);
    return { ok: false, error: detail ? `Write failed: ${detail}` : "Write failed." };
  }, []);

  const resolveCommand = useCallback(async (item) => {
    if (item.decision !== "approved") {
      setMessages((m) => [...m, { role: "tool-status", content: t("lm.commandRejected", { command: item.command }) }]);
      return { ok: false, error: "User rejected this command." };
    }
    setMessages((m) => [...m, { role: "tool-status", content: t("lm.running", { command: item.command }) }]);
    try {
      const res = await fetch("/api/exec", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ command: item.command }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail ?? "Falha ao executar.");
      setMessages((m) => [...m, { role: "tool-output", content: `$ ${item.command}\n${data.output || t("lm.noOutput")}`, exitCode: data.exitCode }]);
      return { exitCode: data.exitCode, output: data.output, timedOut: data.timedOut };
    } catch (err) {
      setMessages((m) => [...m, { role: "tool-status", content: t("lm.runError", { command: item.command }) }]);
      return { ok: false, error: err.message };
    }
  }, []);

  const resolveAll = useCallback(async (p) => {
    // tool_call_id → result content; the assistant message may also contain
    // read-only calls the backend already ran (autoResults), so seed with those.
    const resultById = {};
    for (const r of p.autoResults) resultById[r.tool_call_id] = r.content;

    for (const item of p.items) {
      const result = item.kind === "command" ? await resolveCommand(item) : await resolveWrite(item);
      resultById[item.toolCallId] = JSON.stringify(result);
    }

    // Replay results in the same order as the assistant's tool_calls, so every
    // call is answered (the OpenAI protocol requires one result per tool_call).
    const orderedResults = (p.assistantMessage.tool_calls ?? []).map((tc) => ({
      role: "tool", tool_call_id: tc.id,
      content: resultById[tc.id] ?? JSON.stringify({ ok: false, error: "No result." }),
    }));

    onFilesChanged?.();
    const nextHistory = [...p.baseHistory, p.assistantMessage, ...orderedResults];
    historyRef.current = nextHistory;
    runTurn(nextHistory);
  }, [runTurn, resolveWrite, resolveCommand, onFilesChanged]);

  const decide = useCallback((toolCallId, decision) => {
    setProposal((p) => {
      if (!p) return p;
      const items = p.items.map((it) => (it.toolCallId === toolCallId ? { ...it, decision } : it));
      const updated = { ...p, items };
      if (items.every((it) => it.decision)) {
        queueMicrotask(() => resolveAll(updated));
        return null;
      }
      return updated;
    });
  }, [resolveAll]);

  const decideAll = useCallback((decision) => {
    setProposal((p) => {
      if (!p) return p;
      const updated = { ...p, items: p.items.map((it) => ({ ...it, decision })) };
      queueMicrotask(() => resolveAll(updated));
      return null;
    });
  }, [resolveAll]);

  return {
    messages, pending, error, proposal,
    sendMessage, decide, decideAll,
    clearError: () => setError(null),
  };
}
