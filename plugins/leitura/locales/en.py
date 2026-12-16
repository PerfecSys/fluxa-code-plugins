"""The Reading plugin's backend messages in English (backend/i18n.py)."""

MESSAGES = {
    # backend.py: the neural voices
    "rd.neuralMissing": "The neural voices aren't installed on this machine ({folder} is missing). Run the Reading's vozes\\instalar.ps1.",
    "rd.neuralFailed": "The neural voice failed: {error}",
    "rd.neuralTimeout": "The neural voice took too long to answer and was stopped. Try again.",
    "rd.neuralExited": "The neural voices' program closed by itself. What it said is in {log}.",
}
