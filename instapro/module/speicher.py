"""Gemeinsames Speichern von Inhalten (Modul 3) und Repo-Funden (Modul 1)."""
from __future__ import annotations

import json
import re

from .. import db
from ..quellen import github

FUNDORT_NAMEN = {
    "link": "Link", "caption": "Beschreibung", "kommentar_autor": "Kommentar des Autors",
    "kommentar": "Kommentar", "bio": "Bio-Link", "ocr": "Text im Bild/Video", "audio": "Gesprochen",
    "web": "Verlinkte Seite", "eingang": "Direkt geteilt",
}

_KONTAKT = [
    re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"),                                  # E-Mail
    re.compile(r"(?<!\d)(?:\+|00)\d[\d \-/]{7,}\d"),                          # Telefon international
    re.compile(r"(?<![\d/])0\d{2,5}[ \-/]?\d{3,}[ \-]?\d{0,6}(?!\d)"),        # Telefon national
]


def ohne_kontaktdaten(text: str | None) -> str:
    """Entfernt E-Mail-Adressen und Telefonnummern (Datenschutz, Lokal-Finder und Merken)."""
    if not text:
        return text or ""
    for m in _KONTAKT:
        text = m.sub("[entfernt]", text)
    return text


def inhalt_speichern(d: dict) -> int:
    """Legt einen Inhalt an oder ergänzt ihn. Leere Felder überschreiben keine vorhandenen."""
    felder = ["plattform", "autor", "datum", "typ", "titel", "caption", "kommentare", "ocr_text",
              "transkript", "webtext"]
    jetzt = db.jetzt()
    alt = db.eins("SELECT * FROM inhalte WHERE url = ?", (d["url"],))
    werte = {f: d.get(f) for f in felder}
    if alt is None:
        return db.ausfuehren(
            f"INSERT INTO inhalte (url, {', '.join(felder)}, erstellt, aktualisiert) "
            f"VALUES (?, {', '.join('?' for _ in felder)}, ?, ?)",
            (d["url"], *werte.values(), jetzt, jetzt))
    neu = {f: v for f, v in werte.items() if v not in (None, "")}
    if neu:
        db.ausfuehren(f"UPDATE inhalte SET {', '.join(f'{f} = ?' for f in neu)}, aktualisiert = ? WHERE id = ?",
                      (*neu.values(), jetzt, alt["id"]))
    return alt["id"]


def repo_merken(full_name: str, *, inhalt_url: str, fundort: str, stufe: int, plattform: str = "",
                autor: str = "", zeit_s: float | None = None, auszug: str = "",
                pruefen: bool = True) -> str | None:
    """Speichert einen Repo-Fund. Prüft das Repo bei GitHub; nicht vorhandene Repos mit Stufe 4 entfallen.

    Gibt den (kanonischen) full_name zurück oder None.
    """
    full_name = full_name.lower()
    daten = None
    existiert = None
    if pruefen:
        try:
            daten = github.repo_daten(full_name)
            existiert = 1 if daten else 0
        except github.GitHubFehler as e:
            db.log(f"Repo-Prüfung übersprungen: {e}", "warnung")
    if existiert == 0 and (stufe >= 3 or fundort in {"ocr", "audio"}):
        return None                                    # unsicherer Fund und gibt es nicht: verwerfen
    if daten:
        full_name = daten["full_name"].lower()
    jetzt = db.jetzt()
    with db.transaktion() as con:
        alt = con.execute("SELECT full_name FROM repos WHERE full_name = ?", (full_name,)).fetchone()
        if alt is None:
            con.execute("INSERT INTO repos (full_name, anzeige, erstmals, zuletzt) VALUES (?, ?, ?, ?)",
                        (full_name, daten["full_name"] if daten else full_name, jetzt, jetzt))
        else:
            con.execute("UPDATE repos SET zuletzt = ? WHERE full_name = ?", (jetzt, full_name))
        if daten:
            con.execute(
                "UPDATE repos SET anzeige=?, github_id=?, url=?, beschreibung=?, sterne=?, sprache=?, lizenz=?, "
                "topics=?, archiviert=?, fork=?, letzter_push=?, existiert=1, geprueft_am=? WHERE full_name=?",
                (daten["full_name"], daten["github_id"], daten["url"], daten["beschreibung"], daten["sterne"],
                 daten["sprache"], daten["lizenz"], json.dumps(daten["topics"]), int(daten["archiviert"]),
                 int(daten["fork"]), daten["letzter_push"], jetzt, full_name))
        elif existiert == 0:
            con.execute("UPDATE repos SET existiert = 0, geprueft_am = ? WHERE full_name = ?", (jetzt, full_name))
        con.execute(
            "INSERT INTO fundstellen (repo, inhalt_url, plattform, autor, fundort, stufe, zeit_s, textauszug, "
            "erstellt) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(repo, inhalt_url, fundort) DO UPDATE SET "
            "stufe = MIN(stufe, excluded.stufe)",
            (full_name, inhalt_url, plattform, autor, fundort, stufe, zeit_s, (auszug or "")[:300], jetzt))
    return full_name
