"""Fasst den Gitleaks-Bericht zusammen: nur Regel, Datei und Commit, nie den gefundenen Wert.

Das Repo ist öffentlich, das CI-Protokoll auch. Deshalb steht hier kein Ausschnitt, auch kein geschwärzter.
Ende mit 1, sobald es einen Fund gibt; mit 2, wenn der Bericht fehlt oder unlesbar ist.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path


def bericht(funde: list[dict]) -> str:
    if not funde:
        return "Keine Geheimnisse gefunden."
    stellen = sorted({(f.get("File") or "?", (f.get("Commit") or "?")[:12], f.get("RuleID") or "?") for f in funde})
    zeilen = [f"{len(stellen)} Fundstelle(n):"]
    zeilen += [f"- {datei} in Commit {commit} (Regel {regel})" for datei, commit, regel in stellen]
    zeilen.append("Den Schlüssel beim Anbieter sperren und neu ausstellen. Die Historie nicht umschreiben.")
    return "\n".join(zeilen)


def main(pfad: str) -> int:
    try:
        funde = json.loads(Path(pfad).read_text(encoding="utf-8"))
        if not isinstance(funde, list):
            raise ValueError
    except (OSError, ValueError):
        print("Der Gitleaks-Bericht fehlt oder ist unlesbar.")       # nie den Inhalt ausgeben
        return 2
    print(bericht(funde))
    return 1 if funde else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
