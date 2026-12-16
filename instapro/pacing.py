"""Pausen zwischen Instagram-Anfragen und Drosselungs-Sperre.

Bei 429 oder einer Sperr-Meldung stoppt Instapro alle Instagram-Arbeit bis zur gespeicherten Zeit.
Kein Umgehen über Scrapling oder andere Wege.
"""
from __future__ import annotations

import random
import threading
import time
from datetime import datetime, timedelta, timezone

from . import db, einstellungen

SPERRE = "instagram_gesperrt_bis"


class Gesperrt(RuntimeError):
    """Instagram ist bis `bis` gesperrt (nach Drosselung)."""

    def __init__(self, bis: datetime):
        super().__init__(f"Instagram pausiert bis {bis.astimezone().strftime('%d.%m. %H:%M')}")
        self.bis = bis


class Angehalten(RuntimeError):
    """Der Nutzer hat „Anhalten“ oder „Suche abbrechen“ gedrückt. Laufende Aufträge hören an der nächsten
    Anfrage auf; fortsetzbare Aufträge machen später an derselben Stelle weiter."""


# Wird von der Oberfläche gesetzt und vor jeder Anfrage geprüft (Instagram, instagrapi, HikerAPI).
anhalten = threading.Event()


def pruefe_anhalten() -> None:
    if anhalten.is_set():
        raise Angehalten("Angehalten")


def gesperrt_bis() -> datetime | None:
    wert = db.meta_hole(SPERRE)
    if not wert:
        return None
    bis = datetime.fromisoformat(wert)
    return bis if bis > datetime.now(timezone.utc) else None


def pruefe() -> None:
    bis = gesperrt_bis()
    if bis:
        raise Gesperrt(bis)


def sperre(minuten: float | None = None, grund: str = "") -> datetime:
    cfg = einstellungen.lade()["pausen"]
    minuten = minuten if minuten is not None else cfg["nach_drosselung_min"]
    # Wiederholte Sperren verdoppeln die Wartezeit, höchstens 24 h
    zaehler = int(db.meta_hole("sperren_in_folge", "0")) + 1
    db.meta_setze("sperren_in_folge", str(zaehler))
    minuten = min(minuten * 2 ** (zaehler - 1), 24 * 60)
    bis = datetime.now(timezone.utc) + timedelta(minutes=minuten)
    db.meta_setze(SPERRE, bis.isoformat())
    db.log(f"Instagram gedrosselt ({grund or 'ohne Grund'}). Pause {minuten:.0f} min.", "warnung")
    return bis


def entsperre() -> None:
    db.meta_setze(SPERRE, "")


def erfolg() -> None:
    """Nach einem erfolgreichen Abruf: Zähler für wiederholte Sperren zurücksetzen."""
    if db.meta_hole("sperren_in_folge", "0") != "0":
        db.meta_setze("sperren_in_folge", "0")


_letzte = 0.0


def warte(anhaltbar: bool = True) -> None:
    """Zufällige Pause vor jeder Instagram-Anfrage. Hört sofort auf, wenn „Anhalten“ gedrückt wurde."""
    global _letzte
    if anhaltbar:
        pruefe_anhalten()
    pruefe()
    cfg = einstellungen.lade()["pausen"]
    soll = random.uniform(float(cfg["min"]), float(cfg["max"]))
    rest = soll - (time.monotonic() - _letzte)
    if rest > 0:
        if anhaltbar and anhalten.wait(rest):
            raise Angehalten("Angehalten")
        if not anhaltbar:
            time.sleep(rest)
    _letzte = time.monotonic()
