"""Modul 2: Lokal-Finder. Accounts, Posts, Reels und Videos rund um einen Ort finden.

Ablauf: Ort → Koordinaten → Gemeinden im Umkreis (OpenStreetMap) → je Gemeinde Instagram-Orte
(TopSearch) und den Gemeinde-Hashtag → Posts → Accounts. Videos werden nur gefunden, nicht geladen.

Jeder Filter hat drei Stellungen:
- aus
- vorher:  wirkt schon beim Suchen (spart Anfragen); Ausgefiltertes wird nicht gespeichert
- nachher: alles wird gespeichert, der Filter blendet in der Anzeige nur aus
Person/Unternehmen braucht eine Profilabfrage pro Account und läuft deshalb immer zuletzt.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from .. import db, einstellungen, geo
from ..quellen import instagram
from .speicher import ohne_kontaktdaten

FILTER = {
    "zeitraum": {"titel": "Zeitraum", "standard": {"tage": 30}},
    "typ": {"titel": "Typ", "standard": {"typen": ["reel", "video", "bild", "karussell"]}},
    "max_pro_account": {"titel": "Höchstens N Posts pro Account", "standard": {"n": 3}},
    "reichweite": {"titel": "Reichweite (Likes oder Aufrufe)", "standard": {"min_likes": 0, "min_aufrufe": 0}},
    "stichworte": {"titel": "Stichworte / Ausschluss", "standard": {"enthaelt": [], "ohne": []}},
    "werbung": {"titel": "Werbung", "standard": {"zeigen": "ohne"}},          # ohne | nur
    "ring": {"titel": "Entfernungsring", "standard": {"von_km": 0, "bis_km": 60}},
    "person": {"titel": "Person oder Unternehmen", "standard": {"art": "person"}},  # person | unternehmen
}

AUSWAHL = {"reels": {"reel"}, "videos": {"video"}, "posts": {"bild", "karussell"}}


def standard_parameter(ort: str = "", radius_km: int = 20) -> dict:
    return {"ort": ort, "radius_km": radius_km, "auswahl": ["reels", "videos", "posts", "accounts"],
            "filter": {k: {"modus": "aus", **v["standard"]} for k, v in FILTER.items()}}


# ------------------------------------------------------------- Filtern ----

def _verletzte_filter(p: dict, f: dict, modus: str, zaehler: dict) -> list[str]:
    """Namen der Filter (in Stellung `modus`), die den Post ausschließen."""
    raus = []

    def an(name: str) -> bool:
        return f.get(name, {}).get("modus") == modus

    if an("zeitraum") and p.get("datum"):
        grenze = datetime.now(timezone.utc) - timedelta(days=int(f["zeitraum"]["tage"]))
        if datetime.fromisoformat(p["datum"]) < grenze:
            raus.append("zeitraum")
    if an("typ") and p.get("typ") not in set(f["typ"]["typen"]):
        raus.append("typ")
    if an("reichweite"):
        if (p.get("likes") or 0) < int(f["reichweite"]["min_likes"]):
            raus.append("reichweite")
        elif p.get("typ") in {"reel", "video"} and (p.get("aufrufe") or 0) < int(f["reichweite"]["min_aufrufe"]):
            raus.append("reichweite")
    if an("stichworte"):
        text = (p.get("caption") or "").lower()
        mit = [w.lower() for w in f["stichworte"]["enthaelt"] if w.strip()]
        ohne = [w.lower() for w in f["stichworte"]["ohne"] if w.strip()]
        if (mit and not any(w in text for w in mit)) or any(w in text for w in ohne):
            raus.append("stichworte")
    if an("werbung"):
        if (f["werbung"]["zeigen"] == "ohne") == bool(p.get("werbung")):
            raus.append("werbung")
    if an("ring") and p.get("entfernung_km") is not None:
        if not (float(f["ring"]["von_km"]) <= p["entfernung_km"] <= float(f["ring"]["bis_km"])):
            raus.append("ring")
    if an("max_pro_account"):
        n = zaehler.get(p["username"], 0)
        if n >= int(f["max_pro_account"]["n"]):
            raus.append("max_pro_account")
    return raus


def sichtbar(p: dict, parameter: dict, konto: dict | None = None) -> bool:
    """Für die Anzeige: Auswahl und Nachher-Filter anwenden."""
    typen = set().union(*(AUSWAHL[a] for a in parameter["auswahl"] if a in AUSWAHL)) or {"reel", "video", "bild",
                                                                                          "karussell"}
    if p.get("typ") and p["typ"] not in typen:
        return False
    if p.get("gefiltert"):
        return False
    f = parameter["filter"].get("person", {})
    if f.get("modus") == "nachher" and konto and konto.get("business") is not None:
        will_unternehmen = f["art"] == "unternehmen"
        if bool(konto["business"]) != will_unternehmen:
            return False
    return True


# ----------------------------------------------------------------- Lauf ----

def neuer_lauf(parameter: dict) -> int:
    ort = geo.ort_finden(parameter["ort"])
    if not ort:
        raise ValueError(f"Ort nicht gefunden: {parameter['ort']}")
    cfg = einstellungen.lade()["lokal"]
    liste = geo.gemeinden(ort["lat"], ort["lon"], int(parameter["radius_km"]), cfg["gemeindearten"])
    if not any(g["km"] < 1 for g in liste):
        liste.insert(0, {"name": ort["name"], "art": "ort", "lat": ort["lat"], "lon": ort["lon"], "km": 0.0})
    ring = parameter["filter"].get("ring", {})
    if ring.get("modus") == "vorher":                        # spart Anfragen: Gemeinden außerhalb weglassen
        liste = [g for g in liste if float(ring["von_km"]) <= g["km"] <= float(ring["bis_km"])]
    return db.ausfuehren(
        "INSERT INTO lokal_laeufe (ort, radius_km, lat, lon, parameter, gemeinden, erstellt) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (ort["name"], parameter["radius_km"], ort["lat"], ort["lon"], json.dumps(parameter, ensure_ascii=False),
         json.dumps(liste, ensure_ascii=False), db.jetzt()))


def lauf(lauf_id: int) -> tuple[str, bool]:
    """Arbeitet einen Lauf ab (fortsetzbar). Gibt (Zusammenfassung, fertig) zurück."""
    l = db.eins("SELECT * FROM lokal_laeufe WHERE id = ?", (lauf_id,))
    parameter = json.loads(l["parameter"])
    f = parameter["filter"]
    cfg = einstellungen.lade()["lokal"]
    erledigt_key = f"lokal_lauf:{lauf_id}"
    erledigt = set(json.loads(db.meta_hole(erledigt_key, "[]")))
    zaehler: dict[str, int] = {}
    for r in db.abfrage("SELECT p.username, COUNT(*) AS n FROM lokal_treffer t JOIN lokal_posts p "
                        "ON p.shortcode = t.shortcode WHERE t.lauf_id = ? GROUP BY p.username", (lauf_id,)):
        zaehler[r["username"]] = r["n"]

    nur_accounts = parameter["auswahl"] == ["accounts"]
    gefunden = 0
    leer: list[str] = []
    for g in json.loads(l["gemeinden"]):
        quellen = [f"hashtag:{geo.hashtag_fuer(g['name'])}"]
        if f"orte:{g['name']}" not in erledigt:
            try:
                orte = instagram.orte_suchen(g["name"], g["lat"], g["lon"])
            except instagram.NichtGefunden as e:
                db.log(f"Lokal-Finder: Ortssuche {g['name']} nicht gefunden ({e})", "warnung")
                orte = []
            orte = [o for o in orte if o.get("lat") is not None
                    and geo.entfernung_km(g["lat"], g["lon"], o["lat"], o["lng"]) <= 8][:cfg["max_orte_pro_gemeinde"]]
            db.cache_setze(f"lokal_orte:{lauf_id}:{g['name']}", orte)
            erledigt.add(f"orte:{g['name']}")
            db.meta_setze(erledigt_key, json.dumps(sorted(erledigt)))
        orte = db.cache_hole(f"lokal_orte:{lauf_id}:{g['name']}", 30 * db.TAG) or []
        quellen = [f"ort:{o['id']}" for o in orte] + quellen
        for q in quellen:
            if q in erledigt:
                continue
            art, kennung = q.split(":", 1)
            ort_info = next((o for o in orte if o["id"] == kennung), None) if art == "ort" else None
            grenze = cfg["max_posts_pro_ort"] if art == "ort" else cfg["max_posts_pro_hashtag"]
            try:
                it = instagram.ort_posts(kennung) if art == "ort" else instagram.hashtag_posts(kennung)
                n = _quelle_lesen(it, lauf_id, l, g, q, ort_info, f, zaehler, grenze, nur_accounts)
                gefunden += n
                if n == 0:
                    leer.append(q)
            except instagram.NichtGefunden as e:
                db.log(f"Lokal-Finder: {q} nicht gefunden ({str(e)[:120]})", "warnung")
                leer.append(q)
            erledigt.add(q)
            db.meta_setze(erledigt_key, json.dumps(sorted(erledigt)))

    if f.get("person", {}).get("modus") in {"vorher", "nachher"}:
        _profile_laden(lauf_id, f["person"])
    db.ausfuehren("UPDATE lokal_laeufe SET fertig = ? WHERE id = ?", (db.jetzt(), lauf_id))
    db.meta_setze(erledigt_key, "")
    neu = db.eins("SELECT COUNT(*) AS n FROM lokal_posts WHERE lauf_id = ?", (lauf_id,))["n"]  # erstmals gesehen
    if leer:
        db.log(f"Lokal-Finder Lauf {lauf_id}: {len(leer)} Quellen ohne Posts, z. B. {', '.join(leer[:5])}",
               "warnung" if gefunden == 0 else "info")
    if gefunden == 0:
        return ("0 Posts gelesen. Instagram hat für keinen Ort und keinen Hashtag etwas geliefert; "
                "Einzelheiten im Protokoll (Übersicht) oder mit „instapro test-lokal <Ort>“."), True
    return f"{gefunden} Posts gelesen, {neu} neu seit dem letzten Mal", True


def _quelle_lesen(it, lauf_id, l, g, quelle, ort_info, f, zaehler, grenze, nur_accounts) -> int:
    zu_alt_in_folge = 0
    gelesen = 0
    while gelesen < grenze:
        post = instagram.naechster(it)
        if post is None:
            break
        gelesen += 1
        if isinstance(post, dict):                     # Mobil-Schnittstelle: schon umgewandelt
            d = post
        else:
            with instagram.fehlerbehandlung():
                d = instagram.post_zu_dict(post)
        if d["ort"] and d["ort"].get("lat") is not None:
            km, bezug = geo.entfernung_km(l["lat"], l["lon"], d["ort"]["lat"], d["ort"]["lng"]), "ortsmarkierung"
        elif ort_info and ort_info.get("lat") is not None:
            km, bezug = geo.entfernung_km(l["lat"], l["lon"], ort_info["lat"], ort_info["lng"]), "ortsmarkierung"
        else:
            km, bezug = g["km"], "gemeinde"
        p = {**d, "username": d["autor"], "entfernung_km": km, "entfernung_bezug": bezug}
        vorher = _verletzte_filter(p, f, "vorher", zaehler)
        if "zeitraum" in vorher:
            zu_alt_in_folge += 1
            if zu_alt_in_folge >= 5:                      # angeheftete alte Posts nicht als Ende werten
                break
            continue
        zu_alt_in_folge = 0
        if vorher:
            continue
        nachher = _verletzte_filter(p, f, "nachher", zaehler)
        zaehler[p["username"]] = zaehler.get(p["username"], 0) + 1
        _speichere_post(p, lauf_id, g, quelle, ort_info, nachher, nur_accounts)
    return gelesen


def _speichere_post(p, lauf_id, g, quelle, ort_info, nachher, nur_accounts) -> None:
    jetzt = db.jetzt()
    ort = p.get("ort") or ({"id": ort_info["id"], "name": ort_info["name"], "lat": ort_info["lat"],
                            "lng": ort_info["lng"]} if ort_info else {})
    with db.transaktion() as con:
        con.execute(
            "INSERT INTO lokal_posts (shortcode, url, typ, username, owner_id, ort_name, ort_id, lat, lon, "
            "entfernung_km, entfernung_bezug, gemeinde, quelle, datum, likes, kommentare, aufrufe, caption, werbung, "
            "gefiltert, lauf_id, zuerst_gesehen, zuletzt_gesehen) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(shortcode) DO UPDATE SET likes=excluded.likes, kommentare=excluded.kommentare, "
            "aufrufe=excluded.aufrufe, gefiltert=excluded.gefiltert, zuletzt_gesehen=excluded.zuletzt_gesehen",
            (p["shortcode"], p["url"], p["typ"], p["username"], p["owner_id"], ort.get("name"), ort.get("id"),
             ort.get("lat"), ort.get("lng"), p["entfernung_km"], p["entfernung_bezug"], g["name"], quelle,
             p["datum"], p["likes"], p["kommentare"], p["aufrufe"],
             None if nur_accounts else ohne_kontaktdaten(p["caption"])[:2000], int(bool(p["werbung"])),
             ",".join(nachher), lauf_id, jetzt, jetzt))
        con.execute("INSERT OR IGNORE INTO lokal_treffer (lauf_id, shortcode) VALUES (?, ?)",
                    (lauf_id, p["shortcode"]))
        con.execute(
            "INSERT INTO lokal_accounts (username, owner_id, profil_url, zuerst_gesehen, zuletzt_gesehen) "
            "VALUES (?, ?, ?, ?, ?) ON CONFLICT(username) DO UPDATE SET zuletzt_gesehen = excluded.zuletzt_gesehen",
            (p["username"], p["owner_id"], f"https://www.instagram.com/{p['username']}/", jetzt, jetzt))


def _profile_laden(lauf_id: int, f_person: dict) -> None:
    """Person/Unternehmen: Profile der gefundenen Accounts laden (nur ungeladene, eine Anfrage je Account)."""
    namen = [r["username"] for r in db.abfrage(
        "SELECT DISTINCT a.username FROM lokal_accounts a JOIN lokal_posts p ON p.username = a.username "
        "JOIN lokal_treffer t ON t.shortcode = p.shortcode WHERE t.lauf_id = ? AND a.profil_geladen IS NULL",
        (lauf_id,))]
    will_unternehmen = f_person.get("art") == "unternehmen"
    for name in namen:
        try:
            profil_aktualisieren(name)
        except instagram.NichtGefunden:
            continue
        a = db.eins("SELECT business FROM lokal_accounts WHERE username = ?", (name,))
        if f_person["modus"] == "vorher" and bool(a["business"]) != will_unternehmen:
            db.ausfuehren("UPDATE lokal_posts SET gefiltert = TRIM(COALESCE(gefiltert, '') || ',person', ',') "
                          "WHERE username = ? AND shortcode IN (SELECT shortcode FROM lokal_treffer WHERE lauf_id = ?)",
                          (name, lauf_id))


def profil_aktualisieren(name: str) -> dict:
    p = instagram.profil(name)
    db.ausfuehren(
        "UPDATE lokal_accounts SET follower=?, kategorie=?, business=?, bio=?, externer_link=?, profil_geladen=? "
        "WHERE username=?",
        (p["follower"], p["kategorie"], int(p["business"]), ohne_kontaktdaten(p["bio"])[:1000],
         p["externer_link"], db.jetzt(), name))
    return p


def setze_account(name: str, *, status: str | None = None, notiz: str | None = None) -> None:
    if status is not None:
        db.ausfuehren("UPDATE lokal_accounts SET status = ? WHERE username = ?", (status, name))
    if notiz is not None:
        db.ausfuehren("UPDATE lokal_accounts SET notiz = ? WHERE username = ?", (ohne_kontaktdaten(notiz), name))


def aufraeumen(tage: int) -> int:
    """Löschfrist: alte Lokal-Daten ohne Status/Notiz löschen."""
    grenze = (datetime.now(timezone.utc) - timedelta(days=tage)).isoformat()
    n = db.ausfuehren("DELETE FROM lokal_posts WHERE zuletzt_gesehen < ?", (grenze,))
    db.ausfuehren("DELETE FROM lokal_treffer WHERE shortcode NOT IN (SELECT shortcode FROM lokal_posts)")
    n += db.ausfuehren("DELETE FROM lokal_accounts WHERE zuletzt_gesehen < ? AND status = 'neu' AND notiz IS NULL",
                       (grenze,))
    return n


def alles_loeschen() -> None:
    for t in ("lokal_treffer", "lokal_posts", "lokal_accounts", "lokal_laeufe"):
        db.ausfuehren(f"DELETE FROM {t}")

