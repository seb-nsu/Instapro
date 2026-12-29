"""Einmaliger Nachtrag: Repos eintragen, die nur in schon gespeicherten Auswertungen stehen.

`instapro nachtrag` zeigt nur eine Vorschau und arbeitet dafür auf einer Wegwerf-Kopie der Datenbank.
Erst `instapro nachtrag --ausfuehren` schreibt, nach einer Sicherung. Vorhandene Einträge behalten ihren Stand,
neue bekommen „neu“; es wird nie etwas übernommen und nie ein GitHub-Stern gesetzt. Mehrfach ausführen schadet nicht.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime

import requests

from .. import db, einstellungen
from ..links import github_repos
from ..quellen import github
from . import auswerten


def _namen(auch_texte: bool) -> dict[str, list[tuple[dict, dict]]]:
    """{full_name: [(inhalt, fund), …]} für alle Namen, die noch nicht in der Repo-Liste stehen."""
    da = {r["full_name"] for r in db.abfrage("SELECT full_name FROM repos")}
    out: dict[str, list[tuple[dict, dict]]] = {}
    for i in db.abfrage("SELECT i.*, a.ergebnis FROM inhalte i LEFT JOIN auswertungen a ON a.inhalt_id = i.id "
                        "ORDER BY i.erstellt"):
        funde = auswerten.repos_im_ergebnis(json.loads(i["ergebnis"])) if i["ergebnis"] else {}
        if auch_texte:
            for feld in ("caption", "ocr_text", "transkript"):
                for f in github_repos(i[feld] or ""):          # nur mit github.com, sonst zu viele Bildschirmreste
                    funde.setdefault(f.full_name, {"stufe": max(f.stufe, 3), "auszug": f"aus dem Beitragstext: {f.anzeige}"})
        for name, fund in funde.items():
            if name not in da:
                out.setdefault(name, []).append((i, fund))
    return out


def planen(auch_texte: bool = False, fortschritt=None) -> dict:
    """Prüft jeden fehlenden Namen bei GitHub. Schreibt nur in den Zwischenspeicher."""
    plan = {"eintragen": [], "kennzeichnen": [], "schon_da": [], "weglassen": [], "ungeprueft": [], "fehler": ""}
    namen = _namen(auch_texte)
    da = {r["full_name"] for r in db.abfrage("SELECT full_name FROM repos")}
    for k, (name, stellen) in enumerate(namen.items()):
        if fortschritt:
            fortschritt(k, len(namen), name)
        eintrag = {"name": name, "stellen": stellen, "stufe": min(f["stufe"] for _, f in stellen)}
        if plan["fehler"]:
            plan["ungeprueft"].append(eintrag)
            continue
        try:
            daten = github.repo_daten(name)
        except (github.GitHubFehler, requests.RequestException) as e:
            plan["fehler"] = str(e)
            plan["ungeprueft"].append(eintrag)
            continue
        if daten is None:
            plan["kennzeichnen" if eintrag["stufe"] < 4 else "weglassen"].append(eintrag)
        elif daten["full_name"].lower() in da:
            plan["schon_da"].append({**eintrag, "heisst": daten["full_name"]})
        else:
            plan["eintragen"].append({**eintrag, "heisst": daten["full_name"]})
    return plan


def bericht(plan: dict) -> str:
    def zeile(e: dict) -> str:
        anders = f" (heißt jetzt {e['heisst']})" if e.get("heisst") and e["heisst"].lower() != e["name"] else ""
        return f"  {e['name']}{anders}  ←  {e['stellen'][0][0]['url']}" + (
            f" und {len(e['stellen']) - 1} weitere" if len(e["stellen"]) > 1 else "")
    teile = []
    for schl, titel in (("eintragen", "Fehlen in der Repo-Liste und werden eingetragen (Stand „neu“)"),
                        ("kennzeichnen", "Gibt es bei GitHub nicht, werden als „nicht gefunden“ gekennzeichnet"),
                        ("schon_da", "Unter neuem Namen schon in der Liste, nichts zu tun"),
                        ("weglassen", "Wohl kein Repo (nur „wort/wort“ und bei GitHub nicht vorhanden), bleiben weg"),
                        ("ungeprueft", "Noch nicht geprüft")):
        if plan[schl]:
            teile.append(f"{titel}: {len(plan[schl])}\n" + "\n".join(zeile(e) for e in plan[schl]))
    if plan["fehler"]:
        teile.append(f"GitHub hat die Prüfung abgebrochen: {plan['fehler']}\n"
                     "Bitte später noch einmal starten; der Befehl macht mit dem Rest weiter.")
    return "\n\n".join(teile) or "Es fehlt nichts."


def _sicherung() -> str:
    """Eigene Sicherung mit Uhrzeit: Die tägliche kann von heute früh sein und wird nach 7 Tagen gelöscht."""
    ziel = einstellungen.pfad("sicherung", f"vor-nachtrag-{datetime.now():%Y-%m-%d-%H%M%S}.db")
    dst = sqlite3.connect(ziel)
    try:
        db.verbindung().backup(dst)
    finally:
        dst.close()
    return str(ziel)


def ausfuehren(auch_texte: bool = False, fortschritt=None) -> tuple[dict, str]:
    """Trägt ein, was `planen` nennt. Gibt den Plan und den Pfad der Sicherung zurück (leer, wenn nichts zu tun war)."""
    plan = planen(auch_texte, fortschritt)
    if not plan["eintragen"] and not plan["kennzeichnen"]:
        return plan, ""
    gesichert = _sicherung()
    for e in [*plan["eintragen"], *plan["kennzeichnen"]]:
        for i, fund in e["stellen"]:
            auswerten.repo_eintragen(i, e["name"], fund)
    return plan, gesichert
