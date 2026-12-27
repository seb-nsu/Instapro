"""Links erkennen und aufräumen: Plattform-Links (Instagram, TikTok, YouTube) und GitHub-Repos.

Nur Textarbeit, kein Netz. Kurz-URLs löst `quellen.web.aufloesen` auf.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import parse_qs, unquote, urlencode, urlsplit, urlunsplit

URL_RE = re.compile(r"https?://[^\s<>\"'()\[\]{}]+", re.I)

TRACKING = {"igsh", "igshid", "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
            "si", "feature", "fbclid", "gclid", "_t", "_r", "is_from_webapp", "sender_device", "ref"}

KURZ_DOMAINS = {"bit.ly", "t.co", "tinyurl.com", "buff.ly", "ow.ly", "lnkd.in", "rebrand.ly", "is.gd",
                "cutt.ly", "shorturl.at", "linktr.ee", "vm.tiktok.com", "vt.tiktok.com", "youtu.be",
                "l.instagram.com", "goo.gl", "dub.sh", "t.ly", "beacons.ai", "lnk.bio", "bio.link"}


@dataclass(frozen=True)
class Ziel:
    """Ein erkannter Eingabe-Link."""
    plattform: str      # instagram | tiktok | youtube | github | web
    art: str            # post | reel | account | video | repo | seite
    kennung: str        # Shortcode, Benutzername, Video-ID, besitzer/repo oder URL
    url: str            # bereinigte URL


def urls_in(text: str) -> list[str]:
    """Alle URLs aus Text, in Reihenfolge, ohne Doppelte, Satzzeichen am Ende entfernt."""
    gesehen, out = set(), []
    for m in URL_RE.finditer(text or ""):
        u = m.group(0).rstrip(".,;:!?…")
        if u not in gesehen:
            gesehen.add(u)
            out.append(u)
    return out


def entferne_weiterleitung(url: str) -> str:
    """Google-, Instagram- und Facebook-Weiterleitungen (`?url=` / `?u=` / `?q=`) auspacken."""
    for _ in range(3):
        teile = urlsplit(url)
        host = (teile.hostname or "").lower()
        if (host.endswith("google.com") and teile.path == "/url") or host in {
                "l.instagram.com", "l.facebook.com", "lm.facebook.com"}:
            q = parse_qs(teile.query)
            ziel = (q.get("url") or q.get("u") or q.get("q") or [""])[0]
            if ziel.startswith("http"):
                url = unquote(ziel)
                continue
        break
    return url


def bereinige(url: str) -> str:
    """Weiterleitungen auspacken, Tracking-Parameter und Fragment entfernen."""
    url = entferne_weiterleitung(url.strip())
    teile = urlsplit(url)
    q = [(k, v) for k, vs in parse_qs(teile.query, keep_blank_values=True).items() for v in vs
         if k.lower() not in TRACKING]
    host = (teile.hostname or "").lower()
    if host.startswith("m."):
        host = host[2:]
    return urlunsplit(("https", host, teile.path, urlencode(q), ""))


def ist_kurz(url: str) -> bool:
    return (urlsplit(url).hostname or "").lower().removeprefix("www.") in KURZ_DOMAINS


_IG_RESERVIERT = {"p", "reel", "reels", "tv", "explore", "stories", "accounts", "direct", "about", "legal",
                  "developer", "web", "challenge", "s"}


def erkenne(url: str) -> Ziel | None:
    """Ordnet einen Link einer Plattform zu. Gibt None zurück, wenn es kein http(s)-Link ist."""
    if not re.match(r"https?://", url or "", re.I):
        return None
    url = bereinige(url)
    t = urlsplit(url)
    host = (t.hostname or "").removeprefix("www.")
    pfad = [p for p in t.path.split("/") if p]

    if host in {"instagram.com", "instagr.am"}:
        if len(pfad) >= 2 and pfad[0] in {"p", "reel", "reels", "tv"}:
            art = "post" if pfad[0] == "p" else "reel"
            return Ziel("instagram", art, pfad[1], f"https://www.instagram.com/{pfad[0].rstrip('s')}/{pfad[1]}/")
        if len(pfad) >= 3 and pfad[1] in {"p", "reel"}:          # /<user>/p/<code>/
            return Ziel("instagram", "post" if pfad[1] == "p" else "reel", pfad[2],
                        f"https://www.instagram.com/{pfad[1]}/{pfad[2]}/")
        if pfad and pfad[0].lower() not in _IG_RESERVIERT and re.fullmatch(r"[A-Za-z0-9._]{1,30}", pfad[0]):
            name = pfad[0].lower()
            return Ziel("instagram", "account", name, f"https://www.instagram.com/{name}/")
        return Ziel("web", "seite", url, url)

    if host.endswith("tiktok.com"):
        m = re.search(r"/@([^/]+)/(?:video|photo)/(\d+)", t.path)
        if m:
            return Ziel("tiktok", "video", m.group(2), f"https://www.tiktok.com/@{m.group(1)}/video/{m.group(2)}")
        m = re.match(r"/@([^/]+)/?$", t.path)
        if m:
            return Ziel("tiktok", "account", m.group(1).lower(), f"https://www.tiktok.com/@{m.group(1)}")
        return Ziel("tiktok", "video", url, url)                  # vm.tiktok.com u. ä.: erst auflösen

    if host in {"youtube.com", "youtu.be", "music.youtube.com"}:
        vid = None
        if host == "youtu.be" and pfad:
            vid = pfad[0]
        elif pfad[:1] in (["shorts"], ["live"], ["embed"]) and len(pfad) > 1:
            vid = pfad[1]
        elif pfad[:1] == ["watch"]:
            vid = (parse_qs(t.query).get("v") or [None])[0]
        if vid:
            return Ziel("youtube", "video", vid, f"https://www.youtube.com/watch?v={vid}")
        if pfad and (pfad[0].startswith("@") or pfad[0] in {"c", "channel", "user"}):
            return Ziel("youtube", "account", "/".join(pfad[:2] if not pfad[0].startswith("@") else pfad[:1]),
                        f"https://www.youtube.com/{'/'.join(pfad[:2] if not pfad[0].startswith('@') else pfad[:1])}")
        return Ziel("web", "seite", url, url)

    repos = github_repos(url)
    if repos:
        r = repos[0]
        return Ziel("github", "repo", r.full_name, f"https://github.com/{r.full_name}")
    return Ziel("web", "seite", url, url)


# ------------------------------------------------------------------ GitHub ----

@dataclass(frozen=True)
class RepoFund:
    full_name: str      # besitzer/repo, klein geschrieben
    anzeige: str        # wie gefunden
    stufe: int          # 1 sicherer Link ... 4 unsicher
    ohne_domain: bool = False


# Pfade unter github.com, die keine Besitzer sind
GH_KEIN_BESITZER = {"topics", "sponsors", "orgs", "marketplace", "features", "explore", "settings", "about",
                    "collections", "trending", "login", "join", "pricing", "enterprise", "apps", "site",
                    "security", "readme", "customer-stories", "team", "notifications", "new", "search",
                    "issues", "pulls", "codespaces", "events", "github-copilot", "resources", "solutions",
                    "contact", "organizations", "users", "nonprofit", "education", "premium-support", "copilot",
                    "dashboard", "stars", "watching", "home", "logout", "signup"}
GH_KEIN_REPO = {"followers", "following", "repositories", "projects", "packages", "stars", "sponsors"}

_NAME = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})"
_REPO = r"[A-Za-z0-9._-]{1,100}"

# github.com/owner/repo (auch mit Leerzeichen/Fehlern aus OCR: "github . com", "githubcom", "g1thub")
GH_URL_RE = re.compile(
    rf"(?:https?://)?(?:www\.)?(?:github|g[i1l]thub)\s?[.,·]?\s?com\s?/\s?({_NAME})\s?/\s?({_REPO})", re.I)
GH_IO_RE = re.compile(rf"(?:https?://)?({_NAME})\.github\.io/({_REPO})", re.I)
GH_RAW_RE = re.compile(rf"(?:https?://)?(?:raw\.githubusercontent\.com|gist\.github\.com)/({_NAME})/({_REPO})",
                       re.I)
# besitzer/repo ohne Domain, nur in OCR- oder Audiotext und nur mit eindeutiger Form
OHNE_DOMAIN_RE = re.compile(rf"(?<![\w/.@-])({_NAME})/({_REPO})(?![\w/])")

_DATEIENDUNG = re.compile(r"\.(png|jpe?g|gif|webp|svg|mp4|pdf|html?|md|txt|zip)$", re.I)
_ZAHLENBRUCH = re.compile(r"^\d+$")


def _repo_name_saeubern(repo: str) -> str:
    repo = repo.rstrip(".,;:!?)…'\"")
    repo = re.sub(r"\.git$", "", repo, flags=re.I)
    return repo


def _gueltig(besitzer: str, repo: str) -> bool:
    if besitzer.lower() in GH_KEIN_BESITZER or repo.lower() in GH_KEIN_REPO:
        return False
    if not repo or repo in {".", ".."} or _DATEIENDUNG.search(repo):
        return False
    return True


_PREIS = re.compile(r"\d+(?:[.,]\d+)?[km]?$", re.I)
_ZEITEN = {"month", "mo", "year", "yr", "week", "day", "hour", "hr", "monat", "jahr", "woche", "tag", "stunde"}


def github_repos(text: str, *, ocr: bool = False) -> list[RepoFund]:
    """Findet GitHub-Repos in Text. `ocr=True` erlaubt OCR-Fehler und `besitzer/repo` ohne Domain (Stufe 4)."""
    if not text:
        return []
    text = entferne_weiterleitung(text) if text.startswith("http") else text
    funde: dict[str, RepoFund] = {}

    def neu(besitzer: str, repo: str, stufe: int, ohne_domain: bool = False) -> None:
        repo = _repo_name_saeubern(repo)
        if not _gueltig(besitzer, repo):
            return
        key = f"{besitzer}/{repo}".lower()
        alt = funde.get(key)
        if alt is None or stufe < alt.stufe:
            funde[key] = RepoFund(key, f"{besitzer}/{repo}", stufe, ohne_domain)

    for u in urls_in(text):
        u = entferne_weiterleitung(u)
        for m in GH_URL_RE.finditer(u):
            neu(m.group(1), m.group(2), 1)
        for m in GH_RAW_RE.finditer(u):
            neu(m.group(1), m.group(2), 1)
        for m in GH_IO_RE.finditer(u):
            neu(m.group(1), m.group(2), 2)
    for m in GH_URL_RE.finditer(text):
        exakt = re.match(r"(?:https?://)?(?:www\.)?github\.com/", m.group(0), re.I)
        neu(m.group(1), m.group(2), 2 if exakt else 3)
    for m in GH_IO_RE.finditer(text):
        neu(m.group(1), m.group(2), 2)
    if ocr:
        for m in OHNE_DOMAIN_RE.finditer(text):
            b, r = m.group(1), m.group(2)
            if _PREIS.match(b) and r.lower() in _ZEITEN:
                continue                                  # „$10K/month“
            if _ZAHLENBRUCH.match(b) or _ZAHLENBRUCH.match(r) or len(r) < 2:
                continue                                  # 1/2, 24/7 usw.
            if f"{b}/{r}".lower() not in funde:
                neu(b, r, 4, ohne_domain=True)
    return list(funde.values())


def github_besitzer_link(url: str) -> str | None:
    """`github.com/<name>` ohne Repo: Benutzer- oder Organisationsseite (für Bio-Links)."""
    t = urlsplit(bereinige(url))
    if (t.hostname or "").removeprefix("www.") != "github.com":
        return None
    pfad = [p for p in t.path.split("/") if p]
    if len(pfad) == 1 and pfad[0].lower() not in GH_KEIN_BESITZER:
        return pfad[0]
    if len(pfad) == 2 and pfad[0].lower() == "orgs":
        return pfad[1]
    return None


def eingaben_aus_text(text: str) -> list[str]:
    """Zerlegt eingefügten Text oder Dateiinhalt in einzelne Eingaben (URLs oder @namen)."""
    out = urls_in(text)
    for zeile in (text or "").splitlines():
        z = zeile.strip()
        if re.fullmatch(r"@[A-Za-z0-9._]{1,30}", z):
            out.append(f"https://www.instagram.com/{z[1:]}/")
    return list(dict.fromkeys(out))
