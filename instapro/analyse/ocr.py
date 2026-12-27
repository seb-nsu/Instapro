"""Texterkennung mit RapidOCR. Unter Windows auf der Grafikkarte über DirectML (AMD), sonst CPU.

Aus Videos wird alle `frame_abstand_s` Sekunden ein Bild genommen; Bilder, die sich kaum vom
zuletzt gelesenen unterscheiden, werden übersprungen.
"""
from __future__ import annotations

import sys
import threading
from pathlib import Path

_engine = None
_sperre = threading.RLock()


def engine():
    global _engine
    with _sperre:
        if _engine is None:
            from rapidocr import RapidOCR
            params = {"EngineConfig.onnxruntime.use_dml": True} if sys.platform == "win32" else {}
            _engine = RapidOCR(params=params)
    return _engine


def lies_bild(bild, min_score: float = 0.6) -> str:
    """bild: numpy-Array (BGR), Pfad oder Bytes. Gibt erkannte Zeilen zurück."""
    import cv2
    import numpy as np
    if isinstance(bild, (bytes, bytearray)):
        bild = cv2.imdecode(np.frombuffer(bild, np.uint8), cv2.IMREAD_COLOR)
    elif isinstance(bild, (str, Path)):
        bild = cv2.imread(str(bild))
    if bild is None:
        return ""
    h, w = bild.shape[:2]
    if max(h, w) > 1600:                       # große Bilder verkleinern, spart Zeit
        f = 1600 / max(h, w)
        bild = cv2.resize(bild, (int(w * f), int(h * f)))
    with _sperre:
        r = engine()(bild)
    txts, scores = r.txts or (), r.scores or ()
    return "\n".join(t for t, s in zip(txts, scores) if s >= min_score)


def _fingerabdruck(bild):
    import cv2
    grau = cv2.cvtColor(bild, cv2.COLOR_BGR2GRAY)
    return cv2.resize(grau, (64, 64), interpolation=cv2.INTER_AREA).astype("int16")


def lies_video(pfad: Path, abstand_s: float = 1.5, max_bilder: int = 400,
               schwelle: float = 1.5) -> list[tuple[float, str]]:
    """Liest Text aus einem Video. Ergebnis: [(sekunde, text), ...] ohne doppelte Texte."""
    import cv2
    cap = cv2.VideoCapture(str(pfad))
    if not cap.isOpened():
        return []
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    gesamt = max(0, int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0))      # Mitschnitte (webm) melden teils Unsinn < 0
    schritt = max(1, int(round(fps * abstand_s)))
    out: list[tuple[float, str]] = []
    gesehen: set[str] = set()
    letzter = None
    nr = 0
    gelesen = 0
    sek = naechste = 0.0
    try:
        while gelesen < max_bilder:
            if gesamt:
                if nr >= gesamt:
                    break
                cap.set(cv2.CAP_PROP_POS_FRAMES, nr)
                ok, bild = cap.read()
                sek = nr / fps
            else:                              # Mitschnitt ohne Bildzahl (Bildrate meldet er falsch): nach Zeit gehen
                while ok := cap.grab():
                    sek = cap.get(cv2.CAP_PROP_POS_MSEC) / 1000
                    if sek >= naechste:
                        break
                if ok:
                    ok, bild = cap.retrieve()
                    naechste = sek + abstand_s
            if not ok:
                break
            fa = _fingerabdruck(bild)
            if letzter is None or float(abs(fa - letzter).mean()) > schwelle:
                letzter = fa
                gelesen += 1
                text = lies_bild(bild)
                neu = "\n".join(z for z in text.splitlines() if z not in gesehen)
                gesehen.update(text.splitlines())
                if neu.strip():
                    out.append((round(sek, 1), neu))
            nr += schritt
    finally:
        cap.release()
    return out
