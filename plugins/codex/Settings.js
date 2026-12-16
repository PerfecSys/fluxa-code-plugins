// Settings → Codex: which codex (and where it was found), the account (signing in and out), and
// what a new conversation starts with — the mode, the model, the effort — and the key that sends.
// Every change is saved at once (save → PUT /settings); a text field saves when it's left.

import { h, useState, useEffect, useI18n } from "/dist/fluxaway.js";
import { TextField, Select, Button, Alert, Spinner } from "/dist/fluxaway-components.js";
import { API, MODES, EFFORTS, post, login, lookUp, authChanged } from "./useCodex.js";
import { SignInCode } from "./CodexPanel.js";

function CommitField({ value, onCommit, ...props }) {
  const [draft, setDraft] = useState(String(value ?? ""));
  useEffect(() => setDraft(String(value ?? "")), [value]);
  return h(TextField, {
    ...props,
    value: draft,
    onInput: (e) => setDraft(e.target.value),
    onChange: (e) => { if (e.target.value !== String(value ?? "")) onCommit(e.target.value); },
  });
}

export function Settings({ settings, save }) {
  const { t } = useI18n();
  const [found, setFound] = useState(null); // GET /available
  const [models, setModels] = useState([]);
  const [error, setError] = useState(null);
  const [waiting, setWaiting] = useState(false); // the sign-in, in the browser
  const recheck = () => lookUp().then(setFound);
  useEffect(() => { recheck(); }, [settings?.codexPath]);
  useEffect(() => {
    if (!found?.auth?.loggedIn) return;
    fetch(`${API}/models`).then((r) => (r.ok ? r.json() : { models: [] })).then((d) => setModels(d.models ?? [])).catch(() => {});
  }, [found?.auth?.loggedIn]);

  if (!settings) return h(Spinner, { size: "sm" });
  const update = (changes) => { setError(null); return save(changes).catch((err) => setError(err.message)); };
  const signOut = async () => {
    try { await post(`${API}/logout`); } catch (e) { setError(e.message); }
    authChanged();
    recheck();
  };
  const signIn = async () => {
    setError(null);
    try {
      const state = await login(setWaiting);
      if (state.done && !state.ok) setError(t("codex.signInFailed", { error: state.error ?? "" }));
    } catch (e) { setError(e.message); }
    recheck();
  };
  const auth = found?.auth;
  return h("div", { className: "ce-settings-groups" },
    error && h(Alert, { variant: "danger" }, error),
    h("section", { className: "ce-settings-group" },
      h("p", { className: "ce-settings-hint" }, t(found?.hosted ? "codex.settingsHintHosted" : "codex.settingsHint")),
      found === null ? h(Spinner, { size: "sm" })
        : found.codex
          ? h("p", { className: "ce-settings-hint" },
            found.wsl ? t("codex.foundWsl", { distro: found.wsl, path: found.path }) : t("codex.found", { path: found.path }),
            found.version ? ` (${found.version})` : "")
          : h(Alert, { variant: "warning" }, t(found.notOffered ? "codex.notOfferedHelp" : "codex.notFoundHelp")),
      auth?.loggedIn && auth.email && h("div", { className: "ce-settings-row ce-settings-row-action" },
        h("span", null, auth.plan ? t("codex.signedInPlan", { email: auth.email, plan: auth.plan }) : t("codex.signedInAs", { email: auth.email })),
        h(Button, { variant: "text", onClick: signOut }, t("codex.signOut"))),
      found?.codex && auth && !auth.loggedIn && h("div", { className: "ce-settings-row ce-settings-row-action" },
        h("span", null, t(waiting ? "codex.signingIn" : "codex.signedOut")),
        waiting ? h(Spinner, { size: "sm" }) : h(Button, { variant: "text", onClick: signIn }, t("codex.signIn"))),
      waiting?.code && h(SignInCode, { waiting }),
      !found?.hosted && h(CommitField, { // on the company's server, where it is isn't the person's to say
        label: t("codex.path"), value: settings.codexPath ?? "", placeholder: "codex", help: t("codex.pathHelp"),
        onCommit: (v) => update({ codexPath: v.trim() }),
      })),
    h("section", { className: "ce-settings-group" },
      h(Select, {
        label: t("codex.defaultMode"), value: settings.codexMode ?? "ask",
        options: MODES.map((m) => ({ value: m.key, label: t(m.label) })),
        onChange: (e) => update({ codexMode: e.target.value }),
      }),
      h(Select, {
        label: t("codex.defaultModel"), value: settings.codexModel ?? "",
        options: [{ value: "", label: t("codex.modelDefault") }, ...models.map((m) => ({ value: m.id, label: m.name })),
          ...(settings.codexModel && !models.some((m) => m.id === settings.codexModel) ? [{ value: settings.codexModel, label: settings.codexModel }] : [])],
        onChange: (e) => update({ codexModel: e.target.value }),
      }),
      h(Select, {
        label: t("codex.defaultEffort"), value: settings.codexEffort ?? "",
        options: EFFORTS.map(([value, label]) => ({ value, label: t(label) })),
        onChange: (e) => update({ codexEffort: e.target.value }),
      }),
      h(Select, {
        label: t("codex.sendKey"), value: settings.codexSendKey ?? "enter",
        options: [{ value: "enter", label: t("codex.sendEnter") }, { value: "ctrl-enter", label: t("codex.sendCtrlEnter") }],
        onChange: (e) => update({ codexSendKey: e.target.value }),
      })));
}
