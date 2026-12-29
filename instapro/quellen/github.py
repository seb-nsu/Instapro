"""GitHub-API: Repo-Daten prüfen, Stern setzen und den Eingang (Issues in `instatool-eingang`) lesen.

Das Token liegt in der Windows-Anmeldeinformationsverwaltung (geheim.hole("github_token")).
Es braucht: Lesen öffentlicher Repos, „Starring“ (Stern-Knopf) und „Issues: lesen/schreiben“ im Eingangs-Repo.
"""
from __future__ import annotations

import difflib
import time

import requests

from .. import db, geheim

API = "https://api.github.com"


class GitHubFehler(RuntimeError):
    pass


def _kopf() -> dict:
    h = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
         "User-Agent": "Instapro"}
    token = geheim.hole("github_token")
    if token:
        h["Authorization"] = f"Bearer {token}"
    return h


def anfrage(methode: str, pfad: str, **kw) -> requests.Response:
    for versuch in range(3):
        r = requests.request(methode, API + pfad, headers=_kopf(), timeout=30, **kw)
        if r.status_code in (403, 429) and r.headers.get("x-ratelimit-remaining") == "0":
            warte = max(5, int(r.headers.get("x-ratelimit-reset", time.time() + 60)) - int(time.time()))
            if warte > 900:
                raise GitHubFehler(f"GitHub-Limit erreicht, wieder frei in {warte // 60} min")
            db.log(f"GitHub-Limit erreicht, warte {warte} s", "warnung")
            time.sleep(warte)
            continue
        if r.status_code >= 500 and versuch < 2:
            time.sleep(3 * (versuch + 1))
            continue
        return r
    return r


def repo_daten(full_name: str) -> dict | None:
    """Metadaten eines Repos oder None, wenn es nicht existiert. Folgt Umbenennungen."""
    schluessel = f"gh:{full_name.lower()}"
    if (treffer := db.cache_hole(schluessel, 7 * db.TAG)) is not None:
        return treffer or None
    r = anfrage("GET", f"/repos/{full_name}")
    if r.status_code == 404:
        db.cache_setze(schluessel, {})
        return None
    if r.status_code != 200:
        raise GitHubFehler(f"GitHub {r.status_code} für {full_name}")
    j = r.json()
    d = {
        "full_name": j["full_name"], "github_id": j["id"], "url": j["html_url"],
        "beschreibung": j.get("description") or "", "sterne": j.get("stargazers_count") or 0,
        "sprache": j.get("language") or "", "lizenz": (j.get("license") or {}).get("spdx_id") or "",
        "topics": j.get("topics") or [], "archiviert": bool(j.get("archived")), "fork": bool(j.get("fork")),
        "letzter_push": j.get("pushed_at") or "",
    }
    db.cache_setze(schluessel, d)
    return d


_AEHNLICHE_ZEICHEN = str.maketrans({"0": "o", "1": "l", "i": "l", "5": "s", "8": "b", "-": "", "_": "", ".": ""})


def _aehnlichkeit(gelesen: str, name: str) -> float:
    """0 bis 1. Verwechslungen aus der Texterkennung (0/o, 1/l/i, rn/m) zählen nicht; das Repo zählt mehr."""
    def teile(x: str) -> list[str]:
        return [t.lower().translate(_AEHNLICHE_ZEICHEN).replace("rn", "m") for t in x.split("/", 1)]
    (b1, r1), (b2, r2) = teile(gelesen), teile(name)
    return (0.4 * difflib.SequenceMatcher(None, b1, b2).ratio()
            + 0.6 * difflib.SequenceMatcher(None, r1, r2).ratio())


def _suche(q: str) -> list[dict]:
    r = anfrage("GET", "/search/repositories", params={"q": q, "per_page": 30})
    if r.status_code == 422:                        # den gelesenen Besitzer gibt es nicht
        return []
    if r.status_code != 200:
        raise GitHubFehler(f"GitHub-Suche: {r.status_code}")
    return r.json().get("items") or []


def aehnliche(full_name: str, hoechstens: int = 5) -> list[dict]:
    """Repos, die so ähnlich heißen wie ein (wohl verlesener) Name. Nur Vorschläge, beste zuerst."""
    schluessel = f"gh_aehnlich:{full_name.lower()}"
    if (treffer := db.cache_hole(schluessel, 7 * db.TAG)) is not None:
        return treffer
    besitzer, repo = full_name.split("/", 1)
    funde = {}
    for q in (f"{repo} in:name", f"user:{besitzer}"):
        for j in _suche(q):
            funde[j["full_name"].lower()] = {
                "full_name": j["full_name"], "beschreibung": (j.get("description") or "")[:200],
                "sterne": j.get("stargazers_count") or 0, "aehnlich": round(_aehnlichkeit(full_name, j["full_name"]), 2)}
    out = sorted((f for f in funde.values() if f["aehnlich"] >= 0.6), key=lambda f: (-f["aehnlich"], -f["sterne"]))
    db.cache_setze(schluessel, out[:hoechstens])
    return out[:hoechstens]


def stern(full_name: str, setzen: bool = True) -> bool:
    r = anfrage("PUT" if setzen else "DELETE", f"/user/starred/{full_name}")
    if r.status_code not in (204, 304):
        raise GitHubFehler(f"Stern nicht gesetzt ({r.status_code}). Hat das Token das Recht „Starring“?")
    return True


def hat_stern(full_name: str) -> bool:
    return anfrage("GET", f"/user/starred/{full_name}").status_code == 204


def token_pruefen() -> str:
    """Gibt den GitHub-Benutzernamen zurück oder wirft GitHubFehler."""
    r = anfrage("GET", "/user")
    if r.status_code != 200:
        raise GitHubFehler(f"Token ungültig ({r.status_code})")
    return r.json()["login"]


# ---------------------------------------------------------------- Eingang ----

def eingang_issues(repo: str) -> list[dict]:
    """Offene Issues im Eingangs-Repo (von der Telegram-Action angelegt)."""
    out, seite = [], 1
    while True:
        r = anfrage("GET", f"/repos/{repo}/issues", params={"state": "open", "per_page": 100, "page": seite,
                                                             "labels": "eingang"})
        if r.status_code != 200:
            raise GitHubFehler(f"Eingang nicht lesbar ({r.status_code}): {repo}")
        teil = [i for i in r.json() if "pull_request" not in i]
        out += [{"nr": i["number"], "titel": i["title"], "text": i.get("body") or "",
                 "erstellt": i["created_at"]} for i in teil]
        if len(r.json()) < 100:
            return out
        seite += 1


def eingang_schliessen(repo: str, nr: int, notiz: str = "") -> None:
    if notiz:
        anfrage("POST", f"/repos/{repo}/issues/{nr}/comments", json={"body": notiz[:2000]})
    r = anfrage("PATCH", f"/repos/{repo}/issues/{nr}", json={"state": "closed", "state_reason": "completed"})
    if r.status_code != 200:
        raise GitHubFehler(f"Issue {nr} nicht geschlossen ({r.status_code})")
