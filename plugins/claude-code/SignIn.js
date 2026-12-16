// Signing in to Claude Code from the panel (agent.py runs `claude auth login`):
// the sign-in page opens in a new tab, the user signs in with their Claude account, and
// the code that page shows comes back here. Once — the terminal and VS Code share it, unless
// Claude Code runs on the company's server (`hosted`, useAgent.js): there the sign-in is only its own.

import { h, useState, useEffect, useRef, useI18n } from "/dist/fluxaway.js";
import { Button, TextField, Alert, Spinner } from "/dist/fluxaway-components.js";
import { post } from "./useAgent.js";

export function SignIn({ hosted, onDone, settingsButton }) {
  const { t } = useI18n();
  const [login, setLogin] = useState(null); // {running, url, output, ok?}
  const [code, setCode] = useState("");
  const [working, setWorking] = useState(false);
  const [error, setError] = useState(null);
  const onDoneRef = useRef(onDone);
  onDoneRef.current = onDone;

  // How the sign-in ended: in, or why not.
  const ended = (state) => {
    if (state?.ok && state.auth?.loggedIn) { onDoneRef.current(); return; }
    setLogin(null);
    setCode("");
    const reason = (state?.output || "").split("\n").pop();
    setError(reason ? t("agent.signInFailed", { reason }) : t("agent.signInRetry"));
  };

  const loginState = async () => {
    const res = await fetch("/api/plugins/claude-code/login").catch(() => null);
    return res?.ok ? res.json() : null;
  };

  // On Windows Claude Code also opens the page itself and takes the answer straight from
  // the browser: authorized there, the sign-in ends with no code to paste. Watch for it.
  useEffect(() => {
    if (!login) return undefined;
    const id = setInterval(async () => {
      const state = await loginState();
      if (state && !state.running) { clearInterval(id); ended(state); }
    }, 1500);
    return () => clearInterval(id);
  }, [!!login]);

  const start = async () => {
    // opened now, while this is still the user's click (a tab opened later is blocked) — except on
    // the person's machine with Claude Code on the server: the desktop window gives no tab to send
    // to the page, and no Claude Code here opens it. There this editor opens the system's browser.
    const tab = hosted === "remote" ? null : window.open("", "_blank");
    setWorking(true);
    setError(null);
    try {
      const started = await post("/api/plugins/claude-code/login");
      setLogin(started);
      if (tab && started.url) { tab.opener = null; tab.location.href = started.url; } else tab?.close();
      if (hosted === "remote" && started.url) {
        await post("/api/config/open-url", { url: started.url }).catch(() => {}); // the link is there too
      }
      if (!started.url) setError(started.output || t("agent.noLoginPage"));
    } catch (e) {
      tab?.close();
      setError(e.message);
    } finally {
      setWorking(false);
    }
  };

  const finish = async () => {
    if (!code.trim()) return;
    setWorking(true);
    setError(null);
    try {
      ended(await post("/api/plugins/claude-code/login/code", { code }));
    } catch (e) {
      // it had already ended (signed in through the other tab, maybe): say how
      const state = await loginState();
      if (state && !state.running) ended(state);
      else setError(e.message);
    } finally {
      setWorking(false);
    }
  };

  const cancel = async () => {
    await post("/api/plugins/claude-code/login/cancel").catch(() => {});
    setLogin(null);
    setCode("");
    onDoneRef.current(); // checks again: the sign-in may have gone through anyway
  };

  const [beforeLink, afterLink] = t("agent.signInOpenedLink").split("{link}"); // the link goes in the sentence
  return h("div", { className: "ce-signin" },
    h("div", { className: "ce-signin-head" }, h("i", { className: "bi bi-stars" }), h("strong", null, t("agent.signInTitle")),
      h("span", { style: { flex: 1 } }), settingsButton),
    h("p", null, t("agent.signInIntro")),
    !login && h(Button, { variant: "contained", onClick: start, disabled: working },
      working ? h(Spinner, { size: "sm" }) : t("agent.signInWithClaude")),
    login && h("ol", { className: "ce-signin-steps" },
      login.url
        ? h("li", null, beforeLink,
          h("a", { href: login.url, target: "_blank", rel: "noopener noreferrer" }, t("agent.openAgain")), afterLink)
        : h("li", null, t("agent.signInOpened")),
      h("li", null, t("agent.signInAuthorize")),
      h("li", null, t("agent.signInPasteCode"),
        h("div", { className: "ce-signin-code" },
          h(TextField, {
            label: t("agent.code"), value: code, autocomplete: "off", spellcheck: "false",
            onInput: (e) => setCode(e.target.value),
            onKeyDown: (e) => { if (e.key === "Enter") finish(); },
          }),
          h(Button, { variant: "contained", onClick: finish, disabled: working || !code.trim() },
            working ? h(Spinner, { size: "sm" }) : t("agent.finish"))),
        h(Button, { variant: "text", onClick: cancel }, t("agent.cancel")))),
    error && h(Alert, { variant: "danger" }, error),
    h("p", { className: "ce-signin-note" }, t(hosted ? "agent.signInNoteHosted" : "agent.signInNote")));
}
