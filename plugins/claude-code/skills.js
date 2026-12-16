// A .skill — the zip Claude makes: a folder with its SKILL.md — into Claude Code's skills:
// the user's (every project; a WSL folder's Claude Code: the distro's) or this project's
// (.claude/skills, it goes with the repository). From a file in the tree (path) or one
// picked on the computer (file). The services: choose, confirm, toast, t.

export async function installSkill({ path = null, file = null }, { choose, confirm, toast, t }) {
  const call = async (url, params = {}) => {
    const query = new URLSearchParams({ ...(path ? { path } : {}), ...params });
    const res = await fetch(`${url}?${query}`, { method: "POST", body: file ?? undefined });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail ?? t("agent.skillFailed"));
    return data;
  };
  try {
    const skill = await call("/api/plugins/claude-code/skills/inspect");
    const scope = await choose(
      t("agent.skillQuestion", { name: skill.name, description: skill.description }),
      [{ value: "workspace", label: t("agent.skillForProject") }, { value: "user", label: t("agent.skillForMe") }],
      t("agent.skillTitle"));
    if (!scope) return;
    if (skill.installed[scope] && !(await confirm(t("agent.skillReplace", { name: skill.name })))) return;
    await call("/api/plugins/claude-code/skills/install", { scope, replace: "true" });
    window.dispatchEvent(new CustomEvent("ce:prompts-changed")); // the / list
    toast.success(t("agent.skillInstalled", { name: skill.name }));
  } catch (err) {
    toast.error(err.message);
  }
}
