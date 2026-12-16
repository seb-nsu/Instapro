"""Exporte: CSV (mit Schutz vor Formel-Einschleusung) und Übergabe an die Projektlandkarte.

Übergabe an die Projektlandkarte: `daten/landkarte_funde.json` mit allen übernommenen Repos, im Format
{"quelle": "Instapro", "funde": [{"full_name", "beschreibung", "sprache", ...}]}. Geschrieben bei jedem
„übernommen“ und beim täglichen Lauf. Die Landkarte liest sie mit `aktualisieren.ps1 -Funde <pfad>`.
Für `extern.json` erzeugt Instapro die passenden Befehle (`landkarte.py --extern-neu <url>`) zum Kopieren.
"""
from __future__ import annotations

import csv
import io
import json
import os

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


def repos_fuer_landkarte() -> list[dict]:
    """Übernommene Repos im Format, das `landkarte.py --eingang-datei` liest."""
    out = []
    for r in db.abfrage("SELECT * FROM repos WHERE existiert IS NOT 0 AND status = 'uebernommen' "
                        "ORDER BY full_name"):
        out.append({"full_name": r["anzeige"] or r["full_name"],
                    "url": r["url"] or f"https://github.com/{r['anzeige'] or r['full_name']}",
                    "beschreibung": r["beschreibung"] or "", "sprache": r["sprache"] or "",
                    "lizenz": r["lizenz"] or "", "topics": json.loads(r["topics"] or "[]")})
    return out


def landkarte_pfad():
    return einstellungen.pfad("landkarte_funde.json")


def landkarte_datei() -> str:
    """Schreibt daten/landkarte_funde.json (bei jedem „übernommen“ und beim täglichen Lauf).

    Die Projektlandkarte übernimmt sie mit `.\\aktualisieren.ps1 -Funde <pfad>` bzw.
    `landkarte.py --eingang-datei <pfad>` in ihren Eingang; Doppelte legt sie nicht an.
    """
    ziel = landkarte_pfad()
    inhalt = {"quelle": "Instapro", "erstellt": db.jetzt(), "funde": repos_fuer_landkarte()}
    tmp = ziel.with_suffix(".tmp")
    tmp.write_text(json.dumps(inhalt, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, ziel)
    return str(ziel)


def landkarte_befehl() -> str:
    pfad = einstellungen.lade()["landkarte"]["pfad"] or r"~\code\Projektlandkarte"
    return f'cd "{pfad}"; .\\aktualisieren.ps1 -Funde "{landkarte_pfad()}"'


def extern_befehle() -> str:
    """Befehle für die Repos, die für extern.json markiert sind."""
    pfad = einstellungen.lade()["landkarte"]["pfad"]
    zeilen = [f'python "{pfad}\\landkarte.py" --extern-neu {r["url"] or "https://github.com/" + r["full_name"]}'
              for r in db.abfrage("SELECT * FROM repos WHERE fuer_extern = 1 AND existiert = 1")]
    return "\n".join(zeilen)
