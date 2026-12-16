"""Ausweichweg für den Telegram-Eingang und Zustand der GitHub Action.

Normalweg: Die Action im Eingangs-Repo holt alle 3 Stunden die Links vom Bot und legt Issues an.
Startet GitHub die Action nicht (z. B. wegen Abrechnung oder Ausgabenlimit) oder läuft sie zu lange
nicht, holt der PC die Links selbst vom Bot. Dafür liegt das Bot-Token zusätzlich in der
Windows-Anmeldeinformationsverwaltung. Der Bot antwortet nie; nur Nachrichten aus der eigenen
Chat-ID werden übernommen. Telegram hebt Nachrichten 24 Stunden auf.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone

import requests

from . import db, einstellungen, geheim
from .quellen import github

BOT = "telegram_bot"
BILLING_URL = "https://github.com/settings/billing"
MAX_ALTER_H = 4            # Action läuft alle 3 h; älter als 4 h heißt: sie läuft nicht
_TG_RE = re.compile(r"tg:(\d+)")
_ABRECHNUNG = ("payments have failed", "spending limit", "billing")


# ---------------------------------------------------------------- Zustand ----

def _jetzt() -> datetime:
    return datetime.now(timezone.utc)


def _zeit(s: str) -> datetime | None:
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None


def _grund_nicht_gestartet(repo: str, lauf_id: int) -> str:
    """Liest, warum GitHub einen Lauf nicht gestartet hat (Anmerkung am Job)."""
    r = github.anfrage("GET", f"/repos/{repo}/actions/runs/{lauf_id}/jobs")
    if r.status_code != 200:
        return ""
    for job in r.json().get("jobs", []):
        if job.get("conclusion") != "failure":
            continue
        a = github.anfrage("GET", f"/repos/{repo}/check-runs/{job['id']}/annotations")
        if a.status_code == 200:
            texte = " ".join(x.get("message") or "" for x in a.json())
            if texte:
                return texte
        if not job.get("steps"):                       # Job ohne einen einzigen Schritt: nie gestartet
            return "Job wurde nicht gestartet"
    return ""


def action_pruefen(repo: str) -> dict:
    """Zustand der Telegram-Action. Ergebnis wird in meta `action_zustand` gemerkt.

    Felder: ok (bool), abrechnung (bool), meldung (str), zuletzt (ISO-Zeit des letzten Laufs).
    """
    z = {"ok": True, "abrechnung": False, "meldung": "", "zuletzt": "", "geprueft": _jetzt().isoformat()}
    r = github.anfrage("GET", f"/repos/{repo}/actions/workflows/telegram-eingang.yml/runs",
                       params={"per_page": 5})
    if r.status_code != 200:
        z.update(ok=False, meldung=f"Action-Läufe nicht lesbar ({r.status_code}). Token braucht „Actions: Lesen“.")
    else:
        laeufe = r.json().get("workflow_runs") or []
        fertig = [l for l in laeufe if l.get("status") == "completed"]
        if not laeufe:
            z.update(ok=False, meldung="Die Telegram-Action ist noch nie gelaufen.")
        else:
            z["zuletzt"] = laeufe[0].get("created_at") or ""
            letzter = fertig[0] if fertig else None
            if letzter and letzter.get("conclusion") not in ("success", "skipped"):
                grund = _grund_nicht_gestartet(repo, letzter["id"])
                if any(w in grund.lower() for w in _ABRECHNUNG):
                    z.update(ok=False, abrechnung=True,
                             meldung="GitHub startet die Telegram-Action nicht: Eine Zahlung ist fehlgeschlagen "
                                     "oder das Ausgabenlimit reicht nicht. Bitte unter "
                                     f"{BILLING_URL} prüfen.")
                elif grund:
                    z.update(ok=False, meldung=f"Telegram-Action fehlgeschlagen: {grund[:300]}")
                else:
                    z.update(ok=False, meldung="Der letzte Lauf der Telegram-Action ist fehlgeschlagen.")
            alt = _zeit(z["zuletzt"])
            if z["ok"] and alt and alt < _jetzt() - timedelta(hours=MAX_ALTER_H):
                z.update(ok=False, meldung=f"Die Telegram-Action ist seit über {MAX_ALTER_H} Stunden nicht gelaufen.")
    db.meta_setze("action_zustand", json.dumps(z, ensure_ascii=False))
    return z


def letzter_zustand() -> dict | None:
    w = db.meta_hole("action_zustand")
    try:
        return json.loads(w) if w else None
    except ValueError:
        return None


# ------------------------------------------------------------ Direktabruf ----

def aktiv() -> bool:
    return bool(geheim.hole(BOT) and str(einstellungen.lade()["eingang"].get("chat_id") or "").strip())


def gesehen() -> set[str]:
    return set(filter(None, db.meta_hole("tg_gesehen").split(",")))


def merke_gesehen(ids) -> None:
    alle = sorted(gesehen() | {str(i) for i in ids}, key=int)[-1000:]
    db.meta_setze("tg_gesehen", ",".join(alle))


def ids_aus(text: str) -> list[str]:
    return _TG_RE.findall(text or "")


def _links_aus(n: dict) -> tuple[str, list[str]]:
    text = n.get("text") or n.get("caption") or ""
    funde = re.findall(r"https?://[^\s<>\"']+", text)
    for e in (n.get("entities") or []) + (n.get("caption_entities") or []):
        if e.get("type") == "text_link" and e.get("url"):
            funde.append(e["url"])
    return text, list(dict.fromkeys(u.rstrip(".,;:!?)") for u in funde))


def abholen(einreihen) -> int:
    """Holt neue Nachrichten direkt vom Bot und reiht die Links ein. Gibt die Zahl neuer Aufträge zurück.

    `einreihen(text) -> int` legt die Aufträge an (worker.links_einreihen). Erst danach wird bei
    Telegram bestätigt, damit bei einem Fehler nichts verloren geht.
    """
    token = geheim.hole(BOT)
    chat = str(einstellungen.lade()["eingang"].get("chat_id") or "").strip()
    if not token or not chat:
        return 0
    tg = f"https://api.telegram.org/bot{token}"
    try:
        r = requests.get(f"{tg}/getUpdates", params={"timeout": 0,
                                                     "allowed_updates": '["message","channel_post"]'}, timeout=30)
    except requests.RequestException as e:
        raise RuntimeError(geheim.schwaerze(f"Telegram nicht erreichbar: {e}")) from None
    if r.status_code == 409:
        raise RuntimeError("Beim Bot ist ein Webhook gesetzt; direkter Abruf nicht möglich.")
    if r.status_code != 200:
        raise RuntimeError(f"Telegram antwortet mit {r.status_code} (Bot-Token prüfen)")
    liste = r.json().get("result") or []
    if not liste:
        return 0
    schon = gesehen()
    n, neu_gesehen = 0, []
    for u in liste:
        msg = u.get("message") or u.get("channel_post") or {}
        if str((msg.get("chat") or {}).get("id")) != chat:
            continue
        uid = str(u["update_id"])
        if uid in schon:
            continue
        text, urls = _links_aus(msg)
        if urls:
            n += einreihen("\n".join(urls) + "\n\n" + text[:3000])
        neu_gesehen.append(uid)
    merke_gesehen(neu_gesehen)
    try:                                   # bestätigen: Telegram löscht alles bis einschließlich dieser ID
        requests.get(f"{tg}/getUpdates", params={"timeout": 0, "offset": liste[-1]["update_id"] + 1}, timeout=30)
    except requests.RequestException:
        pass                               # beim nächsten Mal erneut; Doppelte verhindert tg_gesehen
    return n
