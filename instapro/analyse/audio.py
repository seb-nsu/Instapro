"""Spracherkennung mit faster-whisper auf der CPU (int8). Kein ffmpeg nötig (PyAV liest das Video).

Den Ton liest Instapro selbst mit PyAV (16 kHz, mono): faster-whisper 1.2.1 ruft `av.open(...,
metadata_errors=...)` auf, das neuere PyAV-Versionen nicht mehr kennen.
"""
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


def lade_ton(pfad: Path):
    """Ton eines Videos als float32-Array (16 kHz, mono). Leeres Array, wenn es keine Tonspur gibt."""
    import av
    import numpy as np
    teile = []
    with av.open(str(pfad)) as container:
        if not container.streams.audio:
            return np.zeros(0, dtype=np.float32)
        umwandler = av.AudioResampler(format="s16", layout="mono", rate=16000)
        for frame in container.decode(audio=0):
            for f in umwandler.resample(frame):
                teile.append(f.to_ndarray().reshape(-1))
        for f in umwandler.resample(None):
            teile.append(f.to_ndarray().reshape(-1))
    if not teile:
        return np.zeros(0, dtype=np.float32)
    return np.concatenate(teile).astype(np.float32) / 32768.0


def transkribiere(pfad: Path, modell_name: str = "small") -> list[tuple[float, str]]:
    """Gibt [(sekunde, satz), ...] zurück. Leere Liste, wenn das Video keinen Ton hat."""
    ton = lade_ton(pfad)
    if ton.size < 16000 // 2:                    # weniger als eine halbe Sekunde Ton
        return []
    segmente, _info = modell(modell_name).transcribe(
        ton, vad_filter=True, initial_prompt=PROMPT, beam_size=5, condition_on_previous_text=False)
    return [(round(s.start, 1), s.text.strip()) for s in segmente if s.text.strip()]
