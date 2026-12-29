"""Warteschlange und Hintergrund-Worker.

Aufträge kommen von der Oberfläche (eingefügte Links, Textdatei, Lokal-Suche), aus dem
Telegram-Eingang (GitHub-Issues) und von beobachteten Accounts. Der Worker arbeitet sie
nacheinander ab. Bei Instagram-Drosselung bleiben Instagram-Aufträge liegen, andere laufen weiter.
"""
from __future__ import annotations

import threading
import time
import traceback
from datetime import datetime, timedelta, timezone

from . import db, einstellungen, links, pacing
from .module import github_finder, lokal, merken, vorschlaege
from .quellen import github, ig_browser, instagram

MAX_VERSUCHE = 3


# -------------------------------------------------------------- Aufträge ----

def neu(art: str, eingabe: str, quelle: str = "pc", issue_nr: int | None = None) -> int | None:
    """Legt einen Auftrag an. Gleiche offene Aufträge werden nicht doppelt angelegt."""
    if db.eins("SELECT 1 FROM auftraege WHERE art = ? AND eingabe = ? AND status IN ('wartend', 'laeuft')",
               (art, eingabe)):
        return None
    if issue_nr is not None and db.eins("SELECT 1 FROM auftraege WHERE issue_nr = ?", (issue_nr,)):
        return None
    jetzt = db.jetzt()
    return db.ausfuehren("INSERT INTO auftraege (art, eingabe, quelle, issue_nr, erstellt, aktualisiert) "
                         "VALUES (?, ?, ?, ?, ?, ?)", (art, eingabe, quelle, issue_nr, jetzt, jetzt))


def links_einreihen(text: str, quelle: str = "pc", issue_nr: int | None = None) -> int:
    """Alle Links aus einem Text als Aufträge anlegen. Gibt die Zahl neuer Aufträge zurück."""
    n = 0
    eingaben = links.eingaben_aus_text(text)
    for i, url in enumerate(eingaben):
        z = links.erkenne(url)
        if not z:
            continue
        art = "account" if z.art == "account" else "link"
        if neu(art, z.url, quelle, issue_nr if i == 0 else None):
            n += 1
    return n


def _ist_instagram(a: dict) -> bool:
    if a["art"] == "lokal":
        return True
    z = links.erkenne(a["eingabe"])
    return bool(z and z.plattform == "instagram")


def _braucht_konto(a: dict) -> bool:
    if a["art"] == "lokal":
        return einstellungen.lade()["lokal"].get("quelle", "instagrapi") != "hikerapi"
    z = links.erkenne(a["eingabe"])
    return bool(z and z.plattform == "instagram" and z.art == "account")


def naechster_auftrag() -> dict | None:
    offen = db.abfrage("SELECT * FROM auftraege WHERE status = 'wartend' ORDER BY "
                       "CASE art WHEN 'link' THEN 0 WHEN 'account' THEN 1 ELSE 2 END, aktualisiert, id")
    gesperrt = pacing.gesperrt_bis() is not None
    angemeldet = instagram.session_vorhanden()
    ohne_konto = ig_browser.aktiv()
    browser_frei = ohne_konto and ig_browser.gesperrt_bis() is None
    for a in offen:
        if ohne_konto and _braucht_konto(a):
            continue                       # ganze Accounts und Lokalsuchen über Instagram bleiben liegen
        if ohne_konto and a["art"] == "link" and _ist_instagram(a):
            if gesperrt or not browser_frei:
                continue
            return a
        if gesperrt and _ist_instagram(a):
            continue
        if not angemeldet and a["art"] != "lokal" and _ist_instagram(a):
            continue                       # wartet auf die Anmeldung und läuft danach von selbst weiter
        return a
    return None


_UNVOLLSTAENDIG = ("FROM auftraege AS a WHERE a.art = 'link' AND a.status = 'fertig' AND a.ergebnis LIKE ? "
                   "AND NOT EXISTS (SELECT 1 FROM auftraege AS b WHERE b.art = 'link' AND b.eingabe = a.eingabe "
                   "AND b.id > a.id)")


def unvollstaendige() -> int:
    """Zahl der Beiträge, von denen ohne Anmeldung nur die Beschreibung gelesen wurde (seitdem nicht neu geteilt)."""
    return db.eins(f"SELECT COUNT(*) AS n {_UNVOLLSTAENDIG}", (f"%{github_finder.NUR_BESCHREIBUNG}%",))["n"]


def unvollstaendige_nachholen() -> int:
    """Reiht diese Beiträge wieder ein. Sperren, Pausen und Tagesobergrenze gelten wie immer."""
    ids = [r["id"] for r in db.abfrage(f"SELECT a.id {_UNVOLLSTAENDIG}", (f"%{github_finder.NUR_BESCHREIBUNG}%",))]
    for i in ids:
        _setze(i, status="wartend", versuche=0, ergebnis=None, fehler=None)
    return len(ids)


def _setze(a_id: int, **felder) -> None:
    felder["aktualisiert"] = db.jetzt()
    db.ausfuehren(f"UPDATE auftraege SET {', '.join(f'{k} = ?' for k in felder)} WHERE id = ?",
                  (*felder.values(), a_id))


def bearbeite(a: dict) -> None:
    _setze(a["id"], status="laeuft", versuche=a["versuche"] + 1)
    try:
        ergebnis, fertig = _ausfuehren(a)
    except pacing.Gesperrt as e:
        _setze(a["id"], status="wartend", fehler=str(e), versuche=a["versuche"])
        return
    except pacing.Angehalten:
        jetzt = db.eins("SELECT status FROM auftraege WHERE id = ?", (a["id"],))
        if jetzt and jetzt["status"] != "abgebrochen":           # fortsetzbar: später an derselben Stelle weiter
            _setze(a["id"], status="wartend", versuche=a["versuche"], fehler="angehalten")
        return
    except instagram.NichtAngemeldet as e:
        _setze(a["id"], status="wartend", fehler=str(e), versuche=a["versuche"])
        db.log(str(e), "warnung")
        raise
    except instagram.NichtGefunden as e:                 # gelöscht oder privat: nicht noch einmal fragen
        db.log(f"Auftrag {a['id']}: {e}", "warnung")
        _setze(a["id"], status="fehler", fehler=str(e)[:500])
        _eingang_abschliessen(a, f"Fehler: {e}")
        return
    except Exception as e:  # noqa: BLE001
        db.log(f"Auftrag {a['id']} fehlgeschlagen: {e}\n{traceback.format_exc(limit=3)}", "fehler")
        status = "fehler" if a["versuche"] + 1 >= MAX_VERSUCHE else "wartend"
        _setze(a["id"], status=status, fehler=str(e)[:500])
        if status == "fehler":
            _eingang_abschliessen(a, f"Fehler: {e}")
        return
    if fertig:
        _setze(a["id"], status="fertig", ergebnis=ergebnis, fehler=None)
        _eingang_abschliessen(a, ergebnis)
    else:                                                # fortsetzbar: hinten anstellen
        _setze(a["id"], status="wartend", ergebnis=ergebnis, versuche=0)


def _ausfuehren(a: dict) -> tuple[str, bool]:
    if a["art"] == "lokal":
        return lokal.lauf(int(a["eingabe"]))
    z = links.erkenne(a["eingabe"])
    if z is None:
        raise ValueError("kein Link")
    if z.plattform in {"tiktok", "youtube", "web"} and links.ist_kurz(z.url):
        from .quellen import web
        z = links.erkenne(web.aufloesen(z.url)) or z
    if a["art"] == "account":
        if z.plattform == "instagram":
            erg, fertig = github_finder.instagram_account(z.kennung)
        else:
            erg, fertig = github_finder.video_account(z)
        return erg.kurz() + _repo_liste(erg.repos), fertig
    if z.plattform == "instagram":
        lesen = github_finder.instagram_ohne_konto if ig_browser.aktiv() else github_finder.instagram_beitrag
        erg = lesen(z.kennung, quelle_url=z.url)
    elif z.plattform in {"tiktok", "youtube"}:
        erg = github_finder.video_beitrag(z)
    elif z.plattform == "github":
        erg = merken.github_link(z, a["quelle"])
    else:
        erg = merken.webseite(z)
    return erg.kurz() + _repo_liste(erg.repos), True


def _repo_liste(repos: list[str]) -> str:
    return ("\n" + "\n".join(f"https://github.com/{r}" for r in repos[:30])) if repos else ""


def _eingang_abschliessen(a: dict, notiz: str) -> None:
    if not a.get("issue_nr"):
        return
    repo = einstellungen.lade()["eingang"]["repo"]
    if not repo:
        return
    try:                                   # Notiz nennt nur Repos, keine Influencer-Daten
        github.eingang_schliessen(repo, a["issue_nr"], "Erledigt von Instapro.\n" + notiz if "github.com" in notiz
                                  else "Erledigt von Instapro.")
    except Exception as e:  # noqa: BLE001
        db.log(f"Eingang-Issue {a['issue_nr']} nicht geschlossen: {e}", "warnung")


# ------------------------------------------------------- Eingang/Zeitplan ----

def _eingang_aus_issues(repo: str) -> int:
    from . import telegram_direkt as tgd
    n, schon = 0, tgd.gesehen()
    for issue in github.eingang_issues(repo):
        text = f"{issue['titel']}\n{issue['text']}"
        ids = tgd.ids_aus(issue["text"])
        if ids and all(i in schon for i in ids):
            github.eingang_schliessen(repo, issue["nr"], "Schon direkt vom PC übernommen.")
            continue
        if not links.eingaben_aus_text(text):
            github.eingang_schliessen(repo, issue["nr"], "Kein Link gefunden.")
            continue
        n += links_einreihen(text, "telegram", issue["nr"])
        tgd.merke_gesehen(ids)
    return n


def eingang_abholen() -> int:
    """Holt geteilte Links: aus dem Eingangs-Repo (Issues der Telegram-Action) und, wenn die Action
    nicht läuft, direkt vom Telegram-Bot (Ausweichweg)."""
    from . import telegram_direkt as tgd
    repo = einstellungen.lade()["eingang"]["repo"]
    n = 0
    if repo:
        try:
            n += _eingang_aus_issues(repo)
        except Exception as e:  # noqa: BLE001 - GitHub gestört oder Token abgelaufen: der Bot geht trotzdem
            if not tgd.aktiv():
                raise
            db.log(f"Eingangs-Repo nicht lesbar: {e}", "warnung")
    ausweichen = not repo
    if repo:
        try:
            vorher = (tgd.letzter_zustand() or {}).get("meldung", "")
            z = tgd.action_pruefen(repo)
            if z["meldung"] and z["meldung"] != vorher:
                db.log(z["meldung"], "warnung")
            ausweichen = not z["ok"]
        except Exception as e:  # noqa: BLE001
            db.log(f"Zustand der Telegram-Action nicht prüfbar: {e}", "warnung")
            ausweichen = True
    if ausweichen and tgd.aktiv():
        try:
            d = tgd.abholen(lambda t: links_einreihen(t, "telegram"))
            n += d
            db.meta_setze("telegram_direkt_zuletzt", db.jetzt())
            if d:
                db.log(f"{d} Links direkt vom Telegram-Bot geholt (Ausweichweg)")
        except Exception as e:  # noqa: BLE001
            db.log(f"Direktabruf vom Telegram-Bot fehlgeschlagen: {e}", "warnung")
    db.meta_setze("eingang_zuletzt", db.jetzt())
    if n:
        db.log(f"{n} neue Links aus dem Eingang")
    return n


def beobachtete_einreihen() -> int:
    """Täglicher Lauf: alle aktiven beobachteten Accounts einmal einreihen."""
    n = 0
    for b in db.abfrage("SELECT * FROM beobachtet WHERE aktiv = 1"):
        url = {"instagram": f"https://www.instagram.com/{b['name']}/",
               "tiktok": f"https://www.tiktok.com/@{b['name']}",
               "youtube": f"https://www.youtube.com/{b['name']}"}.get(b["plattform"])
        if url and neu("account", url, "beobachtet"):
            n += 1
    db.meta_setze("beobachtet_zuletzt", db.jetzt())
    return n


def _faellig(schluessel: str, minuten: float) -> bool:
    w = db.meta_hole(schluessel)
    return not w or datetime.fromisoformat(w) < datetime.now(timezone.utc) - timedelta(minutes=minuten)


def zeitplan() -> None:
    cfg = einstellungen.lade()
    from . import telegram_direkt
    if (cfg["eingang"]["repo"] or telegram_direkt.aktiv()) and _faellig("eingang_zuletzt", float(cfg["eingang"]["abruf_minuten"])):
        try:
            eingang_abholen()
        except Exception as e:  # noqa: BLE001
            db.log(f"Eingang nicht abrufbar: {e}", "warnung")
            db.meta_setze("eingang_zuletzt", db.jetzt())
    if _faellig("beobachtet_zuletzt", 24 * 60):
        beobachtete_einreihen()
    if cfg["auswertung"]["automatisch"] and _faellig("auswertung_zuletzt", 60):
        from .module import auswerten
        db.meta_setze("auswertung_zuletzt", db.jetzt())
        if auswerten.ki_bereit() and auswerten.offen(1):
            n, fehler = auswerten.offene_auswerten()
            db.log(f"Gemerkt: {n} Inhalte mit Claude ausgewertet" + (f", {len(fehler)} Fehler" if fehler else ""))
    if _faellig("vorschlaege_zuletzt", 15) and vorschlaege.offen(1):
        db.meta_setze("vorschlaege_zuletzt", db.jetzt())
        vorschlaege.suchen(10)
    if _faellig("aufraeumen_zuletzt", 24 * 60):
        lokal.aufraeumen(int(cfg["datenschutz"]["loeschen_nach_tagen"]))
        from . import sicherung
        sicherung.sichern()
        from . import export
        export.landkarte_datei()
        db.meta_setze("aufraeumen_zuletzt", db.jetzt())


# ------------------------------------------------------------------ Lauf ----

class Worker(threading.Thread):
    """Läuft im Hintergrund der Oberfläche oder allein (`instapro worker`)."""

    def __init__(self) -> None:
        super().__init__(daemon=True, name="instapro-worker")
        self.halt = threading.Event()
        self.pause = threading.Event()
        self.pause_grund = ""              # leer = der Nutzer hat „Anhalten“ gedrückt
        self.aktuell: dict | None = None

    def run(self) -> None:
        # Aufträge, die beim letzten Beenden mitten im Lauf waren, wieder freigeben
        db.ausfuehren("UPDATE auftraege SET status = 'wartend' WHERE status = 'laeuft'")
        while not self.halt.is_set():
            db.meta_setze("worker_herzschlag", db.jetzt())
            try:
                if not self.pause.is_set():
                    zeitplan()
                    a = naechster_auftrag()
                    if a:
                        self.aktuell = a
                        try:
                            bearbeite(a)
                        except instagram.NichtAngemeldet as e:
                            self.pause_grund = str(e)
                            self.pause.set()       # erst nach Anmeldung weiter
                        finally:
                            self.aktuell = None
                            if not self.pause.is_set():
                                pacing.anhalten.clear()   # „Suche abbrechen“ gilt nur für den einen Auftrag
                        continue
            except Exception as e:  # noqa: BLE001
                db.log(f"Worker-Fehler: {e}", "fehler")
            self.halt.wait(5)

    def stop(self) -> None:
        self.halt.set()


def anderer_worker_aktiv() -> bool:
    """True, wenn gerade die Oberfläche mit ihrem Worker läuft (Herzschlag jünger als 2 Minuten)."""
    return not _faellig("worker_herzschlag", 2)


def einmal(bis_leer: bool = True, max_auftraege: int = 1000, max_minuten: float = 120) -> int:
    """Ohne Thread: Zeitplan und Aufträge abarbeiten (für die geplante Windows-Aufgabe)."""
    if anderer_worker_aktiv():
        db.log("Die Oberfläche arbeitet schon, geplanter Lauf übersprungen.")
        return 0
    import time as _t
    ende = _t.monotonic() + max_minuten * 60
    zeitplan()
    n = 0
    while n < max_auftraege and _t.monotonic() < ende:
        db.meta_setze("worker_herzschlag", db.jetzt())
        a = naechster_auftrag()
        if not a:
            break
        try:
            bearbeite(a)
        except instagram.NichtAngemeldet:
            break
        n += 1
        if not bis_leer:
            break
    return n


def status() -> dict:
    zahlen = {r["status"]: r["n"] for r in db.abfrage("SELECT status, COUNT(*) AS n FROM auftraege GROUP BY status")}
    bis = pacing.gesperrt_bis()
    return {"auftraege": zahlen, "gesperrt_bis": bis.isoformat() if bis else None,
            "eingang_zuletzt": db.meta_hole("eingang_zuletzt")}


def anhalten(an: bool) -> None:
    """Pause an/aus. Ein laufender Auftrag hört an der nächsten Anfrage auf und macht später weiter."""
    if an:
        pacing.anhalten.set()
    else:
        pacing.anhalten.clear()


def lokal_abbrechen(lauf_id: int) -> None:
    """Bricht eine Lokal-Suche ab: Auftrag 'abgebrochen', Lauf beendet, Treffer bleiben."""
    laeuft = db.eins("SELECT 1 FROM auftraege WHERE art = 'lokal' AND eingabe = ? AND status = 'laeuft'",
                     (str(lauf_id),))
    db.ausfuehren("UPDATE auftraege SET status = 'abgebrochen', aktualisiert = ? WHERE art = 'lokal' AND eingabe = ? "
                  "AND status IN ('wartend', 'laeuft')", (db.jetzt(), str(lauf_id)))
    db.ausfuehren("UPDATE lokal_laeufe SET fertig = COALESCE(fertig, ?) WHERE id = ?", (db.jetzt(), lauf_id))
    db.meta_setze(f"lokal_lauf:{lauf_id}", "")
    if laeuft:
        pacing.anhalten.set()          # der Worker hört an der nächsten Anfrage auf und gibt das Zeichen wieder frei


def lokal_starten(parameter: dict) -> int:
    lauf_id = lokal.neuer_lauf(parameter)
    neu("lokal", str(lauf_id), "pc")
    return lauf_id

