"""instagrapi (Mobil-App-Schnittstelle) mit der Sitzung des Zweit-Accounts, für den Lokal-Finder.

Instaloader bekommt für Orte und Hashtags nur noch 404 (Test 16.12.2026). instagrapi spricht Instagram wie die
Android-App an und kann Orte, Orts-Posts, Hashtags, Kontosuche und Profile.
- Anmeldung nur über die vorhandene Sitzung (sessionid aus `daten/session/<name>.json`), nie mit Passwort.
- Die Geräte-Kennungen werden in `daten/session/<name>.instagrapi.json` gespeichert, damit Instagram immer
  dasselbe „Gerät“ sieht.
- Vor jeder Anfrage `pacing.warte()`. Drosselung, „Please wait“, Feedback- oder Challenge-Meldungen sperren
  sofort (`pacing.sperre`), nie umgehen. Je Lauf gilt eine Obergrenze an Anfragen.
- Das Risiko trägt der Zweit-Account; der Hauptaccount wird nie benutzt.
"""
from __future__ import annotations

import json
from contextlib import contextmanager
from typing import Any, Iterator

from .. import db, einstellungen, pacing
from . import instagram


class Abbruch(RuntimeError):
    """Obergrenze erreicht oder Anmeldung unbrauchbar: Lauf beenden, Treffer behalten."""


NichtGefunden = instagram.NichtGefunden
_client = None
_budget: dict[str, int] = {"rest": 10**9}


def budget_setzen(anzahl: int) -> None:
    _budget["rest"] = int(anzahl)


def _einstellungen_datei(name: str):
    return einstellungen.pfad("session", f"{name.lower()}.instagrapi.json")


def aktiv() -> bool:
    name = einstellungen.lade()["instagram"]["account"]
    return bool(name) and instagram.session_datei(name).exists()


def client():
    """instagrapi-Client, angemeldet über die gespeicherte sessionid (kein Passwort)."""
    global _client
    if _client is not None:
        return _client
    from instagrapi import Client
    name = einstellungen.lade()["instagram"]["account"]
    if not name or not instagram.session_datei(name).exists():
        raise instagram.NichtAngemeldet("Nicht bei Instagram angemeldet. Einstellungen → Instagram-Anmeldung.")
    cookies = json.loads(instagram.session_datei(name).read_text(encoding="utf-8"))
    cl = Client()
    cl.delay_range = [0, 0]                      # Pausen macht pacing.warte()
    geraet = _einstellungen_datei(name)
    if geraet.exists():
        alt = json.loads(geraet.read_text(encoding="utf-8"))
        cl.set_uuids(alt.get("uuids") or {})
        if alt.get("device_settings"):
            cl.set_device(alt["device_settings"])
        if alt.get("user_agent"):
            cl.set_user_agent(alt["user_agent"])
    pacing.warte()
    with fehlerbehandlung():
        cl.login_by_sessionid(cookies["sessionid"])
    if (cl.username or "").lower() != name.lower():
        raise Abbruch(f"Die gespeicherte Sitzung gehört zu {cl.username}, nicht zu {name}. Bitte neu anmelden.")
    s = cl.get_settings()
    tmp = geraet.with_suffix(".tmp")
    tmp.write_text(json.dumps({k: s.get(k) for k in ("uuids", "device_settings", "user_agent")}),
                   encoding="utf-8")
    tmp.replace(geraet)
    _client = cl
    return cl


def zuruecksetzen() -> None:
    global _client
    _client = None


@contextmanager
def fehlerbehandlung() -> Iterator[None]:
    from instagrapi import exceptions as ex
    try:
        yield
        pacing.erfolg()
    except (ex.PleaseWaitFewMinutes, ex.RateLimitError, ex.ClientThrottledError, ex.FeedbackRequired,
            ex.SentryBlock, ex.ProxyAddressIsBlocked) as e:
        pacing.sperre(grund=f"instagrapi {type(e).__name__}: {str(e)[:150]}")
        raise pacing.Gesperrt(pacing.gesperrt_bis()) from e
    except ex.ChallengeError as e:
        zuruecksetzen()
        pacing.sperre_bis_freigabe(grund=f"instagrapi {type(e).__name__}")
        raise pacing.Gesperrt(pacing.gesperrt_bis()) from e
    except (ex.LoginRequired, ex.ClientUnauthorizedError) as e:
        zuruecksetzen()
        pacing.sperre(grund=f"instagrapi {type(e).__name__}")
        raise instagram.NichtAngemeldet(
            "Instagram verlangt eine Bestätigung oder neue Anmeldung. Im Browser beim Zweit-Account anmelden, "
            "bestätigen und in Instapro die Anmeldung aus Firefox neu übernehmen.") from e
    except (ex.NotFoundError, ex.ClientNotFoundError) as e:
        raise NichtGefunden(str(e)[:200]) from e
    except ex.ClientError as e:
        text = str(e)
        if instagram.ist_sicherheitspruefung(text):
            zuruecksetzen()
            pacing.sperre_bis_freigabe(grund=f"instagrapi: {text[:150]}")
            raise pacing.Gesperrt(pacing.gesperrt_bis()) from e
        if "spam" in text or instagram.ist_drosselung(text):
            pacing.sperre(grund=f"instagrapi: {text[:150]}")
            raise pacing.Gesperrt(pacing.gesperrt_bis()) from e
        raise


def _anfrage(f, *args, **kwargs) -> Any:
    if _budget["rest"] <= 0:
        raise Abbruch("Obergrenze an Instagram-Anfragen für diesen Lauf erreicht (Einstellungen → Lokal-Finder).")
    cl = client()
    _budget["rest"] -= 1
    pacing.warte()
    with fehlerbehandlung():
        return f(cl, *args, **kwargs)


def _dict(obj) -> dict:
    return obj.model_dump() if hasattr(obj, "model_dump") else dict(obj)


def _medium(m) -> dict:
    from .hiker import medium_zu_dict
    d = _dict(m)
    if hasattr(d.get("taken_at"), "isoformat"):
        d["taken_at"] = d["taken_at"].isoformat()
    return medium_zu_dict(d)


# ------------------------------------------------------------- Abfragen ----

def orte(lat: float, lng: float) -> list[dict]:
    locs = _anfrage(lambda cl: cl.location_search(lat, lng))
    out = []
    for loc in locs:
        d = _dict(loc)
        pk = d.get("pk") or d.get("external_id")
        if pk:
            out.append({"id": str(pk), "name": d.get("name") or "", "lat": d.get("lat") or lat,
                        "lng": d.get("lng") or lng})
    return out


def _seiten(abruf) -> Iterator[dict]:
    max_id = None
    gesehen: set[str] = set()
    while True:
        medien, max_id = _anfrage(lambda cl, m=max_id: abruf(cl, m))
        neu = 0
        for m in medien:
            d = _medium(m)
            if d["shortcode"] not in gesehen:
                gesehen.add(d["shortcode"])
                neu += 1
                yield d
        if not max_id or not neu:
            return


def ort_posts(ort_id: str) -> Iterator[dict]:
    return _seiten(lambda cl, m: cl.location_medias_v1_chunk(int(ort_id), max_amount=30, tab_key="recent",
                                                             max_id=m))


def hashtag_posts(tag: str) -> Iterator[dict]:
    return _seiten(lambda cl, m: cl.hashtag_medias_v1_chunk(tag, max_amount=30, tab_key="recent", max_id=m))


def konten_suchen(begriff: str) -> list[dict]:
    users = _anfrage(lambda cl: cl.search_users_v1(begriff, 50))
    out = []
    for u in users:
        d = _dict(u)
        if d.get("username"):
            out.append({"username": d["username"].lower(), "owner_id": str(d.get("pk") or ""),
                        "voller_name": d.get("full_name") or "", "privat": bool(d.get("is_private"))})
    return out


def profil(name: str) -> dict:
    u = _dict(_anfrage(lambda cl: cl.user_info_by_username_v1(name)))
    stadt = " ".join(str(u.get(k) or "") for k in ("zip", "city_name")).strip()
    return {
        "username": (u.get("username") or name).lower(), "owner_id": str(u.get("pk") or ""),
        "voller_name": u.get("full_name") or "", "follower": u.get("follower_count"),
        "bio": u.get("biography") or "", "externer_link": str(u.get("external_url") or ""),
        "business": bool(u.get("is_business")), "kategorie": u.get("category_name") or u.get("category") or "",
        "privat": bool(u.get("is_private")), "beitraege": u.get("media_count"), "stadt": stadt,
    }


# ------------------------------------------------------ Accounts lesen ----
# Für den GitHub-Finder: Eine Anfrage an feed/user liefert rund 30 Posts samt Video- und Bildlinks (auch
# Karussells). Instaloader brauchte über die Web-Schnittstelle oft eine Zusatzanfrage je Post; das löste am
# 16.12.2026 bei gittrend.io „feedback_required / Try Again Later“ aus.

def _groesste(kandidaten: list) -> str:
    gut = [k for k in kandidaten or [] if isinstance(k, dict) and k.get("url")]
    if not gut:
        return ""
    return max(gut, key=lambda k: int(k.get("width") or 0) * int(k.get("height") or 0))["url"]


def _medien_links(m: dict) -> tuple[list[str], list[str]]:
    videos, bilder = [], []
    for teil in m.get("carousel_media") or [m]:
        if teil.get("video_versions"):
            videos.append(_groesste(teil["video_versions"]))
        else:
            bilder.append(_groesste((teil.get("image_versions2") or {}).get("candidates")))
    return [v for v in videos if v], [b for b in bilder if b]


def konto_seite(user_id: str, cursor: str | None = None) -> tuple[list[dict], str | None]:
    """Eine Seite Posts eines Accounts (neueste zuerst). Gibt (posts, nächster_cursor oder None) zurück.

    Jeder Post hat das Format von `instagram.post_zu_dict(mit_medien=True)` plus `media_id`."""
    daten = _anfrage(lambda cl: cl.private_request(
        f"feed/user/{int(user_id)}/",
        params={"max_id": cursor or "", "count": 33, "rank_token": cl.rank_token, "ranked_content": "true"}))
    posts = []
    for m in daten.get("items") or []:
        if not isinstance(m, dict) or not m.get("code"):
            continue
        d = instagram.iphone_zu_dict(m)
        d["autor"] = d["autor"].lower()
        d["videos"], d["bilder"] = _medien_links(m)
        d["media_id"] = str(m.get("pk") or m.get("id") or "").split("_")[0]
        posts.append(d)
    weiter = daten.get("next_max_id") if daten.get("more_available") else None
    return posts, (str(weiter) if weiter else None)


def kommentare(media_id: str, autor: str, anzahl: int) -> list[dict]:
    """Die ersten Kommentare eines Posts (eine Anfrage)."""
    daten = _anfrage(lambda cl: cl.private_request(f"media/{media_id}/comments/",
                                                   params={"can_support_threading": "true"}))
    out = []
    for c in daten.get("comments") or []:
        name = ((c.get("user") or {}).get("username") or "").lower()
        out.append({"autor": name, "text": c.get("text") or "", "vom_autor": name == autor.lower()})
        if len(out) >= anzahl:
            break
    return out


def diagnose(ort: str) -> list[str]:
    """Höchstens 5 Anfragen mit dem Zweit-Account: Anmeldung, Orte, Orts-Posts, Hashtag, Kontosuche."""
    from .. import geo
    o = geo.ort_finden(ort)
    if not o:
        return [f"Ort {ort} nicht gefunden (OpenStreetMap)."]
    zeilen = []
    budget_setzen(4)

    def schritt(titel, f):
        try:
            return f()
        except (pacing.Gesperrt, pacing.Angehalten, instagram.NichtAngemeldet, Abbruch):
            raise
        except Exception as e:  # noqa: BLE001
            zeilen.append(f"{titel}: Fehler {type(e).__name__}: {str(e)[:200]}")
            return None

    try:
        client()
        zeilen.append(f"instagrapi angemeldet als {client().username}")
        gefunden = schritt("Orte", lambda: orte(o["lat"], o["lon"]))
        if gefunden is not None:
            zeilen.append(f"Orte bei {o['name']}: {len(gefunden)}")
        if gefunden:
            post = schritt("Posts am Ort", lambda: next(ort_posts(gefunden[0]["id"]), None))
            zeilen.append(f"Posts am Ort {gefunden[0]['name']}: " + ("ja" if post else "keine"))
        tag = geo.hashtag_fuer(ort)
        post = schritt(f"Hashtag #{tag}", lambda: next(hashtag_posts(tag), None))
        zeilen.append(f"Hashtag #{tag}: " + ("ja" if post else "keine"))
        konten = schritt("Kontosuche", lambda: konten_suchen(ort))
        if konten is not None:
            zeilen.append(f"Kontosuche {ort}: {len(konten)} Accounts")
    except pacing.Gesperrt as e:
        zeilen.append(f"Instagram drosselt: {e}. Test abgebrochen.")
    except (instagram.NichtAngemeldet, Abbruch) as e:
        zeilen.append(str(e))
    finally:
        budget_setzen(10**9)
    return zeilen
