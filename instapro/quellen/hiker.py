"""HikerAPI (api.hikerapi.com) als bezahlte Quelle für den Lokal-Finder.

Instagram gibt Posts nach Ort oder Hashtag nicht mehr an normale Sitzungen heraus (404, Test 16.12.2026).
HikerAPI liefert sie über eigene Zugänge; der Zweit-Account wird dabei nicht benutzt.
- Schlüssel in der Windows-Anmeldeinformationsverwaltung (`geheim`, Name „hikerapi“), nie im Protokoll.
- Bezahlt pro Anfrage: jede Anfrage wird gezählt (meta `hiker_anfragen`), je Lauf gilt eine Obergrenze.
- Es gehen nur Suchbegriffe, Koordinaten der Gemeinden, Orts-IDs und Benutzernamen hinaus.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Iterator

from .. import db, geheim

BASIS = "https://api.hikerapi.com"
SCHLUESSEL = "hikerapi"


class HikerFehler(RuntimeError):
    """Schlüssel falsch, Guthaben leer, Dienst gestört oder Obergrenze erreicht: Lauf abbrechen."""


class NichtGefunden(RuntimeError):
    pass


_budget: dict[str, int] = {"rest": 10**9}


def aktiv() -> bool:
    return bool(geheim.hole(SCHLUESSEL))


def budget_setzen(anzahl: int) -> None:
    _budget["rest"] = int(anzahl)


def anfragen_gesamt() -> int:
    return int(db.meta_hole("hiker_anfragen", "0") or 0)


def _get(pfad: str, params: dict | None = None) -> Any:
    import requests

    from .. import pacing
    pacing.pruefe_anhalten()
    if _budget["rest"] <= 0:
        raise HikerFehler("Obergrenze an HikerAPI-Anfragen für diesen Lauf erreicht (Einstellungen → Lokal-Finder).")
    schluessel = geheim.hole(SCHLUESSEL)
    if not schluessel:
        raise HikerFehler("Kein HikerAPI-Schlüssel gespeichert (Einstellungen → HikerAPI).")
    _budget["rest"] -= 1
    db.meta_setze("hiker_anfragen", str(anfragen_gesamt() + 1))
    try:
        r = requests.get(BASIS + pfad, params={k: v for k, v in (params or {}).items() if v not in (None, "")},
                         headers={"x-access-key": schluessel, "accept": "application/json",
                                  "user-agent": "Instapro"}, timeout=60)
    except requests.RequestException as e:
        raise HikerFehler(f"HikerAPI nicht erreichbar: {type(e).__name__}") from e
    if r.status_code == 404:
        raise NichtGefunden(f"{pfad}: 404")
    if r.status_code in (401, 403):
        raise HikerFehler("HikerAPI lehnt den Schlüssel ab (401/403). Schlüssel in den Einstellungen prüfen.")
    if r.status_code == 402:
        raise HikerFehler("HikerAPI: Guthaben aufgebraucht (402). Auf hikerapi.com aufladen.")
    if r.status_code == 429:
        raise HikerFehler("HikerAPI drosselt (429). Später erneut versuchen.")
    if r.status_code >= 400:
        raise HikerFehler(f"HikerAPI {pfad}: HTTP {r.status_code} {r.text[:160]}")
    try:
        return r.json()
    except ValueError as e:
        raise HikerFehler(f"HikerAPI {pfad}: keine JSON-Antwort") from e


# ------------------------------------------------------- Antworten lesen ----
# Die Antworten folgen den instagrapi-Modellen, sind aber je Endpunkt unterschiedlich verpackt
# (Liste, [Liste, Cursor], {"response": …}). Deshalb wird rekursiv nach den passenden Objekten gesucht.

def _alle(daten: Any, passt) -> Iterator[dict]:
    stapel = [daten]
    while stapel:
        x = stapel.pop(0)
        if isinstance(x, dict):
            if passt(x):
                yield x
                continue
            stapel.extend(x.values())
        elif isinstance(x, list):
            stapel.extend(x)


def _ist_medium(d: dict) -> bool:
    return isinstance(d.get("code"), str) and "taken_at" in d and ("user" in d or "owner" in d)


def _ist_konto(d: dict) -> bool:
    return isinstance(d.get("username"), str) and ("pk" in d or "id" in d) and "taken_at" not in d


def _cursor(daten: Any) -> str | None:
    if isinstance(daten, list) and len(daten) == 2 and isinstance(daten[1], str):
        return daten[1] or None
    if isinstance(daten, dict):
        for k in ("next_max_id", "next_page_id", "page_id", "end_cursor", "max_id"):
            if isinstance(daten.get(k), str) and daten[k]:
                return daten[k]
        if isinstance(daten.get("response"), dict):
            return _cursor(daten["response"])
    return None


def _zeit(wert) -> str:
    if isinstance(wert, (int, float)):
        t = datetime.fromtimestamp(int(wert), timezone.utc)
    else:
        t = datetime.fromisoformat(str(wert).replace("Z", "+00:00"))
        if t.tzinfo is None:
            t = t.replace(tzinfo=timezone.utc)
    return t.astimezone(timezone.utc).replace(microsecond=0).isoformat()


def medium_zu_dict(m: dict) -> dict:
    """Ein Medium (instagrapi-Format) in dasselbe Format wie instagram.post_zu_dict."""
    from .instagram import _werbung_im_text
    typ = "reel" if m.get("product_type") == "clips" else {1: "bild", 2: "video", 8: "karussell"}.get(
        m.get("media_type"), "bild")
    user = m.get("user") or m.get("owner") or {}
    caption = m.get("caption_text")
    if caption is None:
        caption = (m.get("caption") or {}).get("text") if isinstance(m.get("caption"), dict) else m.get("caption")
    caption = caption or ""
    loc = m.get("location") or None
    ort = None
    if isinstance(loc, dict) and (loc.get("pk") or loc.get("id")):
        ort = {"id": str(loc.get("pk") or loc.get("id")), "name": loc.get("name") or "",
               "lat": loc.get("lat"), "lng": loc.get("lng")}
    code = m["code"]
    return {
        "shortcode": code,
        "url": f"https://www.instagram.com/{'reel' if typ == 'reel' else 'p'}/{code}/",
        "typ": typ,
        "autor": (user.get("username") or "").lower(),
        "owner_id": str(user.get("pk") or user.get("id") or ""),
        "datum": _zeit(m.get("taken_at") or 0),
        "caption": caption,
        "hashtags": [w[1:].lower() for w in caption.split() if w.startswith("#") and len(w) > 1],
        "likes": m.get("like_count"),
        "kommentare": m.get("comment_count"),
        "aufrufe": (m.get("play_count") or m.get("view_count")) if typ in {"reel", "video"} else None,
        "werbung": bool(m.get("is_paid_partnership") or m.get("sponsor_tags")) or _werbung_im_text(caption),
        "ort": ort,
        "angeheftet": False,
        "alt_text": m.get("accessibility_caption") or "",
    }


# ------------------------------------------------------------- Abfragen ----

def orte(lat: float, lng: float) -> list[dict]:
    """Instagram-Orte bei Koordinaten (eine Anfrage)."""
    daten = _get("/v1/location/search", {"lat": lat, "lng": lng})
    out = []
    for loc in _alle(daten, lambda d: ("pk" in d or "external_id" in d) and "name" in d and "username" not in d):
        pk = loc.get("pk") or loc.get("external_id")
        if pk:
            out.append({"id": str(pk), "name": loc.get("name") or "", "lat": loc.get("lat", lat),
                        "lng": loc.get("lng", lng)})
    return out


def _seiten(pfad: str, params: dict, cursor_name: str) -> Iterator[dict]:
    cursor = None
    gesehen: set[str] = set()
    while True:
        daten = _get(pfad, {**params, cursor_name: cursor} if cursor else params)
        neu = 0
        for m in _alle(daten, _ist_medium):
            if m["code"] not in gesehen:
                gesehen.add(m["code"])
                neu += 1
                yield medium_zu_dict(m)
        cursor = _cursor(daten)
        if not cursor or not neu:
            return


def ort_posts(ort_id: str) -> Iterator[dict]:
    """Neueste Posts an einem Ort, seitenweise (jede Seite eine Anfrage)."""
    return _seiten("/v1/location/medias/recent/chunk", {"location_pk": ort_id}, "max_id")


def hashtag_posts(tag: str) -> Iterator[dict]:
    """Posts zu einem Hashtag, wie die App sie zeigt (nach Relevanz), seitenweise."""
    return _seiten("/g2/hashtag/medias", {"name": tag}, "page_id")


def konten_suchen(begriff: str) -> list[dict]:
    daten = _get("/v2/fbsearch/accounts", {"query": begriff})
    out, gesehen = [], set()
    for u in _alle(daten, _ist_konto):
        name = u["username"].lower()
        if name not in gesehen:
            gesehen.add(name)
            out.append({"username": name, "owner_id": str(u.get("pk") or u.get("id") or ""),
                        "voller_name": u.get("full_name") or "", "privat": bool(u.get("is_private"))})
    return out


def profil(name: str) -> dict:
    """Profil in demselben Format wie instagram.profil (eine Anfrage)."""
    daten = _get("/v2/user/by/username", {"username": name})
    u = next(_alle(daten, _ist_konto), None)
    if not u:
        raise NichtGefunden(f"Profil {name} nicht gefunden")
    stadt = " ".join(str(u.get(k) or "") for k in ("zip", "city_name")).strip()
    return {
        "username": u["username"].lower(), "owner_id": str(u.get("pk") or u.get("id") or ""),
        "voller_name": u.get("full_name") or "",
        "follower": u.get("follower_count"), "bio": u.get("biography") or "",
        "externer_link": u.get("external_url") or "",
        "business": bool(u.get("is_business") or u.get("is_business_account")),
        "kategorie": u.get("category_name") or u.get("category") or u.get("business_category_name") or "",
        "privat": bool(u.get("is_private")), "beitraege": u.get("media_count"), "stadt": stadt,
    }


def diagnose(ort: str) -> list[str]:
    """Wenige bezahlte Testanfragen (höchstens 4) für den Lokal-Finder."""
    from .. import geo
    zeilen = []
    o = geo.ort_finden(ort)
    if not o:
        return [f"Ort {ort} nicht gefunden (OpenStreetMap)."]
    budget_setzen(4)
    try:
        gefunden = orte(o["lat"], o["lon"])
        zeilen.append(f"HikerAPI Orte bei {o['name']}: {len(gefunden)}")
        if gefunden:
            post = next(ort_posts(gefunden[0]["id"]), None)
            zeilen.append(f"HikerAPI Posts am Ort {gefunden[0]['name']}: " + ("ja" if post else "keine"))
        tag = geo.hashtag_fuer(ort)
        post = next(hashtag_posts(tag), None)
        zeilen.append(f"HikerAPI Hashtag #{tag}: " + ("ja" if post else "keine"))
        konten = konten_suchen(ort)
        zeilen.append(f"HikerAPI Kontosuche {ort}: {len(konten)} Accounts")
    except (HikerFehler, NichtGefunden) as e:
        zeilen.append(f"HikerAPI: {e}")
    finally:
        budget_setzen(10**9)
    zeilen.append(f"HikerAPI-Anfragen bisher insgesamt: {anfragen_gesamt()}")
    return zeilen
