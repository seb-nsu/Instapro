"""Pausen zwischen Instagram-Anfragen und Drosselungs-Sperre.

Bei 429 oder einer Sperr-Meldung stoppt Instapro alle Instagram-Arbeit bis zur gespeicherten Zeit.
Kein Umgehen über Scrapling oder andere Wege.

Ruhig arbeiten (19.12.2026: 19 Beiträge in 6 Minuten führten zu feedback_required und Sicherheitsprüfung):
- Pausen zwischen Anfragen mindestens `PAUSE_MIN_S`, egal was in den Einstellungen steht.
- Tagesobergrenze an Anfragen mit dem Zweit-Account (`pausen.max_pro_tag`).
- Nach einer neuen Anmeldung erst nach `pausen.nach_anmeldung_min` loslegen.
- Sperre nach Drosselung mindestens `SPERRE_MIN_MIN`; wiederholte Sperren verdoppeln sich, ein einzelner Erfolg
  setzt das nicht zurück (erst 24 h ohne Sperre).
- Sicherheitsprüfung (Challenge/Checkpoint): Sperre bis zur Freigabe von Hand („Pause aufheben“).
"""
from __future__ import annotations

import random
import threading
import time
from datetime import datetime, timedelta, timezone

from . import db, einstellungen

SPERRE = "instagram_gesperrt_bis"
LETZTE_SPERRE = "instagram_letzte_sperre"
ZAEHLER_TAG = "instagram_anfragen_tag"

PAUSE_MIN_S = 20.0           # Untergrenze, auch wenn die Einstellungen weniger sagen
PAUSE_MAX_S = 45.0
SPERRE_MIN_MIN = 6 * 60      # nach feedback_required / 429 mindestens 6 Stunden
HAND_TAGE = 30               # „bis zur Freigabe“: praktisch unbegrenzt, „Pause aufheben“ beendet sie


class Gesperrt(RuntimeError):
    """Instagram ist bis `bis` gesperrt (nach Drosselung, Tagesobergrenze oder Sicherheitsprüfung)."""

    def __init__(self, bis: datetime, text: str = ""):
        if not text:
            if bis - datetime.now(timezone.utc) > timedelta(days=HAND_TAGE - 1):
                text = "Instagram pausiert bis zur Freigabe (Sicherheitsprüfung). Einstellungen → „Pause aufheben“"
            else:
                text = f"Instagram pausiert bis {bis.astimezone().strftime('%d.%m. %H:%M')}"
        super().__init__(text)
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


def _setze_sperre(bis: datetime) -> None:
    """Nie verkürzen: eine längere bestehende Sperre bleibt."""
    alt = gesperrt_bis()
    if alt is None or bis > alt:
        db.meta_setze(SPERRE, bis.isoformat())


def sperre(minuten: float | None = None, grund: str = "") -> datetime:
    cfg = einstellungen.lade()["pausen"]
    minuten = minuten if minuten is not None else max(float(cfg["nach_drosselung_min"]), SPERRE_MIN_MIN)
    # Wiederholte Sperren verdoppeln die Wartezeit, höchstens 48 h
    zaehler = int(db.meta_hole("sperren_in_folge", "0")) + 1
    db.meta_setze("sperren_in_folge", str(zaehler))
    minuten = min(minuten * 2 ** (zaehler - 1), 48 * 60)
    jetzt = datetime.now(timezone.utc)
    _setze_sperre(jetzt + timedelta(minutes=minuten))
    db.meta_setze(LETZTE_SPERRE, jetzt.isoformat())
    db.log(f"Instagram gedrosselt ({grund or 'ohne Grund'}). Pause {minuten / 60:.1f} h.", "warnung")
    return gesperrt_bis()


def sperre_bis_freigabe(grund: str = "") -> datetime:
    """Sicherheitsprüfung (Challenge/Checkpoint): alles stoppen, bis der Nutzer „Pause aufheben“ drückt."""
    jetzt = datetime.now(timezone.utc)
    _setze_sperre(jetzt + timedelta(days=HAND_TAGE))
    db.meta_setze(LETZTE_SPERRE, jetzt.isoformat())
    db.meta_setze("sperren_in_folge", str(int(db.meta_hole("sperren_in_folge", "0")) + 1))
    db.log(f"Instagram verlangt eine Sicherheitsprüfung ({grund or 'ohne Grund'}). Instapro pausiert, bis du "
           "im Browser bestätigt hast und unter Einstellungen „Pause aufheben“ drückst. Am besten 1–2 Tage warten.",
           "fehler")
    return gesperrt_bis()


def ruhezeit_nach_anmeldung() -> datetime | None:
    """Nach einer neuen Anmeldung nicht sofort loslegen (sieht sonst nach übernommenem Konto aus)."""
    minuten = float(einstellungen.lade()["pausen"].get("nach_anmeldung_min", 0) or 0)
    if minuten <= 0:
        return None
    bis = datetime.now(timezone.utc) + timedelta(minutes=minuten)
    _setze_sperre(bis)
    db.log(f"Neue Instagram-Anmeldung: Instapro wartet {minuten / 60:.1f} h, bevor es den Zweit-Account benutzt.")
    return bis


def entsperre() -> None:
    db.meta_setze(SPERRE, "")


def erfolg() -> None:
    """Nach einem erfolgreichen Abruf: Zähler für wiederholte Sperren erst nach 24 h ohne Sperre zurücksetzen.

    Ein einzelner Erfolg direkt nach einer Sperre heißt nicht, dass Instagram wieder entspannt ist."""
    if db.meta_hole("sperren_in_folge", "0") == "0":
        return
    letzte = db.meta_hole(LETZTE_SPERRE)
    if letzte and datetime.now(timezone.utc) - datetime.fromisoformat(letzte) < timedelta(hours=24):
        return
    db.meta_setze("sperren_in_folge", "0")


def _heute() -> str:
    return datetime.now().astimezone().date().isoformat()


def anfragen_heute() -> int:
    tag, _, n = db.meta_hole(ZAEHLER_TAG).partition(":")
    return int(n) if tag == _heute() and n else 0


def _zaehle() -> None:
    """Tagesobergrenze für Anfragen mit dem Zweit-Account."""
    grenze = int(einstellungen.lade()["pausen"].get("max_pro_tag", 0) or 0)
    n = anfragen_heute()
    if grenze and n >= grenze:
        morgen = datetime.now().astimezone().replace(hour=0, minute=5, second=0, microsecond=0) + timedelta(days=1)
        raise Gesperrt(morgen.astimezone(timezone.utc),
                       f"Tagesobergrenze von {grenze} Instagram-Anfragen erreicht. Weiter ab morgen.")
    db.meta_setze(ZAEHLER_TAG, f"{_heute()}:{n + 1}")


_letzte = 0.0


def warte(anhaltbar: bool = True) -> None:
    """Zufällige Pause vor jeder Instagram-Anfrage. Hört sofort auf, wenn „Anhalten“ gedrückt wurde."""
    global _letzte
    if anhaltbar:
        pruefe_anhalten()
    pruefe()
    _zaehle()
    cfg = einstellungen.lade()["pausen"]
    unten = max(float(cfg["min"]), PAUSE_MIN_S)
    oben = max(float(cfg["max"]), unten + 5, PAUSE_MAX_S)
    soll = random.uniform(unten, oben)
    rest = soll - (time.monotonic() - _letzte)
    if rest > 0:
        if anhaltbar and anhalten.wait(rest):
            raise Angehalten("Angehalten")
        if not anhaltbar:
            time.sleep(rest)
    _letzte = time.monotonic()
