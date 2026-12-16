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
from typing import Any, Iterator

from .. import db, einstellungen, pacing

_loader = None


class NichtAngemeldet(RuntimeError):
    pass


class NichtGefunden(RuntimeError):
    pass


def session_datei(name: str):
    return einstellungen.pfad("session", f"{name.lower()}.json")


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
    import instaloader
    return instaloader.Instaloader(
        quiet=True, download_pictures=False, download_videos=False, download_video_thumbnails=False,
        download_geotags=False, download_comments=False, save_metadata=False, compress_json=False,
        max_connection_attempts=1, request_timeout=60, fatal_status_codes=[400, 401, 429],
        sleep=True,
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
        pacing.warte()
        with fehlerbehandlung():
            return loader().test_login()
    except (NichtAngemeldet, pacing.Gesperrt):
        return None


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
        if "429" in text or "401" in text or "Please wait" in text:
            pacing.sperre(grund=text[:200])
            raise pacing.Gesperrt(pacing.gesperrt_bis()) from e
        raise
    except ex.LoginRequiredException as e:
        raise NichtAngemeldet("Instagram verlangt eine Anmeldung. Session abgelaufen?") from e
    except (ex.ProfileNotExistsException, ex.QueryReturnedNotFoundException) as e:
        raise NichtGefunden(str(e)) from e
    except ex.ConnectionException as e:
        text = str(e)
        if any(s in text for s in ("429", "401", "Please wait", "rate limit")):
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

def post(shortcode: str, *, mit_medien: bool = True, kommentare: int = 0) -> dict:
    import instaloader
    L = loader()
    pacing.warte()
    with fehlerbehandlung():
        p = instaloader.Post.from_shortcode(L.context, shortcode)
        d = post_zu_dict(p, mit_medien=mit_medien)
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


# Instagram hat die Ortssuche mehrfach umgezogen. Wir probieren die Wege der Reihe nach und merken uns,
# welcher zuletzt Orte geliefert hat. Jeder Weg ist genau eine Anfrage mit Pause davor.
ORTSUCHE_WEGE = ("topsearch_alt", "topsearch_api", "fbsearch_places")


def _orte_aus(daten: dict) -> list[dict]:
    """Liest Orte aus einer Antwort von topsearch ('places') oder fbsearch/places ('items')."""
    out = []
    for eintrag in (daten.get("places") or []) + (daten.get("items") or []):
        place = eintrag.get("place") or eintrag
        loc = place.get("location") or {}
        pk = loc.get("pk") or loc.get("facebook_places_id") or loc.get("id")
        if not pk:
            continue
        out.append({"id": str(pk), "name": loc.get("name") or place.get("title", ""),
                    "slug": place.get("slug"), "lat": loc.get("lat"), "lng": loc.get("lng")})
    return out


def _ortsuche_anfrage(L, weg: str, name: str) -> dict:
    if weg == "topsearch_alt":
        return L.context.get_json("web/search/topsearch/",
                                  {"context": "blended", "query": name, "include_reel": False, "__a": 1})
    if weg == "topsearch_api":
        return L.context.get_json("api/v1/web/search/topsearch/", {"context": "place", "query": name})
    return L.context.get_iphone_json("api/v1/fbsearch/places/", {"query": name, "count": 20})


def orte_suchen(name: str) -> list[dict]:
    """Instagram-Orte zu einem Ortsnamen. Probiert die bekannten Suchwege, bis einer Orte liefert."""
    L = loader()
    zuletzt = db.meta_hole("ig_ortsuche_weg", "")
    wege = sorted(ORTSUCHE_WEGE, key=lambda w: w != zuletzt)
    fehler = []
    for weg in wege:
        pacing.warte()
        try:
            with fehlerbehandlung():
                orte = _orte_aus(_ortsuche_anfrage(L, weg, name))
        except NichtGefunden as e:
            fehler.append(f"{weg}: nicht gefunden ({str(e)[:80]})")
            continue
        except (pacing.Gesperrt, NichtAngemeldet):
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


def diagnose(ort: str) -> list[str]:
    """Wenige Testanfragen (je eine pro Weg), um zu sehen, was Instagram für die Sitzung liefert."""
    from .. import geo
    L = loader()
    zeilen = []
    gefunden: list[dict] = []
    for weg in ORTSUCHE_WEGE:
        pacing.warte()
        try:
            with fehlerbehandlung():
                daten = _ortsuche_anfrage(L, weg, ort)
            orte = _orte_aus(daten)
            zeilen.append(f"Ortssuche {weg}: {len(orte)} Orte (Schlüssel: {', '.join(sorted(daten)[:8])})")
            gefunden = gefunden or orte
        except pacing.Gesperrt:
            zeilen.append("Instagram drosselt: Test abgebrochen.")
            return zeilen
        except Exception as e:  # noqa: BLE001
            zeilen.append(f"Ortssuche {weg}: Fehler {type(e).__name__}: {str(e)[:160]}")
    if gefunden:
        o = gefunden[0]
        try:
            post = naechster(ort_posts(o["id"]))
            zeilen.append(f"Posts am Ort {o['name']} ({o['id']}): " + ("mindestens einer" if post else "keine"))
        except pacing.Gesperrt:
            zeilen.append("Instagram drosselt: Test abgebrochen.")
            return zeilen
        except Exception as e:  # noqa: BLE001
            zeilen.append(f"Posts am Ort: Fehler {type(e).__name__}: {str(e)[:160]}")
    tag = geo.hashtag_fuer(ort)
    try:
        post = naechster(hashtag_posts(tag))
        zeilen.append(f"Hashtag #{tag}: " + ("mindestens ein Post" if post else "keine Posts"))
    except pacing.Gesperrt:
        zeilen.append("Instagram drosselt: Test abgebrochen.")
    except Exception as e:  # noqa: BLE001
        zeilen.append(f"Hashtag #{tag}: Fehler {type(e).__name__}: {str(e)[:160]}")
    return zeilen


def ort_posts(ort_id: str):
    L = loader()
    pacing.warte()
    with fehlerbehandlung():
        return L.get_location_posts(ort_id)


def hashtag_posts(tag: str):
    import instaloader
    L = loader()
    pacing.warte()
    with fehlerbehandlung():
        return instaloader.Hashtag.from_name(L.context, tag).get_posts_resumable()
