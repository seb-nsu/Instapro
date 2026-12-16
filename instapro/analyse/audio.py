"""Spracherkennung mit faster-whisper auf der CPU (int8). Kein ffmpeg nötig (PyAV liest das Video)."""
from __future__ import annotations

import threading
from pathlib import Path

_modelle: dict = {}
_sperre = threading.Lock()

# Hilft Whisper, Fachbegriffe richtig zu schreiben
PROMPT = ("GitHub, Repository, Repo, open source, Python, JavaScript, TypeScript, Rust, npm, pip, "
          "Stars, Link in Bio, Claude, ChatGPT, LLM, AI Agent, MCP.")


def modell(name: str = "small"):
    with _sperre:
        if name not in _modelle:
            from faster_whisper import WhisperModel
            _modelle[name] = WhisperModel(name, device="cpu", compute_type="int8")
        return _modelle[name]


def transkribiere(pfad: Path, modell_name: str = "small") -> list[tuple[float, str]]:
    """Gibt [(sekunde, satz), ...] zurück. Leere Liste, wenn das Video keinen Ton hat."""
    try:
        segmente, _info = modell(modell_name).transcribe(
            str(pfad), vad_filter=True, initial_prompt=PROMPT, beam_size=5, condition_on_previous_text=False)
        return [(round(s.start, 1), s.text.strip()) for s in segmente if s.text.strip()]
    except Exception as e:  # noqa: BLE001 - z. B. Video ohne Tonspur
        if "audio" in str(e).lower() or "stream" in str(e).lower():
            return []
        raise
