"""Tägliche Sicherung der Datenbank nach `daten/sicherung/` (die letzten 7 bleiben)."""
from __future__ import annotations

import sqlite3
from datetime import date

from . import db, einstellungen


def sichern(behalten: int = 7) -> str:
    ordner = einstellungen.pfad("sicherung", "x").parent
    ziel = ordner / f"instapro-{date.today().isoformat()}.db"
    if not ziel.exists():
        dst = sqlite3.connect(ziel)
        try:
            db.verbindung().backup(dst)
        finally:
            dst.close()
    for alt in sorted(ordner.glob("instapro-*.db"))[:-behalten]:
        alt.unlink(missing_ok=True)
    return str(ziel)
