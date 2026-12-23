"""Instagram über Instaloader, mit dem Zweit-Account.

- Die Session liegt als JSON in `daten/session/<name>.json` (kein pickle, kein Passwort).
  Sie entsteht beim Anmelden im Browserfenster (`login.py`).
- Bei 429, 401 oder „Please wait“ stoppt alles (pacing.sperre). Kein Umgehen.
- Jede Anfrage wartet vorher eine zufällige Pause (pacing.warte).
"""
from __future__ import annotations

import json
import os
from contextlib import contextmanager
from typing import Any, Callable, Iterator

from .. import db, einstellungen, pacing

_loader = None


class NichtAngemeldet(RuntimeError):
    pass


class SitzungAbgelaufen(NichtAngemeldet):
    """Die gespeicherte Sitzung gilt nicht mehr (Instagram leitet mit 302 zur Anmeldung um).

    Der Worker hält an, bis die Anmeldung erneuert ist. Keine Sperre, damit die neue Anmeldung sofort geprüft werden kann."""


class NichtGefunden(RuntimeError):
    pass


def session_datei(name: str):
    return einstellungen.pfad("session", f"{name.lower()}.json")


def session_vorhanden() -> bool:
    """Ist eine Anmeldung gespeichert? Ohne Anfrage an Instagram, sagt also nicht, ob sie noch gilt."""
    name = einstellungen.lade()["instagram"]["account"]
    return bool(name) and session_datei(name).exists()


def speichere_session(name: str, cookies: dict) -> None:
    """Speichert Cookies (mindestens sessionid, csrftoken, ds_user_id) als Session-JSON."""
    wichtig = {k: v for k, v in cookies.items()
               if k in {"sessionid", "csrftoken", "ds_user_id", "mid", "ig_did", "rur", "datr"}}
    if "sessionid" not in wichtig:
        raise NichtAngemeldet("Im Browser wurde keine Instagram-Anmeldung gefunden (Cookie sessionid fehlt).")
    f = session_datei(name)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(wichtig), encoding="utf-8")
    os.replace(tmp, f)
    global _loader
    _loader = None


def abmelden(name: str) -> None:
    f = session_datei(name)
    if f.exists():
        f.unlink()
    global _loader
    _loader = None


def _neuer_loader():
    """Ein Gerät für das Cookie: dieselbe Browser-Kennung wie der Browser, aus dem es stammt, und keine
    iPhone/iPad-App-Anfragen (iphone_support=False). Dasselbe Cookie gleichzeitig als Browser und als App sieht
    für Instagram wie ein gestohlenes Cookie aus (Sicherheitsprüfung per E-Mail, 19.12.2026)."""
    import instaloader
    ua = einstellungen.lade()["instagram"].get("user_agent") or None
    return instaloader.Instaloader(
        quiet=True, download_pictures=False, download_videos=False, download_video_thumbnails=False,
        download_geotags=False, download_comments=False, save_metadata=False, compress_json=False,
        max_connection_attempts=1, request_timeout=60, fatal_status_codes=[400, 401, 429],
        sleep=True, user_agent=ua, iphone_support=False,
    )


def loader(login_noetig: bool = True):
    """Instaloader mit geladener Session. Ohne Session nur anonym (für wenige öffentliche Abrufe)."""
    global _loader
    if _loader is not None:
        return _loader
    L = _neuer_loader()
    name = einstellungen.lade()["instagram"]["account"]
    f = session_datei(name) if name else None
    if f and f.exists():
        L.load_session(name, json.loads(f.read_text(encoding="utf-8")))
    elif login_noetig:
        raise NichtAngemeldet("Nicht bei Instagram angemeldet. Einstellungen → Instagram-Anmeldung.")
    _loader = L
    return L


def angemeldet() -> str | None:
    """Prüft die Session mit einer Anfrage. Gibt den Benutzernamen zurück oder None."""
    try:
        pacing.warte(anhaltbar=False)          # Anmeldung prüfen geht auch, während Instapro angehalten ist
        with fehlerbehandlung():
            return loader().test_login()
    except (NichtAngemeldet, pacing.Gesperrt):
        return None


# Instagram drosselt nicht nur mit 429: „feedback_required“ / „spam“ / „Try Again Later“ kommt als 400.
_DROSSELUNG = ("429", "401", "Please wait", "rate limit", "feedback_required", "Try Again Later",
               '"spam":true', '"spam": true')


def ist_drosselung(text: str) -> bool:
    return any(s in text for s in _DROSSELUNG)


# Abgelaufene Sitzung: Instaloader meldet die Umleitung als „302 Found when accessing …“ (ConnectionException)
# oder „Redirected to login page“ (AbortDownloadException).
_UMLEITUNG = ("302 Found", "Redirected to login page", "/accounts/login")

ABGELAUFEN = ("Die Instagram-Anmeldung ist abgelaufen (Instagram leitet zur Anmeldeseite um). Im Browser beim "
              "Zweit-Account anmelden und in Instapro die Anmeldung aus Firefox neu übernehmen.")


def ist_umleitung_zur_anmeldung(text: str) -> bool:
    return any(s in text for s in _UMLEITUNG)


# Sicherheitsprüfung: Instagram will eine Bestätigung (meist per E-Mail). Dann alles stoppen bis zur Freigabe.
_PRUEFUNG = ("checkpoint_required", "challenge_required", "/challenge/", "ChallengeRequired")


def ist_sicherheitspruefung(text: str) -> bool:
    return any(s in text for s in _PRUEFUNG)


def _stoppe_wegen_pruefung(text: str, e: Exception):
    pacing.sperre_bis_freigabe(grund=text[:150])
    raise pacing.Gesperrt(pacing.gesperrt_bis()) from e


@contextmanager
def fehlerbehandlung() -> Iterator[None]:
    """Übersetzt Instaloader-Fehler. Drosselung → Sperre und Abbruch."""
    from instaloader import exceptions as ex
    try:
        yield
        pacing.erfolg()
    except ex.TooManyRequestsException as e:
        pacing.sperre(grund=f"429: {e}")
        raise pacing.Gesperrt(pacing.gesperrt_bis()) from e
    except ex.AbortDownloadException as e:
        text = str(e)
        if ist_sicherheitspruefung(text):
            _stoppe_wegen_pruefung(text, e)
        if ist_umleitung_zur_anmeldung(text):
            raise SitzungAbgelaufen(ABGELAUFEN) from e
        if ist_drosselung(text):
            pacing.sperre(grund=text[:200])
            raise pacing.Gesperrt(pacing.gesperrt_bis()) from e
        raise
    except ex.LoginRequiredException as e:
        if ist_sicherheitspruefung(str(e)) or "checkpoint" in str(e) or "challenge" in str(e):
            _stoppe_wegen_pruefung(str(e), e)
        raise NichtAngemeldet("Instagram verlangt eine Anmeldung. Session abgelaufen?") from e
    except (ex.ProfileNotExistsException, ex.QueryReturnedNotFoundException) as e:
        raise NichtGefunden(str(e)) from e
    except ex.ConnectionException as e:
        text = str(e)
        if ist_sicherheitspruefung(text):
            _stoppe_wegen_pruefung(text, e)
        if ist_umleitung_zur_anmeldung(text):
            raise SitzungAbgelaufen(ABGELAUFEN) from e
        if ist_drosselung(text):
            pacing.sperre(grund=text[:200])
            raise pacing.Gesperrt(pacing.gesperrt_bis()) from e
        raise


# ----------------------------------------------------------- Umwandlung ----

def _typ(post) -> str:
    try:
        if post._node.get("product_type") == "clips":
            return "reel"
    except Exception:  # noqa: BLE001
        pass
    if post.typename == "GraphSidecar":
        return "karussell"
    return "video" if post.is_video else "bild"


def _ort(post) -> dict | None:
    try:
        loc = post.location                # kann KeyError werfen (Instaloader #2736)
    except Exception:  # noqa: BLE001
        return None
    if not loc:
        return None
    return {"id": str(loc.id), "name": loc.name, "lat": loc.lat, "lng": loc.lng}


def post_zu_dict(post, *, mit_medien: bool = False) -> dict[str, Any]:
    d: dict[str, Any] = {
        "shortcode": post.shortcode,
        "url": f"https://www.instagram.com/{'reel' if _typ(post) == 'reel' else 'p'}/{post.shortcode}/",
        "typ": _typ(post),
        "autor": post.owner_username,
        "owner_id": str(post.owner_id),
        "datum": post.date_utc.replace(microsecond=0).isoformat() + "+00:00",
        "caption": post.caption or "",
        "hashtags": list(post.caption_hashtags or []),
        "likes": _sicher(lambda: post.likes),
        "kommentare": _sicher(lambda: post.comments),
        "aufrufe": _sicher(lambda: post.video_view_count) if post.is_video else None,
        "werbung": bool(_sicher(lambda: post.is_sponsored)) or _werbung_im_text(post.caption or ""),
        "ort": _ort(post),
        "angeheftet": bool(_sicher(lambda: post.is_pinned)),
        "alt_text": _sicher(lambda: post.accessibility_caption) or "",
    }
    if mit_medien:
        videos, bilder = [], []
        if post.typename == "GraphSidecar":
            for n in post.get_sidecar_nodes():
                (videos if n.is_video else bilder).append(n.video_url if n.is_video else n.display_url)
        elif post.is_video:
            videos.append(post.video_url)
        else:
            bilder.append(post.url)
        d["videos"] = [v for v in videos if v]
        d["bilder"] = [b for b in bilder if b]
    return d


def _sicher(f):
    try:
        return f()
    except Exception:  # noqa: BLE001
        return None


def _werbung_im_text(text: str) -> bool:
    t = text.lower()
    return any(w in t for w in ("#werbung", "#anzeige", "#ad ", "#sponsored", "bezahlte partnerschaft",
                                "paid partnership", "unbezahlte werbung", "*werbung", "[werbung]"))


# ---------------------------------------------------------------- Abrufe ----

def post(shortcode: str, *, mit_medien: bool = True, kommentare: int = 0,
         kommentare_wenn: Callable[[str], bool] | None = None) -> dict:
    """`kommentare_wenn(caption)`: Kommentare nur laden, wenn das True ergibt (spart Anfragen)."""
    import instaloader
    L = loader()
    pacing.warte()
    with fehlerbehandlung():
        p = instaloader.Post.from_shortcode(L.context, shortcode)
        d = post_zu_dict(p, mit_medien=mit_medien)
    if kommentare and kommentare_wenn is not None and not kommentare_wenn(d.get("caption") or ""):
        kommentare = 0
    d["kommentar_liste"] = kommentare_von(p, kommentare) if kommentare else []
    return d


def kommentare_von(p, anzahl: int) -> list[dict]:
    out: list[dict] = []
    if not anzahl or not p.comments:
        return out
    pacing.warte()
    with fehlerbehandlung():
        for c in p.get_comments():
            out.append({"autor": c.owner.username, "text": c.text or "",
                        "vom_autor": c.owner.username == p.owner_username})
            if len(out) >= anzahl:
                break
    return out


def _stadt(adresse) -> str:
    """Ort aus der Geschäftsadresse eines Firmen- oder Creator-Kontos (JSON-Text oder Dict)."""
    if not adresse:
        return ""
    try:
        a = json.loads(adresse) if isinstance(adresse, str) else adresse
        return " ".join(str(a.get(k) or "") for k in ("zip_code", "city_name")).strip()
    except (ValueError, AttributeError):
        return ""


def profil(name: str) -> dict:
    import instaloader
    L = loader()
    pacing.warte()
    with fehlerbehandlung():
        pr = instaloader.Profile.from_username(L.context, name)
        return {
            "username": pr.username, "owner_id": str(pr.userid), "voller_name": pr.full_name,
            "follower": _sicher(lambda: pr.followers), "bio": pr.biography or "",
            "externer_link": pr.external_url or "", "business": bool(pr.is_business_account),
            "kategorie": pr.business_category_name or "", "privat": bool(pr.is_private),
            "beitraege": _sicher(lambda: pr.mediacount),
            "stadt": _stadt(_sicher(lambda: pr._metadata("business_address_json"))),
        }


def profil_posts(name: str, eingefroren: dict | None = None) -> tuple[Any, Any]:
    """NodeIterator über alle Posts eines Profils (neueste zuerst), optional fortgesetzt.

    Gibt (iterator, profil) zurück. `iterator.freeze()._asdict()` speichert den Stand.
    """
    import instaloader
    from instaloader import FrozenNodeIterator
    L = loader()
    pacing.warte()
    with fehlerbehandlung():
        pr = instaloader.Profile.from_username(L.context, name)
        it = pr.get_posts()
        if eingefroren:
            try:
                it.thaw(FrozenNodeIterator(**eingefroren))
            except Exception as e:  # noqa: BLE001 - abgelaufen oder geändert: von vorn
                db.log(f"Fortsetzungsstand für {name} unbrauchbar ({e}); beginne von vorn.", "warnung")
                it = pr.get_posts()
    return it, pr


def naechster(it) -> Any | None:
    """Nächstes Element eines Instaloader-Iterators mit Pause und Fehlerbehandlung."""
    pacing.warte()
    with fehlerbehandlung():
        try:
            return next(it)
        except StopIteration:
            return None


_seiten: dict = {}      # letzter Iterator je Account, damit Folgeseiten kein neues Profil abfragen


def konto_seite(name: str, cursor: str | None = None, groesse: int = 12) -> tuple[list[dict], str | None]:
    """Eine Seite Posts eines Accounts über die Web-Schnittstelle (Browser-Kennung wie Firefox), neueste zuerst.

    Gibt (posts, nächster_cursor oder None) zurück. Der Cursor ist der eingefrorene Instaloader-Iterator als JSON.
    Jeder Post hat das Format von `post_zu_dict(mit_medien=True)` plus `angeheftet`, `kommentare` und `_post`
    (das Instaloader-Objekt, für `kommentare_von`)."""
    alt = _seiten.get(name)
    if alt and cursor and alt[0] == cursor:
        it = alt[1]
    else:
        it, _ = profil_posts(name, json.loads(cursor) if cursor else None)
    posts = []
    for _ in range(groesse):
        p = naechster(it)
        if p is None:
            _seiten.pop(name, None)
            return posts, None
        if p.is_video or p.typename == "GraphSidecar":
            pacing.warte()                       # Video- und Karussell-Links brauchen eine weitere Anfrage
        with fehlerbehandlung():
            d = post_zu_dict(p, mit_medien=True)
        d["angeheftet"] = bool(_sicher(lambda: p.is_pinned))
        d["kommentare"] = _sicher(lambda: p.comments) or 0
        d["_post"] = p
        posts.append(d)
    weiter = json.dumps(it.freeze()._asdict())
    _seiten[name] = (weiter, it)
    return posts, weiter


# Die Web-Endpunkte für Orte und Hashtags (web/search/topsearch, explore/locations, tags/web_info) gibt
# Instagram nicht mehr heraus (404, Test 16.12.2026). Der Lokal-Finder nutzt deshalb die Mobil-Schnittstelle
# auf i.instagram.com mit derselben Sitzung (wie Instaloader es für Stories tut). Jede Anfrage einzeln,
# mit Pause davor; 429/401 sperren wie überall.

API = "https://i.instagram.com/api/v1/"


def _mobil(path: str, *, params: dict | None = None, data: dict | None = None) -> dict:
    """GET (params) oder POST (data) an die Mobil-Schnittstelle, mit den Kopfzeilen von Instaloader."""
    import time
    from base64 import b64encode

    from instaloader import exceptions as ex
    from instaloader.instaloadercontext import copy_session
    ctx = loader().context
    with copy_session(ctx._session, ctx.request_timeout) as s:
        if ctx.user_id is not None:
            s.headers["ig-intended-user-id"] = str(ctx.user_id)
        s.headers["x-pigeon-rawclienttime"] = f"{time.time():.6f}"
        s.headers.update(ctx.iphone_headers)
        cookies = s.cookies.get_dict()
        if "authorization" not in s.headers and ctx.user_id is not None and cookies.get("sessionid"):
            token = b64encode(json.dumps({"ds_user_id": str(ctx.user_id), "sessionid": cookies["sessionid"]},
                                         separators=(",", ":")).encode()).decode()
            s.headers["authorization"] = f"Bearer IGT:2:{token}"
        for kopf, keks in (("x-mid", "mid"), ("ig-u-ds-user-id", "ds_user_id"), ("x-ig-device-id", "ig_did"),
                           ("x-ig-family-device-id", "ig_did")):
            if keks in cookies and kopf not in s.headers:
                s.headers[kopf] = cookies[keks]
        url = API + path
        r = s.post(url, data=data, params=params) if data is not None else s.get(url, params=params)
    text = r.text[:300]
    if r.status_code == 404:
        raise ex.QueryReturnedNotFoundException(f"{path}: 404")
    if r.status_code in (401, 429) or "Please wait" in text or "feedback_required" in text or '"spam":true' in text:
        raise ex.TooManyRequestsException(f"{path}: {r.status_code} {text[:120]}")
    if r.status_code == 400 and ("login_required" in text or "checkpoint" in text or "challenge" in text):
        raise ex.LoginRequiredException(f"{path}: {text[:120]}")
    if r.status_code != 200:
        raise ex.ConnectionException(f"{path}: HTTP {r.status_code} {text[:160]}")
    try:
        return r.json()
    except ValueError as e:
        raise ex.ConnectionException(f"{path}: keine JSON-Antwort ({text[:80]!r})") from e


def _orte_aus(daten: dict, lat: float | None = None, lng: float | None = None) -> list[dict]:
    """Orte aus location_search ('venues') oder fbsearch/places ('items')."""
    out = []
    eintraege = [e for e in (daten.get("venues") or [])] + [e.get("location") or e for e in (daten.get("items") or [])]
    for loc in eintraege:
        pk = loc.get("pk") or loc.get("external_id") or loc.get("facebook_places_id") or loc.get("id")
        if not pk:
            continue
        out.append({"id": str(pk), "name": loc.get("name") or "", "slug": loc.get("slug"),
                    "lat": loc.get("lat", lat), "lng": loc.get("lng", lng)})
    return out


ORTSUCHE_WEGE = ("location_search", "fbsearch_places")


def _ortsuche_anfrage(weg: str, name: str, lat: float, lng: float) -> dict:
    if weg == "location_search":
        return _mobil("location_search/", params={"latitude": lat, "longitude": lng, "search_query": name})
    return _mobil("fbsearch/places/", params={"search_surface": "places_search_page", "timezone_offset": 3600,
                                              "lat": lat, "lng": lng, "count": 30, "query": name})


def orte_suchen(name: str, lat: float, lng: float) -> list[dict]:
    """Instagram-Orte bei einer Gemeinde. Probiert die Suchwege, der zuletzt erfolgreiche zuerst."""
    zuletzt = db.meta_hole("ig_ortsuche_weg", "")
    fehler = []
    for weg in sorted(ORTSUCHE_WEGE, key=lambda w: w != zuletzt):
        pacing.warte()
        try:
            with fehlerbehandlung():
                orte = _orte_aus(_ortsuche_anfrage(weg, name, lat, lng), lat, lng)
        except (pacing.Gesperrt, pacing.Angehalten, NichtAngemeldet):
            raise
        except Exception as e:  # noqa: BLE001 - ein Weg kaputt: nächsten probieren, aber protokollieren
            fehler.append(f"{weg}: {type(e).__name__} {str(e)[:120]}")
            continue
        if orte:
            if weg != zuletzt:
                db.meta_setze("ig_ortsuche_weg", weg)
            return orte
        fehler.append(f"{weg}: leer")
    db.log(f"Ortssuche „{name}“ ohne Ergebnis: " + "; ".join(fehler), "warnung")
    return []


def _medien_aus_sections(daten: dict) -> Iterator[dict]:
    for section in daten.get("sections") or []:
        lc = section.get("layout_content") or {}
        for key in ("medias", "fill_items"):
            for m in lc.get(key) or []:
                if isinstance(m, dict) and isinstance(m.get("media"), dict):
                    yield m["media"]
        obt = lc.get("one_by_two_item") or {}
        if isinstance(obt.get("media"), dict):
            yield obt["media"]
        for m in ((obt.get("clips") or {}).get("items") or []):
            if isinstance(m, dict) and isinstance(m.get("media"), dict):
                yield m["media"]


def _sections_iterator(path: str, grunddaten: dict) -> Iterator[dict]:
    """Blättert durch eine 'sections'-Antwort. Jede Seite ist eine Anfrage (Pause davor in naechster)."""
    daten = _mobil(path, data=grunddaten)
    while True:
        yield from (iphone_zu_dict(m) for m in _medien_aus_sections(daten))
        if not (daten.get("more_available") and daten.get("next_max_id")):
            return
        weiter = dict(grunddaten, max_id=daten["next_max_id"])
        if daten.get("next_page") is not None:
            weiter["page"] = daten["next_page"]
        if daten.get("next_media_ids") is not None:
            weiter["next_media_ids"] = json.dumps(daten["next_media_ids"])
        pacing.warte()
        daten = _mobil(path, data=weiter)


def ort_posts(ort_id: str) -> Iterator[dict]:
    """Neueste Posts an einem Instagram-Ort (Mobil-Schnittstelle). Liefert fertige Dicts."""
    return _sections_iterator(f"locations/{ort_id}/sections/", {"tab": "recent"})


def hashtag_posts(tag: str) -> Iterator[dict]:
    """Neueste Posts zu einem Hashtag (Mobil-Schnittstelle). Liefert fertige Dicts."""
    return _sections_iterator(f"tags/{tag}/sections/", {"tab": "recent", "include_persistent": "false"})


_MEDIENTYP = {1: "bild", 2: "video", 8: "karussell"}


def iphone_zu_dict(m: dict) -> dict[str, Any]:
    """Wandelt ein Medien-Objekt der Mobil-Schnittstelle in dasselbe Format wie post_zu_dict, ohne Nachladen."""
    from datetime import datetime, timezone
    typ = "reel" if m.get("product_type") == "clips" else _MEDIENTYP.get(m.get("media_type"), "bild")
    user = m.get("user") or m.get("owner") or {}
    caption = (m.get("caption") or {}).get("text") or ""
    loc = m.get("location") or None
    ort = None
    if loc and (loc.get("pk") or loc.get("id")):
        ort = {"id": str(loc.get("pk") or loc.get("id")), "name": loc.get("name", ""),
               "lat": loc.get("lat"), "lng": loc.get("lng")}
    code = m.get("code") or ""
    return {
        "shortcode": code,
        "url": f"https://www.instagram.com/{'reel' if typ == 'reel' else 'p'}/{code}/",
        "typ": typ,
        "autor": user.get("username") or "",
        "owner_id": str(user.get("pk") or user.get("id") or ""),
        "datum": datetime.fromtimestamp(int(m.get("taken_at") or 0), timezone.utc).replace(microsecond=0).isoformat(),
        "caption": caption,
        "hashtags": [w[1:].lower() for w in caption.split() if w.startswith("#") and len(w) > 1],
        "likes": m.get("like_count"),
        "kommentare": m.get("comment_count"),
        "aufrufe": (m.get("play_count") or m.get("view_count")) if typ in {"reel", "video"} else None,
        "werbung": bool(m.get("is_paid_partnership") or m.get("sponsor_tags")) or _werbung_im_text(caption),
        "ort": ort,
        "angeheftet": bool(m.get("timeline_pinned_user_ids")),
        "alt_text": m.get("accessibility_caption") or "",
    }


KONTOSUCHE_WEGE = ("account_serp", "topsearch_flat", "users_search")


def _kontosuche_anfrage(weg: str, begriff: str) -> dict:
    if weg == "account_serp":
        return _mobil("fbsearch/account_serp/", params={"search_surface": "account_serp", "timezone_offset": 3600,
                                                        "query": begriff})
    if weg == "topsearch_flat":
        return _mobil("fbsearch/topsearch_flat/", params={"search_surface": "top_search_page", "context": "blended",
                                                          "timezone_offset": 3600, "count": 30, "query": begriff})
    return _mobil("users/search/", params={"search_surface": "user_search_page", "timezone_offset": 3600,
                                           "count": 30, "q": begriff})


def _konten_aus(daten: dict) -> list[dict]:
    roh = list(daten.get("users") or [])
    for e in daten.get("list") or []:                     # topsearch_flat: gemischte Liste
        if isinstance(e, dict) and isinstance(e.get("user"), dict):
            roh.append(e["user"])
    out, gesehen = [], set()
    for u in roh:
        u = u.get("user") if isinstance(u.get("user"), dict) else u
        name = (u.get("username") or "").lower()
        if name and name not in gesehen:
            gesehen.add(name)
            out.append({"username": name, "owner_id": str(u.get("pk") or u.get("id") or ""),
                        "voller_name": u.get("full_name") or "", "privat": bool(u.get("is_private"))})
    return out


def konten_suchen(begriff: str, *, protokoll: list | None = None) -> list[dict]:
    """Instagram-Kontosuche (Mobil-Schnittstelle). Probiert die Wege, der zuletzt erfolgreiche zuerst."""
    zuletzt = db.meta_hole("ig_kontosuche_weg", "")
    fehler = []
    for weg in sorted(KONTOSUCHE_WEGE, key=lambda w: w != zuletzt):
        pacing.warte()
        try:
            with fehlerbehandlung():
                daten = _kontosuche_anfrage(weg, begriff)
        except (pacing.Gesperrt, pacing.Angehalten, NichtAngemeldet):
            raise
        except Exception as e:  # noqa: BLE001 - ein Weg kaputt: nächsten probieren, aber protokollieren
            fehler.append(f"{weg}: {type(e).__name__} {str(e)[:120]}")
            continue
        konten = _konten_aus(daten)
        if protokoll is not None:
            protokoll.append(f"{weg}: {len(konten)} Accounts (Schlüssel: {', '.join(sorted(daten)[:8])})")
        if konten:
            if weg != zuletzt:
                db.meta_setze("ig_kontosuche_weg", weg)
            return konten
        fehler.append(f"{weg}: leer")
    if protokoll is not None:
        protokoll.extend(f for f in fehler if not f.endswith(": leer"))
    db.log(f"Kontosuche „{begriff}“ ohne Ergebnis: " + "; ".join(fehler), "warnung")
    return []


def diagnose(ort: str) -> list[str]:
    """Testanfragen für den Lokal-Finder über die eingestellte Quelle (instagrapi, HikerAPI oder Websuche)."""
    from .. import einstellungen as e
    from ..module import lokal
    quelle = lokal.quelle_waehlen(e.lade()["lokal"])
    if quelle is not None:
        return quelle.diagnose(ort)
    return _diagnose_sitzung(ort)


def _diagnose_sitzung(ort: str) -> list[str]:
    """Testanfragen für den Lokal-Finder: Kontosuche (bis zu 3 Wege) und eine Profilprüfung bei Instagram,
    dazu die Websuche über die Spürnase (ohne Instagram)."""
    from . import web
    zeilen = []
    try:
        wege: list[str] = []
        konten = konten_suchen(ort, protokoll=wege)
        zeilen += [f"Kontosuche {w}" for w in wege]
        zeilen.append(f"Kontosuche {ort}: {len(konten)} Accounts")
        if konten:
            try:
                profil(konten[0]["username"])
                zeilen.append("Profilprüfung: klappt (Follower, Bio, Kategorie gelesen)")
            except (pacing.Gesperrt, pacing.Angehalten, NichtAngemeldet):
                raise
            except Exception as e:  # noqa: BLE001
                zeilen.append(f"Profilprüfung: Fehler {type(e).__name__}: {str(e)[:200]}")
    except pacing.Gesperrt:
        zeilen.append("Instagram drosselt: Test abgebrochen.")
        return zeilen
    bericht: list[str] = []
    namen = web.instagram_profile_suchen(ort, bericht=bericht, ohne_cache=True)
    zeilen += [f"Websuche {b}" for b in bericht]
    zeilen.append(f"Websuche {ort}: {len(namen)} Instagram-Profile"
                  + ("" if web.spuernase_da() else " (Spürnase fehlt)"))
    return zeilen
