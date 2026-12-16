"""The LM Studio plugin's backend messages in English (backend/i18n.py)."""

MESSAGES = {
    # settings.py
    "lm.unreachable": "Couldn't reach LM Studio: {error}",
    "lm.unexpected": "Unexpected answer from LM Studio: no 'data' or 'models' field.",
    "lm.noModel": "No model chosen in Settings.",
    "lm.noLms": "LM Studio's program (lms) not found: {path}",
    "lm.empty": "(empty)",
    "lm.loadFailed": "The model failed to load (exit {code}):\n{output}",
    # chat.py
    "lm.http": "LM Studio answered HTTP {status}: {text}",
    "lm.unreachableAt": "Couldn't reach LM Studio at {url}: {error}",
    "lm.tooManyTools": "Too many tool calls in a row: stopped for safety.",
}
