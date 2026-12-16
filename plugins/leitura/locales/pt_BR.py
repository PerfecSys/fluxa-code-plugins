"""As mensagens do backend da Leitura em português — a fonte (backend/i18n.py)."""

MESSAGES = {
    # backend.py: as vozes neurais
    "rd.neuralMissing": "As vozes neurais não estão instaladas nesta máquina (falta {folder}). Rode o vozes\\instalar.ps1 da Leitura.",
    "rd.neuralFailed": "A voz neural falhou: {error}",
    "rd.neuralTimeout": "A voz neural demorou demais para responder e foi parada. Tente de novo.",
    "rd.neuralExited": "O programa das vozes neurais fechou sozinho. O que ele disse está em {log}.",
}
