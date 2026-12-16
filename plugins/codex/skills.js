// A .skill — the zip Claude makes: a folder with its SKILL.md — into Codex's skills: the user's
// (every project: ~/.codex/skills where Codex runs; a WSL folder's: the distro's) or this
// project's (.agents/skills, it goes with the repository). A file picked on the computer.
// The services: choose, confirm, toast, t.

const API = "/api/plugins/codex";

export async function installSkill({ file }, { choose, confirm, toast, t }) {
  const call = async (url, params = {}) => {
    const res = await fetch(`${url}?${new URLSearchParams(params)}`, { method: "POST", body: file });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail ?? t("codex.skillFailed"));
    return data;
  };
  try {
    const skill = await call(`${API}/skills/inspect`);
    const scope = await choose(
      t("codex.skillQuestion", { name: skill.name, description: skill.description }),
      [{ value: "workspace", label: t("codex.skillForProject") }, { value: "user", label: t("codex.skillForMe") }],
      t("codex.skillTitle"));
    if (!scope) return;
    if (skill.installed[scope] && !(await confirm(t("codex.skillReplace", { name: skill.name })))) return;
    await call(`${API}/skills/install`, { scope, replace: "true" });
    window.dispatchEvent(new CustomEvent("ce:codex-prompts-changed")); // the / list
    toast.success(t("codex.skillInstalled", { name: skill.name }));
  } catch (err) {
    toast.error(err.message);
  }
}
