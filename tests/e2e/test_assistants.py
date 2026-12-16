"""The assistants' column: its switch lists the plugins' assistants (registerAssistant) — Claude
Code, Codex and LM Studio — each with its own section of Settings (the first two's settings
taken from the config of before they were plugins). A plugin switched off, its assistant goes;
with none on, the column says so and points at Extensions. Codex's panel: an edit asked first
with its diff, and the plan mode's questions and plan."""

import json
import sys
import tempfile
from pathlib import Path

from conftest import api, reload, wait_for

# the keys the editor kept before the assistants were plugins (their settings.py)
SERVER_CONFIG = {"lmStudioUrl": "http://127.0.0.1:9/v1", "model": "qwen-teste", "claudeMode": "plan"}
# Claude Code: the plugin's stand-in, signed in — never the machine's own
FAKE = Path(__file__).resolve().parents[2] / "plugins" / "claude-code" / "test_fake_claude.py"
CLAUDE = Path(tempfile.mkdtemp(prefix="ce-e2e-claude-")) / "claude"
CLAUDE.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE}" "$@"\n')
CLAUDE.chmod(0o755)
# Codex: the plugin's stand-in for its app-server, signed in — never the machine's own
FAKE_CODEX = Path(__file__).resolve().parents[2] / "plugins" / "codex" / "test_fake_codex.py"
CODEX = CLAUDE.with_name("codex")
CODEX.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE_CODEX}" "$@"\n')
CODEX.chmod(0o755)
SERVER_ENV = {"CE_CLAUDE": str(CLAUDE), "CE_CODEX": str(CODEX)}


def switch(page):
    return page.locator(".ce-assistant-switch button").all_inner_texts()


def plugins_loaded(page):
    """The plugins load after the page opens: their assistants join the switch then."""
    page.wait_for_selector('.ce-sidebar-tab:has-text("Bancos")')
    page.wait_for_load_state("networkidle")  # every plugin's module in (lm-studio is the last)


def test_both_are_plugins_assistants_lm_studio_with_its_model_from_before(page, server):
    plugins_loaded(page)
    assert switch(page) == ["Claude Code", "Codex", "LM Studio"]
    page.click('.ce-assistant-switch button:has-text("LM Studio")')
    page.wait_for_selector(".ce-chat")
    assert page.inner_text(".ce-chat-model") == "qwen-teste"
    assert page.locator(".ce-assistant-switch button.is-active").inner_text() == "LM Studio"
    reload(page)  # the one picked stays picked
    page.wait_for_selector(".ce-chat")
    page.click('.ce-assistant-switch button:has-text("Claude Code")')
    page.wait_for_selector(".ce-composer-mode.is-plan")  # how a conversation starts, from before
    assert page.locator(".ce-chat").count() == 0


def test_each_has_its_section_of_settings(page, server):
    page.keyboard.press("Control+,")
    page.wait_for_selector(".ce-settings")
    page.click('.ce-settings-nav button:has-text("LM Studio")')
    assert page.get_by_label("URL do LM Studio").input_value() == "http://127.0.0.1:9/v1"
    model = page.get_by_label("Modelo")
    model.fill("llama-teste")
    model.press("Enter")
    mine = server.tmp / "lm-studio.json"
    wait_for(lambda: mine.exists() and json.loads(mine.read_text())["model"] == "llama-teste")
    assert page.locator('.ce-settings-nav button:has-text("Assistentes")').count() == 0  # the core's is gone
    # Claude Code's sends to its panel, where its settings are — as they were before the plugin
    page.click('.ce-settings-nav button:has-text("Claude Code")')
    page.click('button:has-text("Abrir as configurações do Claude Code")')
    page.wait_for_selector(".ce-settings-nav", state="detached")  # Claude's own dialog is a .ce-settings too
    page.wait_for_selector('.m-dialog:has-text("Configurações do Claude Code")')
    assert page.locator(".ce-assistant-switch button.is-active").inner_text() == "Claude Code"
    assert page.locator('.m-dialog select, .m-dialog [role="combobox"]').count() > 0
    page.keyboard.press("Escape")
    page.click('.ce-assistant-switch button:has-text("LM Studio")')
    page.wait_for_selector('.ce-chat-model:has-text("llama-teste")')


def test_a_plugin_off_takes_its_assistant_and_with_none_the_column_points_at_extensions(page, server):
    page.click('.ce-assistant-switch button:has-text("LM Studio")')
    page.wait_for_selector(".ce-chat")
    api(page, "put", "/api/plugins/lm-studio", data={"enabled": False})
    try:
        reload(page)
        plugins_loaded(page)
        page.wait_for_selector(".ce-agent")  # the one picked is gone: the first shows
        assert switch(page) == ["Claude Code", "Codex"]
        api(page, "put", "/api/plugins/claude-code", data={"enabled": False})
        api(page, "put", "/api/plugins/codex", data={"enabled": False})
        reload(page)
        plugins_loaded(page)
        page.wait_for_selector(".ce-assistant-none", state="attached")
        closed = page.get_by_role("button", name="Abrir painel do assistente")
        if closed.count():  # with no assistant the column may be closed: its button opens it
            closed.click()
        page.wait_for_selector(".ce-assistant-none")
        assert switch(page) == [] and "Nenhum assistente ligado" in page.inner_text(".ce-assistant-none")
        page.click('.ce-assistant-none button:has-text("Extensões")')
        page.wait_for_selector(".ce-settings")
        assert page.locator(".ce-settings-nav button.is-active").inner_text() == "Extensões"
    finally:
        api(page, "put", "/api/plugins/lm-studio", data={"enabled": True})
        api(page, "put", "/api/plugins/claude-code", data={"enabled": True})
        api(page, "put", "/api/plugins/codex", data={"enabled": True})


def codex_panel(page):
    plugins_loaded(page)
    page.click('.ce-assistant-switch button:has-text("Codex")')
    page.wait_for_selector('.ce-agent-head:has-text("Codex") >> .. >> .ce-composer')


def say(page, text):
    box = page.locator(".ce-composer-text")
    box.fill(text)
    box.press("Enter")


def test_codex_asks_before_an_edit_with_the_diff(page, server):
    note = server.root / "nota.txt"
    note.write_text("linha um\nlinha dois\n", encoding="utf-8")
    codex_panel(page)
    say(page, "edite")
    page.wait_for_selector(".ce-agent-tool.is-waiting .ce-diff")
    assert "linha 2" in page.inner_text(".ce-agent-tool.is-waiting .ce-diff-add")
    assert note.read_text(encoding="utf-8") == "linha um\nlinha dois\n"  # nothing yet
    page.locator(".ce-agent-tool.is-waiting").get_by_role("button", name="Editar", exact=True).click()
    wait_for(lambda: note.read_text(encoding="utf-8") == "linha um\nlinha 2\n")
    page.wait_for_selector('.ce-proposal-decision:has-text("Permitido")')


def test_codex_plan_mode_asks_and_its_plan_is_approved(page, server):
    codex_panel(page)
    mode = page.locator(".ce-composer-mode")
    while "is-plan" not in (mode.get_attribute("class") or ""):
        mode.click()
    say(page, "pergunte")
    page.click('.ce-codex-option:has-text("Direita")')
    page.locator(".ce-agent-tool.is-waiting").get_by_role("button", name="Responder").click()
    page.wait_for_selector('.ce-agent-text:has-text("Escolheu Direita")')
    say(page, "plano")
    page.wait_for_selector(".ce-agent-planbar")
    page.locator(".ce-agent-planbar").get_by_role("button", name="Aprovar", exact=True).click()
    page.wait_for_selector(".ce-composer-mode.is-ask")
    page.wait_for_selector('.ce-agent-user-text:has-text("Plano aprovado")')


def test_codex_lists_the_prompts_and_the_extensions_skills(page, server):
    prompt = server.root / ".codex" / "prompts" / "revisar.md"
    prompt.parent.mkdir(parents=True, exist_ok=True)
    prompt.write_text("---\ndescription: Revisar o código\n---\nRevise.\n", encoding="utf-8")
    codex_panel(page)
    # out of the way: an empty conversation has one line that opens them, in a window
    page.wait_for_selector(".ce-prompts-open")
    assert page.locator(".ce-prompt-use").count() == 0
    page.click(".ce-prompts-open")
    picker = page.locator(".ce-prompt-picker")
    picker.locator('.ce-prompt-use:has-text("/revisar")').wait_for()
    tabs = picker.locator(".ce-prompts-tab").all_inner_texts()
    assert tabs[0] == "Projeto" and any("Bíblia" in tab for tab in tabs) and len(tabs) >= 3
    for action in ("Instalar skill", "Novo prompt"):
        picker.get_by_role("button", name=action).wait_for()
    picker.locator('.ce-prompts-tab:has-text("Bíblia")').click()
    picker.locator('.ce-prompt-use:has-text("/biblia:estudo-biblico")').click()
    page.wait_for_selector(".ce-prompt-picker", state="detached")  # chosen: it goes
    box = page.locator(".ce-composer-text")
    wait_for(lambda: box.input_value() == "/biblia:estudo-biblico ")
    # a search goes through every source; Enter takes the first found
    box.fill("")
    page.click(".ce-prompts-open")
    page.fill(".ce-prompt-search", "revis")
    page.keyboard.press("Enter")
    wait_for(lambda: box.input_value() == "/revisar ")


def test_codex_signs_out_and_in_from_its_settings_and_the_panel_follows(page, server):
    page.route("**/api/config/open-url", lambda route: route.fulfill(json={"ok": True}))  # no real browser
    codex_panel(page)
    page.keyboard.press("Control+,")
    page.click('.ce-settings-nav button:has-text("Codex")')
    page.click('.ce-settings-row-action button:has-text("Sair")')
    page.wait_for_selector('.ce-settings-row-action:has-text("Sem login no Codex.")')
    page.wait_for_selector('.ce-agent:has-text("Entre no Codex")')  # the panel, at once
    page.click('.ce-settings-row-action button:has-text("Entrar com o ChatGPT")')
    page.wait_for_selector('.ce-settings-row-action:has-text("Conectado como eu@x.com")')
    page.keyboard.press("Escape")
    page.wait_for_selector('.ce-agent-head:has-text("Codex") >> .. >> .ce-composer')


def test_codex_on_the_companys_server_signs_in_with_a_code_and_asks_in_its_own_terms(page, server):
    """Codex on a company's server, the project on the person's machine: the sign-in is a code to
    type on OpenAI's page, a command there has "always allow" (kept by this machine) and not "in
    this conversation", and a server without Codex says so. What the server answers is played here."""
    answers = {"available": {"codex": True, "hosted": True, "version": "codex-cli 9.9.9", "auth": {"loggedIn": False}},
               "login": {"done": False, "ok": False, "error": None}}
    asked = []

    def play(route):
        request, path = route.request, route.request.url.split("/api/plugins/codex/")[1].split("?")[0]
        if request.method == "POST":
            asked.append((path, request.post_data_json))
        if path == "c1/events":
            events = [{"i": 0, "kind": "user", "text": "rode"},
                      {"i": 1, "kind": "approval", "id": "a1", "type": "command", "command": "python3 -m unittest -q",
                       "via": "mcp__editor__maquina_rodar_comando", "name": "Bash", "asked": {}, "prefix": "python3 -m unittest",
                       "outside": []}]
            return route.fulfill(content_type="text/event-stream", body="".join(f"data: {json.dumps(e)}\n\n" for e in events))
        if path == "available" and answers["available"] is None:
            return route.fulfill(status=404, json={"detail": "Not Found"})
        said = {"available": answers["available"], "models": {"models": []}, "prompts": {"prompts": []},
                "sessions": {"sessions": []}, "start": {"id": "c1"},
                "login": {"url": "https://auth.example/codigo", "code": "ABCD-1234"} if request.method == "POST" else answers["login"],
                }.get(path, {"ok": True})
        if path == "login/cancel":
            answers["login"] = {"done": False, "ok": False, "error": None, "given_up": True}
        return route.fulfill(json=said)

    page.route("**/api/plugins/codex/**", play)
    page.route("**/api/config/open-url", lambda route: route.fulfill(json={"ok": True}))
    plugins_loaded(page)
    page.click('.ce-assistant-switch button:has-text("Codex")')
    page.click('button:has-text("Entrar com o ChatGPT")')
    page.wait_for_selector('.ce-codex-code:has-text("ABCD-1234")')
    assert page.locator('.ce-codex-signin a[href="https://auth.example/codigo"]').count() == 1
    assert page.locator('.ce-codex-signin a[href="https://chatgpt.com/settings/security"]').count() == 1
    page.click('button:has-text("Cancelar")')
    page.wait_for_selector(".ce-codex-code", state="detached")
    assert page.locator('button:has-text("Entrar com o ChatGPT")').count() == 1

    page.click('button:has-text("Entrar com o ChatGPT")')  # and now the person types it there
    answers["login"], answers["available"] = {"done": True, "ok": True, "error": None}, {
        **answers["available"], "auth": {"loggedIn": True, "email": "ana@x.com", "plan": "plus"}}
    page.locator(".ce-composer textarea").fill("rode")
    page.keyboard.press("Enter")
    page.wait_for_selector('.ce-agent-tool.is-waiting:has-text("python3 -m unittest -q")')
    assert page.locator('button:has-text("Nesta conversa")').count() == 0
    page.click('button:has-text("Sempre permitir")')
    wait_for(lambda: any(path == "c1/approve" for path, _ in asked))
    assert next(body for path, body in asked if path == "c1/approve") == {
        "id": "a1", "allow": True, "session": False, "all_edits": False, "always": True}

    answers["available"] = None  # a server that doesn't have it
    reload(page)
    page.wait_for_selector('text=O Codex não está disponível aqui')


def until(page, condition, timeout=15):
    """Until `condition()` is true, letting the page work meanwhile — its routes answer only while
    Playwright runs (wait_for sleeps)."""
    for _ in range(int(timeout * 10)):
        if condition():
            return
        page.wait_for_timeout(100)
    raise AssertionError("timed out waiting for the condition")


def lm_studio_proposes(page, path, content, proposal):
    """LM Studio's turn, played by the page: the model proposes writing `content` over `path`,
    with what the backend found there (`proposal`: oldContent, encoding, mtime); the turn after
    the decision just ends."""
    turns = []

    def play(route):
        turns.append(json.loads(route.request.post_data))
        message = {"role": "assistant", "content": "", "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "write_file", "arguments": json.dumps({"path": path, "content": content})}}]}
        events = [{"type": "awaiting_approval", "assistantMessage": message, "autoResults": [],
                   "proposals": [{"kind": "write", "toolCallId": "c1", "path": path, "content": content, **proposal}]},
                  {"type": "done"}] if len(turns) == 1 else [{"type": "content", "delta": "Pronto."}, {"type": "done"}]
        route.fulfill(content_type="text/event-stream", body="".join(f"data: {json.dumps(e)}\n\n" for e in events))
    page.route("**/api/plugins/lm-studio/chat", play)
    plugins_loaded(page)
    page.click('.ce-assistant-switch button:has-text("LM Studio")')
    page.wait_for_selector(".ce-chat")
    box = page.locator(".ce-chat textarea")
    box.fill("troque")
    box.press("Enter")
    page.wait_for_selector(".ce-proposal")
    return turns


def test_lm_studio_writes_a_windows_1252_file_back_in_windows_1252(page, server):
    sheet = server.root / "nomes.csv"
    sheet.write_bytes("nome\r\nJoão\r\n".encode("cp1252"))
    mtime = sheet.stat().st_mtime_ns // 1_000_000
    turns = lm_studio_proposes(page, "nomes.csv", "nome\nJoão\nMaceió\n",
                               {"oldContent": "nome\nJoão\n", "encoding": "cp1252", "mtime": mtime})
    assert "Windows-1252" in page.inner_text(".ce-proposal-header")
    assert "Sobrescrever" in page.inner_text(".ce-proposal-header")
    page.get_by_role("button", name="Aprovar e gravar").click()
    until(page, lambda: len(turns) == 2)
    assert sheet.read_bytes() == "nome\r\nJoão\r\nMaceió\r\n".encode("cp1252")
    assert json.loads(turns[1]["messages"][-1]["content"]) == {"ok": True, "path": "nomes.csv"}
    page.locator(".ce-chat").get_by_text("Gravado: nomes.csv").wait_for()


def test_lm_studio_doesnt_write_over_a_change_made_after_its_proposal(page, server):
    note = server.root / "nota.txt"
    note.write_text("antes\n", encoding="utf-8")
    mtime = note.stat().st_mtime_ns // 1_000_000
    turns = lm_studio_proposes(page, "nota.txt", "proposto\n", {"oldContent": "antes\n", "encoding": "utf-8", "mtime": mtime - 5000})
    page.get_by_role("button", name="Aprovar e gravar").click()
    until(page, lambda: len(turns) == 2)
    assert note.read_text(encoding="utf-8") == "antes\n"
    assert "changed on disk" in json.loads(turns[1]["messages"][-1]["content"])["error"]
    page.locator(".ce-chat").get_by_text("mudou no disco depois da proposta").wait_for()
