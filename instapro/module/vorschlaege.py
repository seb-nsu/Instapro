"""Verlesene Repo-Namen: Gibt es einen gelesenen Namen bei GitHub nicht, ähnliche Namen zum Auswählen anbieten.

Nichts wird von selbst ersetzt. Der gelesene Name bleibt stehen, bis der Nutzer einen Vorschlag annimmt oder den
Eintrag verwirft.
"""
from __future__ import annotations

import json

import requests

from .. import db
from ..quellen import github
from . import speicher


def offen(grenze: int = 1000) -> list[str]:
    """Nicht vorhandene Namen, zu denen noch nicht gesucht wurde."""
    return [r["full_name"] for r in db.abfrage(
        "SELECT full_name FROM repos WHERE existiert = 0 AND vorschlaege IS NULL AND status IN ('neu', 'geprueft') "
        "ORDER BY erstmals LIMIT ?", (grenze,))]


def suchen(hoechstens: int = 10, fortschritt=None) -> int:
    """Sucht zu offenen Namen ähnliche. Bei Drosselung oder ohne Netz ist Schluss, der Rest kommt später."""
    n, namen = 0, offen(hoechstens)
    for k, name in enumerate(namen):
        if fortschritt:
            fortschritt(k, len(namen), name)
        try:
            liste = github.aehnliche(name)
        except (github.GitHubFehler, requests.RequestException) as e:
            db.log(f"Suche nach ähnlichen Repo-Namen abgebrochen: {e}", "warnung")
            break
        db.ausfuehren("UPDATE repos SET vorschlaege = ? WHERE full_name = ?",
                      (json.dumps(liste, ensure_ascii=False), name))
        n += 1
    return n


def liste() -> list[dict]:
    """Nicht vorhandene Namen mit Fundstelle und Vorschlägen (`vorschlaege` ist None, solange nicht gesucht wurde)."""
    out = db.abfrage(
        "SELECT r.full_name, r.status, r.projekt, r.vorschlaege, MIN(f.stufe) AS stufe, f.inhalt_url, f.autor, "
        "f.fundort, f.textauszug FROM repos r JOIN fundstellen f ON f.repo = r.full_name "
        "WHERE r.existiert = 0 AND r.status IN ('neu', 'geprueft') GROUP BY r.full_name ORDER BY r.erstmals DESC")
    for r in out:
        r["vorschlaege"] = json.loads(r["vorschlaege"]) if r["vorschlaege"] is not None else None
    return out


def annehmen(gelesen: str, richtig: str) -> str:
    """Der Nutzer bestätigt den richtigen Namen: Fundstellen dorthin übertragen, den gelesenen Namen verwerfen."""
    if not github.repo_daten(richtig):
        raise github.GitHubFehler(f"{richtig} gibt es bei GitHub nicht.")
    alt = db.eins("SELECT projekt FROM repos WHERE full_name = ?", (gelesen,))
    name = richtig.lower()
    for f in db.abfrage("SELECT * FROM fundstellen WHERE repo = ?", (gelesen,)):
        name = speicher.repo_merken(richtig, inhalt_url=f["inhalt_url"], fundort=f["fundort"], stufe=f["stufe"],
                                    plattform=f["plattform"] or "", autor=f["autor"] or "", zeit_s=f["zeit_s"],
                                    auszug=f"(gelesen als {gelesen}) {f['textauszug'] or ''}") or name
    if alt and alt["projekt"]:
        db.ausfuehren("UPDATE repos SET projekt = COALESCE(projekt, ?) WHERE full_name = ?", (alt["projekt"], name))
    db.ausfuehren("UPDATE repos SET status = 'verworfen', ersetzt_durch = ? WHERE full_name = ?", (name, gelesen))
    return name
