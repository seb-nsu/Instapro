"""Instagram-Anmeldung im Browserfenster.

Öffnet ein Chromium-Fenster (kommt mit Scrapling/Playwright, kein eigener Browser nötig).
Du meldest dich dort mit dem Zweit-Account an, auch mit Zwei-Faktor-Code. Instapro übernimmt danach
nur die Session-Cookies; das Passwort sieht und speichert Instapro nie. Das Fenster hat kein
dauerhaftes Profil: nach dem Schließen bleibt nur `daten/session/<name>.json`.
"""
from __future__ import annotations

import time

from . import db, einstellungen
from .quellen import instagram


def _playwright():
    try:
        from patchright.sync_api import sync_playwright   # von Scrapling mitgebracht
    except ImportError:
        from playwright.sync_api import sync_playwright
    return sync_playwright


def anmelden(name: str, warte_s: int = 300) -> str:
    """Öffnet das Fenster und wartet, bis die Anmeldung fertig ist. Gibt den Benutzernamen zurück."""
    name = name.strip().lstrip("@").lower()
    if not name:
        raise ValueError("Bitte zuerst den Namen des Zweit-Accounts eintragen.")
    with _playwright()() as p:
        browser = p.chromium.launch(headless=False)
        try:
            ctx = browser.new_context(locale="de-DE")
            seite = ctx.new_page()
            seite.goto("https://www.instagram.com/accounts/login/")
            ende = time.monotonic() + warte_s
            cookies: dict = {}
            while time.monotonic() < ende:
                cookies = {c["name"]: c["value"] for c in ctx.cookies("https://www.instagram.com")}
                if cookies.get("sessionid") and cookies.get("ds_user_id"):
                    time.sleep(2)                       # restliche Cookies setzen lassen
                    cookies = {c["name"]: c["value"] for c in ctx.cookies("https://www.instagram.com")}
                    break
                if seite.is_closed():
                    break
                time.sleep(1)
        finally:
            browser.close()
    if not cookies.get("sessionid"):
        raise instagram.NichtAngemeldet("Anmeldung nicht abgeschlossen (Fenster geschlossen oder Zeit abgelaufen).")
    instagram.speichere_session(name, cookies)
    cfg = einstellungen.lade()
    cfg["instagram"]["account"] = name
    einstellungen.speichere(cfg)
    wer = instagram.angemeldet()
    if not wer:
        raise instagram.NichtAngemeldet("Session gespeichert, aber Instagram nimmt sie nicht an.")
    if wer.lower() != name:
        db.log(f"Angemeldet als {wer}, eingetragen war {name}. Übernehme {wer}.", "warnung")
        instagram.speichere_session(wer, cookies)
        instagram.abmelden(name)
        cfg["instagram"]["account"] = wer.lower()
        einstellungen.speichere(cfg)
    db.log(f"Bei Instagram angemeldet als {wer}")
    return wer
