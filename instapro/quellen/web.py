"""Webseiten, Bio-Links und Kurz-URLs über die Spürnase (SSRF-Schutz, jeder Redirect geprüft).

Ist die Spürnase nicht installiert, gibt es einen einfachen Rückfall über requests, der nur
öffentliche http(s)-Ziele zulässt. Die Spürnase-Regeln gelten: keine Logins, keine Cookies.
"""
from __future__ import annotations

import ipaddress
import re
import socket
from urllib.parse import urlsplit

from .. import db
from ..links import bereinige

MAX_BYTES = 5 * 1024 * 1024


def spuernase_da() -> bool:
    try:
        import spuernase  # noqa: F401
        return True
    except ImportError:
        return False


def _oeffentlich(url: str) -> None:
    """Rückfall-Prüfung: nur http(s) und nur öffentliche Adressen."""
    t = urlsplit(url)
    if t.scheme not in {"http", "https"} or not t.hostname:
        raise ValueError(f"Nicht erlaubtes Ziel: {url}")
    for info in socket.getaddrinfo(t.hostname, t.port or (443 if t.scheme == "https" else 80)):
        ip = ipaddress.ip_address(info[4][0])
        if not ip.is_global:
            raise ValueError(f"Nicht öffentliches Ziel: {t.hostname}")


def aufloesen(url: str) -> str:
    """Folgt Weiterleitungen (Kurz-URLs, linktr.ee-Weiterleitung) und gibt das Ziel zurück."""
    schluessel = f"aufloesen:{url}"
    if (treffer := db.cache_hole(schluessel, 30 * db.TAG)) is not None:
        return treffer
    ziel = url
    try:
        if spuernase_da():
            from spuernase import net
            ziel = net.fetch(url, max_bytes=256 * 1024, timeout=15, raise_for_status=False).url
        else:
            import requests
            s = requests.Session()
            aktuell = url
            for _ in range(8):
                _oeffentlich(aktuell)
                r = s.get(aktuell, allow_redirects=False, timeout=15, stream=True)
                r.close()
                if r.is_redirect and r.headers.get("location"):
                    from urllib.parse import urljoin
                    aktuell = urljoin(aktuell, r.headers["location"])
                    continue
                break
            ziel = aktuell
    except Exception as e:  # noqa: BLE001
        db.log(f"Kurz-URL nicht auflösbar: {url} ({e})", "warnung")
        return url
    ziel = bereinige(ziel)
    db.cache_setze(schluessel, ziel)
    return ziel


def lies(url: str, *, max_zeichen: int = 30000) -> dict:
    """Liest eine Seite. Ergebnis: {url, titel, text, links: [url, ...], fehler}."""
    schluessel = f"lies:{url}"
    if (treffer := db.cache_hole(schluessel, 7 * db.TAG)) is not None:
        return treffer
    out = {"url": url, "titel": "", "text": "", "links": [], "fehler": ""}
    try:
        if spuernase_da():
            from spuernase.core import read
            env = read(url, max_chars=max_zeichen, links=True)
            if env.get("ok") and env.get("items"):
                it = env["items"][0]
                out.update(url=it.get("url") or url, titel=it.get("title") or "", text=it.get("text") or "")
                out["links"] = [l["url"] if isinstance(l, dict) else str(l) for l in (it.get("links") or [])]
            else:
                out["fehler"] = ((env.get("error") or {}).get("message") or "nicht lesbar")[:300]
        else:
            import requests
            from bs4 import BeautifulSoup
            _oeffentlich(url)
            r = requests.get(url, timeout=20, headers={"User-Agent": "Mozilla/5.0 Instapro"})
            if r.is_redirect or r.url != url:
                _oeffentlich(r.url)
            html = r.content[:MAX_BYTES].decode(r.encoding or "utf-8", errors="replace")
            soup = BeautifulSoup(html, "html.parser")
            out["titel"] = (soup.title.string or "").strip() if soup.title else ""
            out["links"] = [a["href"] for a in soup.find_all("a", href=True) if a["href"].startswith("http")]
            for s in soup(["script", "style", "noscript"]):
                s.decompose()
            out["text"] = soup.get_text("\n", strip=True)[:max_zeichen]
    except Exception as e:  # noqa: BLE001
        out["fehler"] = str(e)[:300]
    if not out["fehler"]:
        db.cache_setze(schluessel, out)
    return out


def youtube_text(url: str) -> dict:
    """Titel, Beschreibung und Untertitel eines YouTube-Videos über den Spürnase-Adapter."""
    if not spuernase_da():
        return {"titel": "", "text": "", "fehler": "Spürnase nicht installiert"}
    try:
        from spuernase.adapters import youtube
        doc = youtube(url, 60)
        meta = doc.get("meta") or {}
        return {"titel": meta.get("title") or "", "text": doc.get("text") or "", "fehler": "",
                "hat_untertitel": bool(meta.get("has_transcript"))}
    except Exception as e:  # noqa: BLE001
        return {"titel": "", "text": "", "fehler": str(e)[:300]}


# Pfade auf instagram.com, die keine Profile sind
_KEINE_PROFILE = {"p", "reel", "reels", "tv", "explore", "stories", "accounts", "about", "developer", "legal",
                  "directory", "web", "popular", "direct", "emails", "challenge", "privacy", "help", "session",
                  "locations", "tags", "topics", "s", "ar", "api", "graphql", "static", "data"}
_PROFIL_URL = re.compile(r"instagram\.com/([A-Za-z0-9._]{1,30})(?:/|\?|#|$)", re.I)
_PROFIL_TITEL = re.compile(r"\(@([A-Za-z0-9._]{1,30})\)")


def profilnamen(treffer: list[dict]) -> list[str]:
    """Benutzernamen aus Suchtreffern (URL instagram.com/<name>/ oder Titel „Name (@name)“)."""
    namen: list[str] = []
    for t in treffer:
        kandidaten = []
        m = _PROFIL_URL.search(t.get("url") or "")
        if m:
            kandidaten.append(m.group(1))
        kandidaten += _PROFIL_TITEL.findall(t.get("title") or t.get("titel") or "")
        for k in kandidaten:
            k = k.lower().rstrip(".")
            if k and k not in _KEINE_PROFILE and not k.startswith("_") and k not in namen:
                namen.append(k)
    return namen


def instagram_profile_suchen(begriff: str, limit: int = 30, *, bericht: list | None = None,
                             ohne_cache: bool = False) -> list[str]:
    """Sucht im Web (Spürnase, ohne Login) nach Instagram-Profilen zu einem Begriff.

    Zwei Anfragen: mit site:instagram.com und als „<begriff> instagram“ (Treffer danach gefiltert),
    weil manche Suchdienste den site:-Operator ignorieren oder leer antworten."""
    schluessel = f"websuche_ig:{begriff.lower()}"
    if not ohne_cache and (treffer := db.cache_hole(schluessel, 7 * db.TAG)) is not None:
        return treffer
    if not spuernase_da():
        db.log("Websuche nicht möglich: Spürnase ist nicht installiert (installieren.ps1 erneut ausführen).",
               "warnung")
        return []
    from spuernase.search import search
    namen: list[str] = []
    fehler = []
    for frage, site in ((begriff, "instagram.com"), (f"{begriff} instagram", None)):
        env = search(frage, sources="web", site=site, limit=limit, lang="de")
        quellen = ", ".join(f"{a.get('source')}={a.get('result')}" for a in env.get("attempts") or [])
        # Ab Spürnase 0.6.0 stehen Treffer mit gleichem Titel von anderen Seiten unter "duplicates"
        items = [x for t in env.get("items") or [] for x in (t, *(t.get("duplicates") or []))]
        if site is None:
            items = [t for t in items if "instagram.com" in (t.get("url") or "")]
        gefunden = profilnamen(items)
        if bericht is not None:
            text = f"„{frage}“{' (site)' if site else ''}: {len(gefunden)} Profile"
            if not env.get("ok"):
                text += f", Fehler {((env.get('error') or {}).get('message') or '?')}"
            bericht.append(text + (f" [{quellen}]" if quellen else ""))
        if not env.get("ok"):
            fehler.append(f"{frage}: {((env.get('error') or {}).get('message') or 'unbekannt')} [{quellen}]")
        namen += [n for n in gefunden if n not in namen]
    if not namen and fehler:
        db.log("Websuche ohne Instagram-Profile: " + "; ".join(fehler), "warnung")
    db.cache_setze(schluessel, namen)
    return namen
