// Settings → LM Studio: where LM Studio answers, the model — typed, or picked from the ones it
// has — and the context window to load it with (through LM Studio's lms). Every change is saved
// at once (save → PUT /settings); a text field saves when it's left, not on every key.

import { h, useState, useEffect, useI18n } from "/dist/fluxaway.js";
import { TextField, Select, Button, Alert, Spinner } from "/dist/fluxaway-components.js";

const API = "/api/plugins/lm-studio";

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
  const { t, formatNumber } = useI18n();
  const [models, setModels] = useState([]);
  const [detecting, setDetecting] = useState(false);
  const [loadingModel, setLoadingModel] = useState(false);
  const [loadStatus, setLoadStatus] = useState(null);
  const [error, setError] = useState(null);

  if (!settings) return h(Spinner, { size: "sm" });

  const update = (changes) => {
    setError(null);
    return save(changes).catch((err) => setError(err.message));
  };

  const detectModels = async () => {
    setDetecting(true);
    setError(null);
    try {
      const res = await fetch(`${API}/models`);
      if (!res.ok) throw new Error((await res.json()).detail ?? t("lm.detectFailed"));
      const list = await res.json();
      setModels(list);
      if (!settings.model && list.length > 0) await update({ model: list[0] });
      if (list.length === 0) setError(t("lm.noModels"));
    } catch (err) {
      setError(err.message);
    } finally {
      setDetecting(false);
    }
  };

  const loadModel = async () => {
    setLoadingModel(true);
    setLoadStatus(null);
    setError(null);
    try {
      const res = await fetch(`${API}/load-model`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ contextLength: Number(settings.contextLength ?? 8192) }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail ?? t("lm.loadModelFailed"));
      setLoadStatus(t("lm.modelLoaded", { tokens: formatNumber(Number(settings.contextLength ?? 8192)) }));
    } catch (err) {
      setError(err.message);
    } finally {
      setLoadingModel(false);
    }
  };

  return h("div", { className: "ce-settings-groups" },
    error && h(Alert, { variant: "danger" }, error),
    h("section", { className: "ce-settings-group" },
      h(CommitField, {
        label: t("lm.url"),
        value: settings.lmStudioUrl ?? "",
        placeholder: "http://localhost:1234/v1",
        onCommit: (v) => update({ lmStudioUrl: v }),
      }),
      h("div", { className: "ce-settings-row ce-settings-row-action" },
        models.length > 0
          ? h(Select, {
              label: t("lm.model"),
              value: settings.model ?? "",
              options: models.map((id) => ({ value: id, label: id })),
              onChange: (e) => update({ model: e.target.value }),
            })
          : h(CommitField, {
              label: t("lm.model"),
              value: settings.model ?? "",
              placeholder: t("lm.modelPlaceholder"),
              help: t("lm.modelHelp"),
              onCommit: (v) => update({ model: v }),
            }),
        h(Button, { variant: "tonal", onClick: detectModels, disabled: detecting },
          detecting ? h(Spinner, { size: "sm" }) : t("lm.detectModels")),
      ),
      h("div", { className: "ce-settings-row ce-settings-row-action" },
        h(CommitField, {
          label: t("lm.contextLength"),
          type: "number",
          value: settings.contextLength ?? 8192,
          placeholder: "8192",
          help: t("lm.contextHelp"),
          onCommit: (v) => update({ contextLength: Number(v) || 8192 }),
        }),
        h(Button, { variant: "tonal", onClick: loadModel, disabled: loadingModel || !settings.model },
          loadingModel ? h(Spinner, { size: "sm" }) : t("lm.loadModel")),
      ),
      loadingModel && h("p", { className: "ce-settings-hint" }, t("lm.loadingModel")),
      loadStatus && h(Alert, { variant: "success" }, loadStatus),
    ),
  );
}
