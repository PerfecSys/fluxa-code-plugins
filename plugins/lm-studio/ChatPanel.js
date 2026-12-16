import { h, useState, useRef, useEffect, useMemo, useI18n } from "/dist/fluxaway.js";
import { Button, Textarea, Switch, Alert, IconButton, Badge } from "/dist/fluxaway-components.js";
import { useChat } from "./useChat.js";
import { renderMarkdown } from "/components/assistant/markdown.js";
import { DiffView } from "/components/assistant/DiffView.js";
import { diffLines, diffStats } from "/components/assistant/diff.js";

// the names the editor gives the encodings it reads (backend/text_files.py)
const ENCODING_NAMES = { cp1252: "Windows-1252", "latin-1": "ISO-8859-1" };

function ProposalCard({ item, onDecide }) {
  const { t } = useI18n();
  const isCommand = item.kind === "command";
  const isNew = (item.oldContent === null || item.oldContent === undefined) && !item.unreadable;
  const decided = !!item.decision;

  const stats = useMemo(() => {
    if (isCommand) return null;
    const full = isNew
      ? { added: (item.content ?? "").split("\n").length, removed: 0 }
      : (() => { const d = diffLines(item.oldContent, item.content ?? ""); return d && diffStats(d); })();
    return full;
  }, [isCommand, isNew, item.oldContent, item.content]);

  const header = isCommand
    ? h("div", { className: "ce-proposal-header" },
        h("i", { className: "bi bi-terminal" }),
        h("span", { className: "ce-proposal-path" }, t("lm.command")),
        h(Badge, { variant: "info" }, t("lm.run")),
      )
    : h("div", { className: "ce-proposal-header" },
        h("i", { className: "bi bi-file-earmark-diff" }),
        h("span", { className: "ce-proposal-path" }, item.path),
        stats && h("span", { className: "ce-proposal-stats" },
          h("span", { className: "ce-proposal-added" }, `+${stats.added}`),
          " ",
          h("span", { className: "ce-proposal-removed" }, `−${stats.removed}`),
        ),
        item.encoding && item.encoding !== "utf-8" && !isNew &&
          h(Badge, { variant: "secondary", title: t("lm.keepsEncoding") }, ENCODING_NAMES[item.encoding] || item.encoding),
        item.unreadable
          ? h(Badge, { variant: "danger" }, t("lm.overwriteBinary"))
          : h(Badge, { variant: isNew ? "success" : "warning" }, isNew ? t("lm.newFile") : t("lm.overwrite")),
      );

  return h("div", { className: "ce-proposal" },
    header,
    isCommand
      ? h("pre", { className: "ce-proposal-content" }, `$ ${item.command}`)
      : h(DiffView, { oldContent: item.oldContent, newContent: item.content }),
    decided
      ? h("div", { className: "ce-proposal-decision" },
          item.decision === "approved" ? t("lm.approved") : t("lm.rejected"))
      : h("div", { className: "ce-proposal-actions" },
          h(Button, { variant: "text", onClick: () => onDecide(item.toolCallId, "rejected") }, t("lm.reject")),
          h(Button, { variant: "contained", onClick: () => onDecide(item.toolCallId, "approved") },
            isCommand ? t("lm.approveRun") : t("lm.approveWrite")),
        ),
  );
}

export function ChatPanel({ model, activeFile, workspaceOpen, onFilesChanged }) {
  const { t } = useI18n();
  const { messages, pending, error, proposal, sendMessage, decide, decideAll, clearError } = useChat({ model, workspaceOpen, onFilesChanged });
  const [input, setInput] = useState("");
  const [includeFile, setIncludeFile] = useState(false);
  const listRef = useRef(null);

  useEffect(() => {
    const el = listRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [messages, proposal]);

  const handleSend = () => {
    const text = input;
    setInput("");
    const extraContext = includeFile && activeFile
      ? `Arquivo aberto no editor (${activeFile.path}):\n\n\`\`\`\n${activeFile.content}\n\`\`\``
      : null;
    sendMessage(text, extraContext);
  };

  return h("div", { className: "ce-chat" },
    h("div", { className: "ce-chat-header" },
      h("i", { className: "bi bi-chat-dots" }),
      h("span", null, t("lm.assistant")),
      model
        ? h("span", { className: "ce-chat-model", title: model }, model)
        : h("span", { className: "ce-chat-no-model" }, t("lm.noModel")),
    ),

    h("div", { className: "ce-chat-list", ref: listRef },
      messages.length === 0 && h("p", { className: "ce-chat-empty" }, t("lm.empty")),
      messages.map((msg, i) => {
        if (msg.role === "tool-status") return h("div", { key: i, className: "ce-chat-tool-status" }, msg.content);
        if (msg.role === "tool-output") {
          return h("pre", {
            key: i,
            className: `ce-chat-tool-output${msg.exitCode ? " ce-chat-tool-output-error" : ""}`,
          }, msg.content);
        }
        if (msg.role === "reasoning") {
          return h("details", { key: i, className: "ce-chat-reasoning", open: !!msg.streaming },
            h("summary", { className: "ce-chat-reasoning-summary" },
              msg.streaming ? t("lm.thinking") : t("lm.reasoning")),
            h("pre", { className: "ce-chat-reasoning-body" }, msg.content),
          );
        }
        // Assistant replies render as markdown (code blocks highlighted like
        // the editor); user messages stay verbatim.
        return h("div", { key: i, className: `ce-chat-msg ce-chat-msg-${msg.role}` },
          h("div", { className: "ce-chat-msg-role" }, msg.role === "user" ? t("lm.you") : t("lm.assistant")),
          msg.role === "assistant"
            ? h("div", { className: "ce-chat-msg-content ce-chat-md" },
                renderMarkdown(msg.content),
                msg.streaming && h("span", { className: "ce-chat-cursor" }, "▍"),
              )
            : h("pre", { className: "ce-chat-msg-content" },
                msg.content,
                msg.streaming && h("span", { className: "ce-chat-cursor" }, "▍"),
              ),
        );
      }),
      pending && messages[messages.length - 1]?.role === "user"
        && h("div", { className: "ce-chat-tool-status" }, t("lm.generating")),
      proposal && h("div", { className: "ce-proposal-list" },
        proposal.items.length > 1 && h("div", { className: "ce-proposal-batch" },
          h("span", null, t("lm.proposedChanges", { count: proposal.items.length })),
          h("div", { className: "ce-proposal-batch-actions" },
            h(Button, { variant: "text", onClick: () => decideAll("rejected") }, t("lm.rejectAll")),
            h(Button, { variant: "contained", onClick: () => decideAll("approved") }, t("lm.approveAll")),
          ),
        ),
        proposal.items.map((item) => h(ProposalCard, { key: item.toolCallId, item, onDecide: decide })),
      ),
    ),

    error && h(Alert, { variant: "danger", onClose: clearError }, error),

    h("div", { className: "ce-chat-input-row" },
      h(Switch, {
        label: t("lm.includeFile"),
        checked: includeFile,
        onChange: (e) => setIncludeFile(e.target.checked),
      }),
    ),
    h("div", { className: "ce-chat-compose" },
      h(Textarea, {
        placeholder: t("lm.placeholder"),
        rows: 3,
        value: input,
        onInput: (e) => setInput(e.target.value),
        onKeyDown: (e) => {
          if (e.key === "Enter" && !e.shiftKey) {
            e.preventDefault();
            handleSend();
          }
        },
      }),
      h(IconButton, {
        label: t("lm.send"),
        variant: "contained",
        disabled: pending || !!proposal || !input.trim() || !model,
        onClick: handleSend,
      }, h("i", { className: "bi bi-send" })),
    ),
  );
}
