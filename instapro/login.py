"""Instagram-Anmeldung: aus Firefox übernehmen oder im Browserfenster.

Weg 1 (einfach): Du bist in Firefox schon mit dem Zweit-Account bei Instagram angemeldet.
Instapro liest dann nur die Instagram-Cookies aus Firefox und prüft, dass es wirklich der
eingetragene Zweit-Account ist. Ein anderer Account (z. B. der Hauptaccount) wird abgelehnt.

Weg 2: Browserfenster.

Öffnet ein Chromium-Fenster (kommt mit Scrapling/Playwright, kein eigener Browser nötig).
Du meldest dich dort mit dem Zweit-Account an, auch mit Zwei-Faktor-Code. Instapro übernimmt danach
nur die Session-Cookies; das Passwort sieht und speichert Instapro nie. Das Fenster hat kein
dauerhaftes Profil: nach dem Schließen bleibt nur `daten/session/<name>.json`.
"""
from __future__ import annotations

import os
import shutil
import sqlite3
import tempfile
import time
from pathlib import Path

from . import db, einstellungen, pacing
from .quellen import instagram


def _playwright():
    try:
        from patchright.sync_api import sync_playwright   # von Scrapling mitgebracht
    except ImportError:
        from playwright.sync_api import sync_playwright
    return sync_playwright


def anmelden(name: str, warte_s: int = 600) -> str:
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
            try:
                ua = seite.evaluate("navigator.userAgent")
            except Exception:  # noqa: BLE001
                ua = ""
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
    _pruefe_keine_sperre()
    instagram.speichere_session(name, cookies)
    cfg = einstellungen.lade()
    cfg["instagram"]["account"] = name
    cfg["instagram"]["user_agent"] = ua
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
    pacing.ruhezeit_nach_anmeldung()
    return wer


# ------------------------------------------------------------- Firefox ----

def firefox_profile() -> list[Path]:
    """Firefox-Profile mit Cookie-Datei, zuletzt benutztes zuerst."""
    wurzeln = [Path(os.environ.get("APPDATA", "")) / "Mozilla" / "Firefox" / "Profiles",
               Path.home() / ".mozilla" / "firefox"]
    profile = [p.parent for w in wurzeln if w.is_dir() for p in w.glob("*/cookies.sqlite")]
    return sorted(profile, key=lambda p: (p / "cookies.sqlite").stat().st_mtime, reverse=True)


def firefox_cookies(profil: Path) -> dict:
    """Instagram-Cookies aus einem Firefox-Profil. Liest eine Kopie, Firefox darf dabei offen sein."""
    with tempfile.TemporaryDirectory() as tmp:
        for endung in ("", "-wal", "-shm"):
            quelle = profil / f"cookies.sqlite{endung}"
            if quelle.exists():
                shutil.copy2(quelle, Path(tmp) / f"cookies.sqlite{endung}")
        con = sqlite3.connect(Path(tmp) / "cookies.sqlite")
        try:
            zeilen = con.execute(
                "SELECT name, value, originAttributes FROM moz_cookies "
                "WHERE host IN ('.instagram.com', 'instagram.com', 'www.instagram.com', '.www.instagram.com') "
                "ORDER BY originAttributes != '', lastAccessed").fetchall()
        finally:
            con.close()
    cookies: dict = {}
    for name, wert, herkunft in zeilen:
        if herkunft and "sessionid" in cookies:
            continue                         # Container-Tabs nur, wenn der normale Tab nichts hat
        cookies[name] = wert
    return cookies


def aus_firefox(name: str) -> str:
    """Übernimmt die Instagram-Anmeldung aus Firefox, nur wenn es der eingetragene Zweit-Account ist."""
    name = name.strip().lstrip("@").lower()
    if not name:
        raise ValueError("Bitte zuerst den Namen des Zweit-Accounts eintragen.")
    profile = firefox_profile()
    if not profile:
        raise instagram.NichtAngemeldet("Kein Firefox-Profil gefunden.")
    cookies = {}
    for p in profile:
        try:
            cookies = firefox_cookies(p)
        except (OSError, sqlite3.Error) as e:
            raise instagram.NichtAngemeldet(f"Firefox-Cookies nicht lesbar ({e}). Firefox kurz schließen und "
                                            "noch einmal versuchen.") from e
        if cookies.get("sessionid"):
            break
    if not cookies.get("sessionid"):
        raise instagram.NichtAngemeldet("In Firefox ist niemand bei Instagram angemeldet.")
    _pruefe_keine_sperre()
    alt_cfg = einstellungen.lade()["instagram"]
    alt, alt_ua = alt_cfg["account"], alt_cfg.get("user_agent", "")
    instagram.speichere_session(name, cookies)
    cfg = einstellungen.lade()
    cfg["instagram"]["account"] = name
    cfg["instagram"]["user_agent"] = firefox_user_agent(p)
    einstellungen.speichere(cfg)
    wer = instagram.angemeldet()
    if not wer or wer.lower() != name:
        instagram.abmelden(name)             # falscher Account: nichts behalten
        cfg["instagram"]["account"] = alt
        cfg["instagram"]["user_agent"] = alt_ua
        einstellungen.speichere(cfg)
        if wer:
            raise instagram.NichtAngemeldet(
                f"In Firefox ist @{wer} angemeldet, nicht @{name}. Bitte in Firefox zum Zweit-Account wechseln.")
        raise instagram.NichtAngemeldet("Instagram nimmt die Firefox-Anmeldung nicht an.")
    db.log(f"Instagram-Anmeldung aus Firefox übernommen: {wer}")
    pacing.ruhezeit_nach_anmeldung()
    return wer


def _pruefe_keine_sperre() -> None:
    """Während einer Pause (Drosselung, Sicherheitsprüfung) keine Anmeldung prüfen: das wäre eine Anfrage."""
    bis = pacing.gesperrt_bis()
    if bis:
        raise instagram.NichtAngemeldet(
            f"{pacing.Gesperrt(bis)}. Erst wenn die Pause vorbei ist (oder nach „Pause aufheben“) die Anmeldung "
            "übernehmen.")


def firefox_user_agent(profil: Path) -> str:
    """Kennung des Firefox, aus dem das Cookie stammt. Instaloader schickt dieselbe, damit Instagram die
    Sitzung nicht auf einem fremden Gerät sieht."""
    version = ""
    try:
        for zeile in (profil / "compatibility.ini").read_text(encoding="utf-8", errors="ignore").splitlines():
            if zeile.startswith("LastVersion="):
                version = zeile.split("=", 1)[1].split(".", 1)[0]
                break
    except OSError:
        pass
    if not version.isdigit():
        return ""
    return f"Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:{version}.0) Gecko/20100101 Firefox/{version}.0"
