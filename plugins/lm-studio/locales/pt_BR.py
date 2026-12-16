"""The LM Studio plugin's backend messages in Portuguese — the source (backend/i18n.py)."""

MESSAGES = {
    # settings.py
    "lm.unreachable": "Não deu para falar com o LM Studio: {error}",
    "lm.unexpected": "Resposta inesperada do LM Studio: sem o campo 'data' ou 'models'.",
    "lm.noModel": "Nenhum modelo selecionado nas configurações.",
    "lm.noLms": "Executável do LM Studio (lms) não encontrado: {path}",
    "lm.empty": "(vazio)",
    "lm.loadFailed": "Falha ao carregar o modelo (exit {code}):\n{output}",
    # chat.py
    "lm.http": "LM Studio respondeu HTTP {status}: {text}",
    "lm.unreachableAt": "Não deu para falar com o LM Studio em {url}: {error}",
    "lm.tooManyTools": "Ferramentas demais em sequência: parei por segurança.",
}
