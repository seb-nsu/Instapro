"""Exporte: CSV (mit Schutz vor Formel-Einschleusung) und Übergabe an die Projektlandkarte.

Übergabe an die Projektlandkarte: Die Landkarte liest beim lokalen aktualisieren.ps1 (höchstens alle 6 Tage) die eigenen GitHub-Sterne in ihren
Eingang (`eingang.json`). „Übernehmen“ setzt deshalb einen Stern. Für `extern.json` erzeugt Instapro
die passenden Befehle (`landkarte.py --extern-neu <url>`) zum Kopieren.
"""
from __future__ import annotations

import csv
import io
import json

from . import db, einstellungen

_GEFAEHRLICH = ("=", "+", "-", "@", "\t", "\r")


def zelle(wert) -> str:
    """Verhindert, dass Excel einen Zellinhalt als Formel ausführt."""
    if wert is None:
        return ""
    s = str(wert)
    if s.startswith(_GEFAEHRLICH):
        return "'" + s
    return s


def csv_text(zeilen: list[dict], spalten: list[str] | None = None) -> str:
    if not zeilen:
        return ""
    spalten = spalten or list(zeilen[0].keys())
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";", quoting=csv.QUOTE_MINIMAL)
    w.writerow(spalten)
    for z in zeilen:
        w.writerow([zelle(z.get(s)) for s in spalten])
    return "﻿" + buf.getvalue()                      # BOM, damit Excel Umlaute richtig zeigt


def repos_fuer_landkarte(nur_status: tuple[str, ...] = ("uebernommen",)) -> list[dict]:
    """Repos im Format, das `entdecken.einsortieren` der Projektlandkarte versteht."""
    platzhalter = ",".join("?" for _ in nur_status)
    out = []
    for r in db.abfrage(f"SELECT * FROM repos WHERE existiert = 1 AND status IN ({platzhalter})", nur_status):
        out.append({"full_name": r["anzeige"] or r["full_name"], "url": r["url"], "text": r["beschreibung"],
                    "stars": r["sterne"], "language": r["sprache"], "license": r["lizenz"],
                    "topics": json.loads(r["topics"] or "[]")})
    return out


def landkarte_datei() -> str:
    ziel = einstellungen.pfad("export", "landkarte-funde.json")
    ziel.write_text(json.dumps(repos_fuer_landkarte(), ensure_ascii=False, indent=1), encoding="utf-8")
    return str(ziel)


def extern_befehle() -> str:
    """Befehle für die Repos, die für extern.json markiert sind."""
    pfad = einstellungen.lade()["landkarte"]["pfad"]
    zeilen = [f'python "{pfad}\\landkarte.py" --extern-neu {r["url"] or "https://github.com/" + r["full_name"]}'
              for r in db.abfrage("SELECT * FROM repos WHERE fuer_extern = 1 AND existiert = 1")]
    return "\n".join(zeilen)
