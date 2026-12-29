"""Abgleich mit der Projektlandkarte, nur lesend.

Liest `extern.json` und `eingang.json` aus dem lokalen Klon (Einstellung landkarte.pfad) oder,
wenn der fehlt, über die GitHub-API aus seb-nsu/Projektlandkarte (Token braucht Lesezugriff).
Zeigt pro Repo, ob es dort schon steht und mit welchem Status. Schreibt nie in die Landkarte.
"""
from __future__ import annotations

import base64
import json
import re
from pathlib import Path

from . import db, einstellungen
from .geheim import schwaerze
from .quellen import github

REPO = "seb-nsu/Projektlandkarte"


def _schluessel(url_oder_name: str) -> str:
    m = re.search(r"github\.com/([\w.-]+/[\w.-]+)", url_oder_name or "")
    return (m.group(1) if m else url_oder_name or "").lower().removesuffix(".git")


def _lies(datei: str) -> dict:
    pfad = Path(einstellungen.lade()["landkarte"]["pfad"]).expanduser() / datei
    if pfad.exists():
        return json.loads(pfad.read_text(encoding="utf-8"))
    r = github.anfrage("GET", f"/repos/{REPO}/contents/{datei}")
    if r.status_code != 200:                        # früher galt das 6 Stunden lang als „Landkarte ist leer“
        raise github.GitHubFehler(f"GitHub antwortet mit {r.status_code}")
    j = r.json()
    if j.get("content"):
        return json.loads(base64.b64decode(j["content"]).decode("utf-8"))
    if j.get("download_url"):                       # Dateien über 1 MB
        r2 = github.anfrage("GET", f"/repos/{REPO}/git/blobs/{j['sha']}")
        return json.loads(base64.b64decode(r2.json()["content"]).decode("utf-8"))
    return {}


def fehler() -> str:
    """Warum der Abgleich zuletzt nicht ging (leer = kein Fehler in den letzten 15 Minuten)."""
    return db.cache_hole("landkarte_fehler", 15 * 60) or ""


def bestand(neu_laden: bool = False) -> dict[str, str]:
    """{'besitzer/repo': 'extern: übernommen' | 'eingang: neu' ...}, 6 Stunden zwischengespeichert."""
    if not neu_laden:
        if (t := db.cache_hole("landkarte_bestand", 6 * 3600)) is not None:
            return t
        if fehler():                                # sonst wartet jeder Klick in der Oberfläche wieder auf GitHub
            return {}
    out: dict[str, str] = {}
    try:
        for k, x in (_lies("eingang.json").get("repos") or {}).items():
            out[k.lower()] = f"Eingang: {x.get('status', 'neu')}"
        for e in _lies("extern.json").get("eintraege") or []:
            k = _schluessel(e.get("url") or e.get("name") or "")
            if "/" in k:
                out[k] = f"Extern: {e.get('status', '')}".strip()
    except Exception as e:  # noqa: BLE001
        db.log(f"Projektlandkarte nicht lesbar: {e}", "warnung")
        db.cache_setze("landkarte_fehler", schwaerze(str(e))[:200] or "unbekannt")
        return {}
    db.cache_setze("landkarte_fehler", "")
    db.cache_setze("landkarte_bestand", out)
    return out
