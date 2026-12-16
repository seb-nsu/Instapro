"""Modul 2: Lokal-Finder. Accounts, Posts, Reels und Videos rund um einen Ort finden.

Ablauf: Ort → Koordinaten → Gemeinden im Umkreis (OpenStreetMap) → je Gemeinde Kandidaten aus der
Websuche (Spürnase, site:instagram.com, ohne Login) und der Instagram-Kontosuche → jedes Profil einzeln
prüfen (Bio, Follower, Person/Firma, Ort in Name oder Bio) → auf Wunsch die neuesten Posts dieser Accounts.
Videos werden nur gefunden, nicht geladen.

Instaloader bekommt für Orte und Hashtags seit Ende 2026 nur 404 (Test 16.12.2026). Quelle (Einstellung
`lokal.quelle`):
- „instagrapi“ (Standard): Mobil-App-Schnittstelle mit der Sitzung des Zweit-Accounts, kostenlos, mit Pausen.
- „hikerapi“: bezahlter Dienst, Zweit-Account bleibt unberührt.
- „web“: nur Websuche und Kontosuche, dann Profilprüfung.
Bei instagrapi und HikerAPI: je Gemeinde Instagram-Orte bei den Koordinaten, deren neueste Posts, der
Gemeinde-Hashtag und die Kontosuche; die Autoren werden Accounts mit Ortsbezug „Post: <Ort>“.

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
from ..quellen import hiker, igapi, instagram, web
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


def _norm(text: str) -> str:
    text = (text or "").lower()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        text = text.replace(a, b)
    return "".join(ch if ch.isalnum() else " " for ch in text)


def ortsbezug(username: str, voller_name: str, bio: str, gemeinden: list[dict], stadt: str = "") -> dict | None:
    """Nennt der Account eine Gemeinde aus dem Umkreis in Geschäftsadresse, Name oder Bio? Nächste gewinnt."""
    teile = {"Adresse": _norm(stadt), "Name": _norm(f"{username} {voller_name}"), "Bio": _norm(bio)}
    kompakt = {k: v.replace(" ", "") for k, v in teile.items()}
    beste = None
    for g in gemeinden:
        n = _norm(g["name"]).strip()
        if len(n) < 3:
            continue
        for wo in ("Adresse", "Name", "Bio"):
            treffer = f" {n} " in f" {teile[wo]} " or (len(n) >= 6 and n.replace(" ", "") in kompakt[wo])
            if treffer and (beste is None or g["km"] < beste["km"]):
                beste = {"gemeinde": g["name"], "km": g["km"], "text": f"{wo}: {g['name']}"}
                break
    return beste


def _kandidat(lauf_id: int, name: str, g: dict, quelle: str, owner_id: str = "", privat: bool | None = None):
    jetzt = db.jetzt()
    with db.transaktion() as con:
        con.execute(
            "INSERT INTO lokal_accounts (username, owner_id, profil_url, zuerst_gesehen, zuletzt_gesehen) "
            "VALUES (?, ?, ?, ?, ?) ON CONFLICT(username) DO UPDATE SET zuletzt_gesehen = excluded.zuletzt_gesehen",
            (name, owner_id or None, f"https://www.instagram.com/{name}/", jetzt, jetzt))
        alt = con.execute("SELECT quelle FROM lokal_konto_treffer WHERE lauf_id = ? AND username = ?",
                          (lauf_id, name)).fetchone()
        if alt is None:
            con.execute("INSERT INTO lokal_konto_treffer (lauf_id, username, gemeinde, km, quelle, privat) "
                        "VALUES (?, ?, ?, ?, ?, ?)",
                        (lauf_id, name, g["name"], g["km"], quelle, None if privat is None else int(privat)))
        elif quelle not in (alt[0] or "").split(","):
            con.execute("UPDATE lokal_konto_treffer SET quelle = ? WHERE lauf_id = ? AND username = ?",
                        (f"{alt[0]},{quelle}", lauf_id, name))


def lauf(lauf_id: int) -> tuple[str, bool]:
    """Arbeitet einen Lauf ab (fortsetzbar). Gibt (Zusammenfassung, fertig) zurück."""
    l = db.eins("SELECT * FROM lokal_laeufe WHERE id = ?", (lauf_id,))
    parameter = json.loads(l["parameter"])
    f = parameter["filter"]
    cfg = einstellungen.lade()["lokal"]
    erledigt_key = f"lokal_lauf:{lauf_id}"
    erledigt = set(json.loads(db.meta_hole(erledigt_key, "") or "[]"))
    gemeinden = json.loads(l["gemeinden"])

    def fertig(schritt: str) -> None:
        erledigt.add(schritt)
        db.meta_setze(erledigt_key, json.dumps(sorted(erledigt)))

    quelle = quelle_waehlen(cfg)
    mit_hiker = quelle is not None
    if quelle is hiker:
        hiker.budget_setzen(int(cfg["hiker_max_anfragen"]))
    elif quelle is igapi:
        igapi.budget_setzen(int(cfg["ig_max_anfragen"]))
    if quelle is not None:
        try:
            _hiker_sammeln(lauf_id, l, f, cfg, gemeinden, erledigt, fertig, quelle)
        except (hiker.HikerFehler, igapi.Abbruch) as e:
            db.log(f"Lokal-Finder Lauf {lauf_id}: {e}", "warnung")
            db.ausfuehren("UPDATE lokal_laeufe SET fertig = ? WHERE id = ?", (db.jetzt(), lauf_id))
            db.meta_setze(erledigt_key, "")
            return f"Abgebrochen: {e} Bisherige Treffer bleiben gespeichert.", True

    # 1) Kandidaten sammeln: Websuche (ohne Instagram) und Instagram-Kontosuche (eine Anfrage je Gemeinde)
    for g in ([] if mit_hiker else gemeinden):
        if f"web:{g['name']}" not in erledigt:
            for vorlage in cfg["web_suchbegriffe"]:
                for name in web.instagram_profile_suchen(vorlage.format(gemeinde=g["name"])):
                    _kandidat(lauf_id, name, g, "web")
            fertig(f"web:{g['name']}")
        if f"konten:{g['name']}" not in erledigt:
            try:
                for k in instagram.konten_suchen(g["name"]):
                    _kandidat(lauf_id, k["username"], g, "kontosuche", k["owner_id"], k["privat"])
            except instagram.NichtGefunden as e:
                db.log(f"Lokal-Finder: Kontosuche {g['name']} nicht möglich ({str(e)[:120]})", "warnung")
            fertig(f"konten:{g['name']}")

    # 2) Profile prüfen (eine Anfrage je Account, höchstens max_profile_pro_lauf)
    budget = int(cfg["max_profile_pro_lauf"])
    frisch = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
    kandidaten = db.abfrage(
        "SELECT t.username, t.quelle, a.profil_geladen FROM lokal_konto_treffer t "
        "JOIN lokal_accounts a ON a.username = t.username WHERE t.lauf_id = ? "
        "ORDER BY (t.quelle LIKE '%,%') DESC, t.km, t.username", (lauf_id,))
    geprueft = 0
    for k in kandidaten:
        if f"profil:{k['username']}" in erledigt:
            continue
        if not (k["profil_geladen"] and k["profil_geladen"] >= frisch):
            if geprueft >= budget:
                continue
            try:
                profil_aktualisieren(k["username"], quelle.profil if quelle else None)
            except (instagram.NichtGefunden, hiker.NichtGefunden, igapi.NichtGefunden):
                fertig(f"profil:{k['username']}")
                continue
            except (hiker.HikerFehler, igapi.Abbruch) as e:
                db.log(f"Lokal-Finder Lauf {lauf_id}: Profilprüfung abgebrochen ({e})", "warnung")
                break
            geprueft += 1
        a = db.eins("SELECT * FROM lokal_accounts WHERE username = ?", (k["username"],))
        bezug = ortsbezug(a["username"], a["voller_name"] or "", a["bio"] or "", gemeinden, a["stadt"] or "")
        if bezug:
            db.ausfuehren("UPDATE lokal_konto_treffer SET ortsbezug = CASE WHEN ortsbezug LIKE 'Post:%' "
                          "THEN ortsbezug || ' · ' || ? ELSE ? END, gemeinde = COALESCE(gemeinde, ?), "
                          "km = MIN(COALESCE(km, ?), ?) WHERE lauf_id = ? AND username = ?",
                          (bezug["text"], bezug["text"], bezug["gemeinde"], bezug["km"], bezug["km"], lauf_id,
                           k["username"]))
        if a["privat"] is not None:
            db.ausfuehren("UPDATE lokal_konto_treffer SET privat = ? WHERE lauf_id = ? AND username = ?",
                          (a["privat"], lauf_id, k["username"]))
        fertig(f"profil:{k['username']}")

    # 3) Neueste Posts der passenden Accounts (nur wenn Reels/Videos/Posts gewählt)
    gelesen = 0
    if not mit_hiker and any(a in AUSWAHL for a in parameter["auswahl"]):
        n_pro = int(f.get("max_pro_account", {}).get("n", 3)) if f.get("max_pro_account", {}).get("modus") != "aus" \
            else 3
        zaehler: dict[str, int] = {}
        for t in db.abfrage("SELECT t.*, a.business, a.bio FROM lokal_konto_treffer t JOIN lokal_accounts a "
                            "ON a.username = t.username WHERE t.lauf_id = ? AND t.ortsbezug IS NOT NULL "
                            "AND COALESCE(t.privat, 0) = 0 ORDER BY t.km", (lauf_id,)):
            if f"posts:{t['username']}" in erledigt:
                continue
            if konto_verletzt(t, f, "vorher"):
                fertig(f"posts:{t['username']}")
                continue
            try:
                it, _ = instagram.profil_posts(t["username"])
                g = {"name": t["gemeinde"], "km": t["km"]}
                gelesen += _quelle_lesen(it, lauf_id, l, g, f"profil:{t['username']}", None, f, zaehler, n_pro,
                                         False, km_fest=t["km"])
            except instagram.NichtGefunden:
                pass
            fertig(f"posts:{t['username']}")

    db.ausfuehren("UPDATE lokal_laeufe SET fertig = ? WHERE id = ?", (db.jetzt(), lauf_id))
    db.meta_setze(erledigt_key, "")
    gesamt = db.eins("SELECT COUNT(*) n, SUM(ortsbezug IS NOT NULL) m FROM lokal_konto_treffer WHERE lauf_id = ?",
                     (lauf_id,))
    posts_n = db.eins("SELECT COUNT(*) n FROM lokal_treffer WHERE lauf_id = ?", (lauf_id,))["n"]
    text = (f"{gesamt['n']} Accounts gefunden, {gesamt['m'] or 0} mit Ortsbezug, {geprueft} Profile geprüft"
            + (f", {posts_n} Posts" if posts_n else ""))
    if gelesen:
        text += f", {gelesen} Posts gelesen"
    if not gesamt["n"]:
        text = "Keine Accounts gefunden. Einzelheiten im Protokoll (Übersicht) oder mit „instapro test-lokal <Ort>“."
    return text, True


def quelle_waehlen(cfg: dict):
    """instagrapi- oder HikerAPI-Modul für Orte und Hashtags, oder None (nur Websuche und Kontosuche)."""
    wahl = cfg.get("quelle", "instagrapi")
    if wahl == "hikerapi" and hiker.aktiv():
        return hiker
    if wahl == "instagrapi" and igapi.aktiv():
        return igapi
    return None


def _hiker_sammeln(lauf_id, l, f, cfg, gemeinden, erledigt, fertig, quelle=hiker) -> None:
    """Je Gemeinde Orte bei den Koordinaten, deren neueste Posts, Gemeinde-Hashtag, Kontosuche
    (über instagrapi oder HikerAPI, beide mit derselben Schnittstelle)."""
    zaehler: dict[str, int] = {}
    for r in db.abfrage("SELECT p.username, COUNT(*) AS n FROM lokal_treffer t JOIN lokal_posts p "
                        "ON p.shortcode = t.shortcode WHERE t.lauf_id = ? GROUP BY p.username", (lauf_id,)):
        zaehler[r["username"]] = r["n"]
    for g in gemeinden:
        schluessel = f"lokal_orte:{lauf_id}:{g['name']}"
        if f"orte:{g['name']}" not in erledigt:
            orte = [o for o in quelle.orte(g["lat"], g["lon"]) if o.get("lat") is not None
                    and geo.entfernung_km(g["lat"], g["lon"], o["lat"], o["lng"]) <= 8]
            db.cache_setze(schluessel, orte[:int(cfg["max_orte_pro_gemeinde"])])
            fertig(f"orte:{g['name']}")
        orte = db.cache_hole(schluessel, 30 * db.TAG) or []
        quellen = [f"ort:{o['id']}" for o in orte] + [f"hashtag:{geo.hashtag_fuer(g['name'])}"]
        for q in quellen:
            if q in erledigt:
                continue
            art, kennung = q.split(":", 1)
            ort_info = next((o for o in orte if o["id"] == kennung), None) if art == "ort" else None
            grenze = int(cfg["max_posts_pro_ort"] if art == "ort" else cfg["max_posts_pro_hashtag"])
            try:
                it = quelle.ort_posts(kennung) if art == "ort" else quelle.hashtag_posts(kennung)
                _quelle_lesen(it, lauf_id, l, g, q, ort_info, f, zaehler, grenze, False,
                              naechster=lambda i: next(i, None))
            except (hiker.NichtGefunden, igapi.NichtGefunden):
                db.log(f"Lokal-Finder: {q} nicht gefunden", "warnung")
            fertig(q)
        # Autoren der Posts werden Account-Kandidaten mit Ortsbezug aus dem Post
        for p in db.abfrage("SELECT p.username, p.owner_id, MIN(p.entfernung_km) km, "
                            "COALESCE(MAX(p.ort_name), '#' || ?) ort FROM lokal_treffer t "
                            "JOIN lokal_posts p ON p.shortcode = t.shortcode WHERE t.lauf_id = ? AND p.gemeinde = ? "
                            "GROUP BY p.username", (geo.hashtag_fuer(g["name"]), lauf_id, g["name"])):
            if not p["username"]:
                continue
            _kandidat(lauf_id, p["username"], {"name": g["name"], "km": p["km"] if p["km"] is not None else g["km"]},
                      "post", p["owner_id"] or "")
            db.ausfuehren("UPDATE lokal_konto_treffer SET ortsbezug = ? WHERE lauf_id = ? AND username = ? "
                          "AND ortsbezug IS NULL", (f"Post: {p['ort']}", lauf_id, p["username"]))
        if f"konten:{g['name']}" not in erledigt:
            for k in quelle.konten_suchen(g["name"]):
                _kandidat(lauf_id, k["username"], g, "kontosuche", k["owner_id"], k["privat"])
            fertig(f"konten:{g['name']}")


def konto_verletzt(konto: dict, f: dict, modus: str) -> list[str]:
    """Filter, die auf einen Account wirken: Person/Unternehmen und Stichworte (auf die Bio)."""
    raus = []
    fp = f.get("person", {})
    if fp.get("modus") == modus and konto.get("business") is not None:
        if bool(konto["business"]) != (fp.get("art") == "unternehmen"):
            raus.append("person")
    fs = f.get("stichworte", {})
    if fs.get("modus") == modus:
        text = (konto.get("bio") or "").lower()
        mit = [w.strip().lower() for w in fs.get("enthaelt", []) if w.strip()]
        ohne = [w.strip().lower() for w in fs.get("ohne", []) if w.strip()]
        if (mit and not any(w in text for w in mit)) or any(w in text for w in ohne):
            raus.append("stichworte")
    return raus


def _quelle_lesen(it, lauf_id, l, g, quelle, ort_info, f, zaehler, grenze, nur_accounts,
                  km_fest: float | None = None, naechster=None) -> int:
    naechster = naechster or instagram.naechster
    zu_alt_in_folge = 0
    gelesen = 0
    while gelesen < grenze:
        post = naechster(it)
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
        elif km_fest is not None:
            km, bezug = km_fest, "bio"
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


def profil_aktualisieren(name: str, abruf=None) -> dict:
    p = (abruf or instagram.profil)(name)
    db.ausfuehren(
        "UPDATE lokal_accounts SET follower=?, kategorie=?, business=?, bio=?, externer_link=?, profil_geladen=?, "
        "voller_name=?, privat=?, stadt=?, owner_id=COALESCE(owner_id, ?) WHERE username=?",
        (p["follower"], p["kategorie"], int(p["business"]), ohne_kontaktdaten(p["bio"])[:1000],
         p["externer_link"], db.jetzt(), p["voller_name"], int(p["privat"]), p.get("stadt") or None, p["owner_id"], name))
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
    for t in ("lokal_treffer", "lokal_konto_treffer", "lokal_posts", "lokal_accounts", "lokal_laeufe"):
        db.ausfuehren(f"DELETE FROM {t}")

