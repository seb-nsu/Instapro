"""Modul 3: Merken. Jeder geteilte Link wird als Inhalt gespeichert und ist per Volltext durchsuchbar.

Instagram-, TikTok- und YouTube-Links speichert der GitHub-Finder gleich mit (Beschreibung, OCR,
Transkript). Hier landen Webseiten und direkt geteilte GitHub-Links.
"""
from __future__ import annotations

import re

import requests

from .. import db, einstellungen
from ..links import Ziel, github_repos
from ..quellen import github, web
from . import speicher
from .github_finder import Ergebnis


def github_link(ziel: Ziel, quelle: str) -> Ergebnis:
    """Direkt geteilter GitHub-Link: Repo eintragen (Stufe 1) und README als Inhalt merken."""
    url = f"https://github.com/{ziel.kennung}"
    name = speicher.repo_merken(ziel.kennung, inhalt_url=url, fundort="eingang", stufe=1, plattform="github",
                                auszug=f"geteilt über {quelle}")
    if name and einstellungen.lade()["landkarte"]["direkt_geteilte_sternen"]:
        uebernehmen(name)
    seite = web.lies(url, max_zeichen=20000)
    speicher.inhalt_speichern({"url": url, "plattform": "github", "autor": ziel.kennung.split("/")[0],
                               "typ": "repo", "titel": seite["titel"] or ziel.kennung, "webtext": seite["text"]})
    return Ergebnis(url, [name] if name else [], [] if name else ["Repo existiert nicht (mehr)"])


def webseite(ziel: Ziel) -> Ergebnis:
    seite = web.lies(ziel.url)
    if seite["fehler"] and not seite["text"]:
        speicher.inhalt_speichern({"url": ziel.url, "plattform": "web", "typ": "seite", "titel": ziel.url})
        return Ergebnis(ziel.url, [], [f"Seite nicht lesbar: {seite['fehler']}"])
    url = seite["url"] or ziel.url
    speicher.inhalt_speichern({"url": url, "plattform": "web", "typ": "seite", "titel": seite["titel"],
                               "webtext": speicher.ohne_kontaktdaten(seite["text"])})
    repos = []
    for l in [*seite["links"], seite["text"]]:
        for f in github_repos(l):
            name = speicher.repo_merken(f.full_name, inhalt_url=url, fundort="web", stufe=max(f.stufe, 2),
                                        plattform="web", auszug=seite["titel"])
            if name and name not in repos:
                repos.append(name)
    return Ergebnis(url, repos)


def _fts_anfrage(text: str) -> str:
    """Macht aus Suchworten eine sichere FTS5-Anfrage (jedes Wort als Präfix, UND-verknüpft)."""
    worte = re.findall(r"[\w\-.]+", text, re.UNICODE)
    return " ".join(f'"{w.replace(chr(34), "")}"*' for w in worte[:12])


def suche(text: str = "", *, status: str | None = None, plattform: str | None = None,
          grenze: int = 200) -> list[dict]:
    bedingungen, params = [], []
    if status:
        bedingungen.append("i.status = ?")
        params.append(status)
    if plattform:
        bedingungen.append("i.plattform = ?")
        params.append(plattform)
    wo = (" AND " + " AND ".join(bedingungen)) if bedingungen else ""
    if text.strip():
        return db.abfrage(
            "SELECT i.*, snippet(inhalte_fts, -1, '«', '»', ' … ', 14) AS treffer FROM inhalte_fts "
            f"JOIN inhalte i ON i.id = inhalte_fts.rowid WHERE inhalte_fts MATCH ?{wo} ORDER BY rank LIMIT ?",
            (_fts_anfrage(text), *params, grenze))
    return db.abfrage(f"SELECT i.*, '' AS treffer FROM inhalte i WHERE 1=1{wo} ORDER BY i.erstellt DESC LIMIT ?",
                      (*params, grenze))


def setze(inhalt_id: int, *, status: str | None = None, notiz: str | None = None) -> None:
    if status is not None:
        db.ausfuehren("UPDATE inhalte SET status = ?, aktualisiert = ? WHERE id = ?", (status, db.jetzt(), inhalt_id))
    if notiz is not None:
        db.ausfuehren("UPDATE inhalte SET notiz = ?, aktualisiert = ? WHERE id = ?", (notiz, db.jetzt(), inhalt_id))


def volltext(i: dict) -> str:
    """Der ganze gemerkte Text eines Inhalts (für den Kopierknopf)."""
    teile = [i.get("titel"), i.get("url"), i.get("caption"),
             i.get("ocr_text") and "Text im Bild/Video:\n" + i["ocr_text"],
             i.get("transkript") and "Gesprochen:\n" + i["transkript"],
             i.get("kommentare") and "Kommentare:\n" + i["kommentare"],
             i.get("webtext"), i.get("notiz") and "Notiz: " + i["notiz"]]
    return "\n\n".join(t for t in teile if t)


def uebernehmen(full_name: str) -> str:
    """Stand „übernommen“, Exportdatei für die Landkarte neu schreiben, je nach Einstellung GitHub-Stern.

    Gibt eine Meldung zurück, wenn der Stern nicht geklappt hat (übernommen ist das Repo trotzdem).
    """
    from .. import export
    db.ausfuehren("UPDATE repos SET status = 'uebernommen' WHERE full_name = ?", (full_name,))
    export.landkarte_datei()
    if einstellungen.lade()["landkarte"]["stern_bei_uebernehmen"]:
        try:
            github.stern(full_name)
        except (github.GitHubFehler, requests.RequestException) as e:
            db.log(f"{full_name}: {e}", "warnung")
            return f"{full_name} ist übernommen, aber ohne Stern: {e}"
    return ""
