"""Modul 1: GitHub-Repos in Posts, Reels und Videos finden.

Quellen je Beitrag (je nach Modus):
- schnell:      Beschreibung, Links, Kommentare
- standard:     + Text im Bild/Video (OCR), Gesprochenes (Whisper), Bio-Link des Accounts
- vollstaendig: + verlinkte Webseiten lesen, mehr Kommentare

Gefundene Repos werden nur gespeichert und angezeigt, nie geklont oder ausgeführt.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .. import db, einstellungen, links, pacing
from ..links import Ziel
from ..quellen import ig_browser, instagram, video, web
from . import speicher

LINK_IN_BIO = re.compile(r"link\s*(in|im|in der|in my)?\s*(bio|profil)|👆|☝️|🔗\s*bio", re.I)
# „Comment "Python" for links“: Die Links gibt es nur per Direktnachricht, nicht im Beitrag oder in der Bio.
NUR_PER_DM = re.compile(r"(comment|kommentier\w*)\s+[\"“'„]?[\w-]+[\"”'“]?\s+(for|to get|und|for the)\b", re.I)

MAX_BILDER = 20            # so viele Bilder kann ein Instagram-Karussell höchstens haben
# So markierte ältere Ergebnisse stammen aus Läufen ohne Anmeldung: Bilder, Video, Ton und Kommentare fehlen.
NUR_BESCHREIBUNG = "ohne Anmeldung gelesen (nur Beschreibung)"


@dataclass
class Ergebnis:
    url: str
    repos: list[str] = field(default_factory=list)
    hinweise: list[str] = field(default_factory=list)

    def kurz(self) -> str:
        teile = [f"{len(self.repos)} Repo(s)"] + self.hinweise
        return "; ".join(teile)


def _cfg() -> dict:
    return einstellungen.lade()["github_finder"]


def _modus_flags(cfg: dict) -> dict:
    modus = cfg.get("modus", "standard")
    return {
        "ocr": modus in {"standard", "vollstaendig"} and cfg.get("ocr", True),
        "audio": modus in {"standard", "vollstaendig"} and cfg.get("audio", True),
        "bio": modus in {"standard", "vollstaendig"},
        "web": modus == "vollstaendig",
        "kommentare": int(cfg.get("kommentare", 5)) * (4 if modus == "vollstaendig" else 1),
    }


# ------------------------------------------------------------- Textsuche ----

class Sammler:
    """Sammelt Funde aus verschiedenen Texten eines Beitrags."""

    def __init__(self, url: str, plattform: str, autor: str):
        self.url, self.plattform, self.autor = url, plattform, autor
        self.funde: dict[tuple[str, str], dict] = {}

    def text(self, text: str, fundort: str, *, ocr: bool = False, zeit_s: float | None = None,
             mindest_stufe: int = 1) -> None:
        if not text:
            return
        for f in links.github_repos(text, ocr=ocr):
            stufe = max(f.stufe, mindest_stufe)
            key = (f.full_name, fundort)
            alt = self.funde.get(key)
            if alt is None or stufe < alt["stufe"]:
                self.funde[key] = {"repo": f.full_name, "fundort": fundort, "stufe": stufe, "zeit_s": zeit_s,
                                   "auszug": _auszug(text, f.anzeige)}

    def kurz_links(self, text: str, fundort: str) -> list[str]:
        """Löst Kurz-URLs im Text auf und prüft die Ziele. Gibt Nicht-GitHub-Ziele zurück."""
        andere = []
        for u in links.urls_in(text):
            u = links.entferne_weiterleitung(u)
            if links.github_repos(u):
                continue
            ziel = web.aufloesen(u) if links.ist_kurz(u) else u
            if links.github_repos(ziel):
                self.text(ziel, fundort)
            elif not any(h in ziel for h in ("instagram.com", "tiktok.com", "youtube.com", "facebook.com")):
                andere.append(ziel)
        return andere

    def speichern(self) -> list[str]:
        out = []
        for f in sorted(self.funde.values(), key=lambda x: x["stufe"]):
            name = speicher.repo_merken(f["repo"], inhalt_url=self.url, fundort=f["fundort"], stufe=f["stufe"],
                                        plattform=self.plattform, autor=self.autor, zeit_s=f["zeit_s"],
                                        auszug=f["auszug"])
            if name and name not in out:
                out.append(name)
        return out


def _auszug(text: str, treffer: str) -> str:
    i = text.lower().find(treffer.lower())
    if i < 0:
        return text[:160]
    return text[max(0, i - 80): i + len(treffer) + 80].replace("\n", " ")


def _medien_auswerten(s: Sammler, flags: dict, *, videos: list[str | Path] = (), bilder: list[str | Path] = (),
                      ytdlp_url: str | None = None) -> tuple[str, str]:
    """OCR und Whisper über Bilder und Videos (Adressen oder lokale Dateien). Gibt (ocr_text, transkript) zurück."""
    cfg = _cfg()
    ocr_teile, audio_teile = [], []
    if not (flags["ocr"] or flags["audio"]):
        return "", ""
    from ..analyse import audio, ocr
    if flags["ocr"]:
        for b in bilder[:MAX_BILDER]:
            try:
                if isinstance(b, Path):
                    inhalt = b.read_bytes()
                else:
                    import requests
                    r = requests.get(b, timeout=30)
                    r.raise_for_status()
                    inhalt = r.content
                t = ocr.lies_bild(inhalt)
                if t:
                    ocr_teile.append(t)
                    s.text(t, "ocr", ocr=True, mindest_stufe=2)
            except Exception as e:  # noqa: BLE001
                db.log(f"Bild nicht lesbar: {e}", "warnung")
    quellen = [("direkt", v) for v in videos[:5]] + ([("ytdlp", ytdlp_url)] if ytdlp_url else [])
    for art, v in quellen:
        with video.temp_ordner() as ordner:
            try:
                if isinstance(v, Path):
                    datei = v
                elif art == "direkt":
                    datei = video.lade_direkt(v, ordner / "video.mp4")
                else:
                    datei = video.lade_ytdlp(v, ordner)
            except Exception as e:  # noqa: BLE001
                db.log(f"Video nicht ladbar: {e}", "warnung")
                continue
            if not datei:
                continue
            if flags["ocr"]:
                abstand = float(cfg["frame_abstand_s"])
                if isinstance(v, Path):
                    abstand = min(abstand, 1.0)           # kurze Reels zeigen jeden Namen oft nur eine Sekunde
                for sek, t in ocr.lies_video(datei, abstand):
                    ocr_teile.append(f"[{sek:.0f}s] {t}")
                    s.text(t, "ocr", ocr=True, zeit_s=sek, mindest_stufe=2)
            if flags["audio"]:
                try:
                    saetze = audio.transkribiere(datei, cfg["whisper_modell"])
                except Exception as e:  # noqa: BLE001
                    db.log(f"Spracherkennung fehlgeschlagen: {e}", "warnung")
                    saetze = []
                for sek, t in saetze:
                    audio_teile.append(f"[{sek:.0f}s] {t}")
                ganz = " ".join(t for _, t in saetze)
                s.text(ganz, "audio", ocr=True, mindest_stufe=3)
    return "\n".join(ocr_teile), "\n".join(audio_teile)


def _webseiten(s: Sammler, urls: list[str]) -> str:
    teile = []
    for u in urls[:5]:
        seite = web.lies(u)
        if seite["fehler"]:
            continue
        teile.append(f"# {seite['titel']}\n{seite['text'][:5000]}")
        for l in seite["links"]:
            if links.github_repos(l):
                s.text(l, "web", mindest_stufe=3)
    return "\n\n".join(teile)


def _bio(s: Sammler, profil: dict) -> None:
    """Bio-Text und Bio-Link (auch Linktree u. ä.) eines Accounts nach Repos durchsuchen."""
    s.text(profil.get("bio", ""), "bio", mindest_stufe=2)
    link = profil.get("externer_link") or ""
    if not link:
        return
    ziel = web.aufloesen(link) if links.ist_kurz(link) else link
    if links.github_repos(ziel):
        s.text(ziel, "bio", mindest_stufe=2)
        return
    if links.github_besitzer_link(ziel):
        return                                          # nur ein Profil, kein bestimmtes Repo
    seite = web.lies(ziel)
    for l in seite["links"]:
        s.text(l, "bio", mindest_stufe=2)


# ---------------------------------------------------------- Einzelbeitrag ----

def instagram_ohne_konto(shortcode: str, *, quelle_url: str | None = None) -> Ergebnis:
    """Beitrag im Browser ohne Anmeldung lesen (Bilder, Video, Ton, Beschreibung). Der Zweit-Account bleibt außen vor."""
    with video.temp_ordner() as ordner:
        d = ig_browser.beitrag(shortcode, ordner)
        d["kommentar_liste"] = []
        erg = instagram_beitrag(shortcode, post_daten=d, quelle_url=quelle_url, ohne_konto=True)
    erg.hinweise.append("ohne Konto im Browser gelesen")
    return erg


def instagram_beitrag(shortcode: str, *, post_daten: dict | None = None, profil_cache: dict | None = None,
                      quelle_url: str | None = None, ohne_konto: bool = False) -> Ergebnis:
    cfg = _cfg()
    flags = _modus_flags(cfg)
    if ohne_konto:
        flags["bio"] = False                      # die Bio fragt Instagram mit dem Zweit-Account ab
    hinweise = []
    d = post_daten
    if d is None and cfg.get("erst_ohne_anmeldung", False):
        oeffentlich = _oeffentlich_lesen(shortcode)
        if oeffentlich and _reicht(oeffentlich["caption"]):
            d = oeffentlich                       # Repo steht schon in der Beschreibung: Zweit-Account schonen
            hinweise.append("ohne Anmeldung gelesen")
    if d is None:
        # Ohne Anmeldung gibt es weder Bilder noch Video, Ton oder Kommentare. NichtAngemeldet deshalb durchreichen:
        # der Auftrag bleibt wartend, statt nur mit der Beschreibung als fertig zu gelten.
        d = instagram.post(shortcode, mit_medien=True, kommentare=flags["kommentare"],
                           kommentare_wenn=_kommentare_noetig(cfg))
    if post_daten is not None and flags["kommentare"] and "kommentar_liste" not in d:
        d["kommentar_liste"] = []
    url = quelle_url or d["url"]
    s = Sammler(url, "instagram", d.get("autor", ""))
    s.text(d.get("caption", ""), "caption")
    s.text(d.get("alt_text", ""), "ocr", ocr=True, mindest_stufe=3)
    andere = s.kurz_links(d.get("caption", ""), "link")
    kommentar_text = []
    for k in d.get("kommentar_liste", []):
        fundort = "kommentar_autor" if k["vom_autor"] else "kommentar"
        s.text(k["text"], fundort, mindest_stufe=1 if k["vom_autor"] else 2)
        andere += s.kurz_links(k["text"], fundort) if k["vom_autor"] else []
        kommentar_text.append(f"{k['autor']}: {k['text']}")
    if d.get("seitentext"):                       # sichtbarer Text der Seite, enthält auch Kommentare
        seitentext = _nur_kommentare(d["seitentext"], d.get("caption", ""))
        s.text(seitentext, "kommentar", mindest_stufe=2)
        kommentar_text.append(seitentext)
    ocr_text, transkript = _medien_auswerten(s, flags, videos=d.get("videos", []), bilder=d.get("bilder", []))
    if flags["bio"] and d.get("autor") and _bio_lohnt(s, d.get("caption", ""), ocr_text, transkript):
        try:
            cache = profil_cache if profil_cache is not None else {}
            if d["autor"] not in cache:
                cache[d["autor"]] = _profil_mit_cache(d["autor"])
            _bio(s, cache[d["autor"]])
        except instagram.SitzungAbgelaufen:
            raise
        except (instagram.NichtAngemeldet, instagram.NichtGefunden) as e:
            hinweise.append(f"Bio nicht lesbar: {e}")
    if not s.funde and NUR_PER_DM.search(d.get("caption", "")):
        hinweise.append("Links gibt es nur per Direktnachricht")
    webtext = _webseiten(s, andere) if flags["web"] else ""
    speicher.inhalt_speichern({
        "url": url, "plattform": "instagram", "autor": d.get("autor"), "datum": d.get("datum"),
        "typ": d.get("typ"), "caption": d.get("caption"), "kommentare": "\n".join(kommentar_text),
        "ocr_text": ocr_text, "transkript": transkript, "webtext": webtext,
    })
    repos = s.speichern()
    db.ausfuehren("INSERT OR IGNORE INTO gesehen (plattform, kennung, account, erstellt) VALUES (?, ?, ?, ?)",
                  ("instagram", d.get("shortcode") or shortcode, d.get("autor"), db.jetzt()))
    return Ergebnis(url, repos, hinweise)


_BEDIENTEXT = re.compile(r"(gefällt\smir.*|antworten|folgen|like|reply|follow|\d+ (std|min|tag|woche|[hdwm])\w*\.?|•|·)$",
                         re.I)


def _nur_kommentare(seitentext: str, caption: str) -> str:
    """Sichtbarer Seitentext ohne Beschreibung und Knopftexte."""
    schon = {z.strip() for z in caption.splitlines()}
    zeilen = (z.strip() for z in seitentext.replace(caption, "\n").splitlines())
    return speicher.ohne_kontaktdaten("\n".join(z for z in zeilen if z and z not in schon and not _BEDIENTEXT.match(z)))


def _bio_lohnt(s: Sammler, caption: str, *texte: str) -> bool:
    """Die Bio kostet eine Instagram-Anfrage. Nur lesen, wenn der Beitrag dorthin zeigt („Link in Bio“) oder
    GitHub erwähnt, ohne dass ein Repo gefunden wurde. Viele Beiträge haben gar kein Repo (Roadmaps, Tipps):
    dann keine Anfrage für die Bio."""
    if LINK_IN_BIO.search(caption):
        return True
    if s.funde:
        return False
    return "github" in " ".join((caption, *texte)).lower()


def _profil_mit_cache(name: str) -> dict:
    """Profil/Bio über Instaloader (Browser-Kennung wie Firefox), nicht über instagrapi (Android-App): dasselbe
    Cookie bei jedem Beitrag als Browser und als App sieht nach gestohlenem Cookie aus. 30 Tage zwischengespeichert,
    damit häufige Autoren nicht immer wieder abgefragt werden."""
    schluessel = f"profil:{name}"
    if (p := db.cache_hole(schluessel, 30 * db.TAG)) is not None:
        return p
    p = instagram.profil(name)
    db.cache_setze(schluessel, p)
    return p


def _oeffentlich_lesen(shortcode: str) -> dict | None:
    try:
        return _instagram_ohne_login(shortcode)
    except RuntimeError as e:
        db.log(f"{shortcode} ohne Anmeldung nicht lesbar, nehme den Zweit-Account: {e}", "warnung")
        return None


def _reicht(caption: str) -> bool:
    """Steht ein Repo schon in der öffentlichen Beschreibung (und kein „Link in Bio“)? Dann keine Anmeldung."""
    return bool(caption) and bool(links.github_repos(caption)) and not LINK_IN_BIO.search(caption)


def _kommentare_noetig(cfg: dict):
    """Kommentare nur laden, wenn die Beschreibung noch kein Repo nennt (Einstellung `kommentare_immer`)."""
    if cfg.get("kommentare_immer", False):
        return lambda caption: True
    return lambda caption: not _reicht(caption)


def _instagram_ohne_login(shortcode: str) -> dict:
    """Nur für einzelne öffentliche Posts ohne Anmeldung: Beschreibung über Scrapling (og:description).

    Wird nie bei einer Drosselung benutzt (dann stoppt Instapro).
    """
    pacing.pruefe()
    url = f"https://www.instagram.com/p/{shortcode}/"
    try:
        from scrapling.fetchers import StealthyFetcher
        seite = StealthyFetcher.fetch(url, headless=True, network_idle=True)
        beschr = seite.css('meta[property="og:description"]::attr(content)').get() or ""
        titel = seite.css('meta[property="og:title"]::attr(content)').get() or ""
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"Post ohne Anmeldung nicht lesbar: {e}") from e
    autor = ""
    m = re.search(r"-\s*([A-Za-z0-9._]{1,30}) (?:on|am) ", beschr) or re.match(r"([A-Za-z0-9._]{1,30}) (?:on|auf) ",
                                                                             titel)
    if m:
        autor = m.group(1)
    caption = re.sub(r"^.*?:\s*[\"“]", "", beschr, count=1).rstrip("\"”")
    return {"shortcode": shortcode, "url": url, "typ": "", "autor": autor, "caption": caption,
            "videos": [], "bilder": [], "kommentar_liste": []}


def video_beitrag(ziel: Ziel) -> Ergebnis:
    """TikTok oder YouTube (Shorts): Titel, Beschreibung, Untertitel, OCR und Ton."""
    flags = _modus_flags(_cfg())
    i = video.info(ziel.url)
    url = i.get("url") or ziel.url
    s = Sammler(url, ziel.plattform, i.get("autor", ""))
    s.text(i["titel"], "caption")
    s.text(i["beschreibung"], "caption")
    andere = s.kurz_links(i["beschreibung"], "link")
    untertitel = ""
    if ziel.plattform == "youtube":
        yt = web.youtube_text(url)
        if yt.get("hat_untertitel"):
            untertitel = yt["text"]
            s.text(untertitel, "audio", ocr=True, mindest_stufe=3)
            flags = {**flags, "audio": False}
    ocr_text, transkript = _medien_auswerten(s, flags, ytdlp_url=url)
    webtext = _webseiten(s, andere) if flags["web"] else ""
    speicher.inhalt_speichern({
        "url": url, "plattform": ziel.plattform, "autor": i.get("autor"), "datum": i.get("datum"),
        "typ": "video", "titel": i["titel"], "caption": i["beschreibung"], "ocr_text": ocr_text,
        "transkript": transkript or untertitel, "webtext": webtext,
    })
    repos = s.speichern()
    db.ausfuehren("INSERT OR IGNORE INTO gesehen (plattform, kennung, account, erstellt) VALUES (?, ?, ?, ?)",
                  (ziel.plattform, i.get("id") or ziel.kennung, i.get("autor"), db.jetzt()))
    return Ergebnis(url, repos)


# -------------------------------------------------------------- Accounts ----

def instagram_account(name: str) -> tuple[Ergebnis, bool]:
    """Liest einen Account über Instaloader (Web, Browser-Kennung wie Firefox): erst neue Posts, dann das Archiv
    weiter. Gibt (Ergebnis, fertig) zurück.

    Nicht über instagrapi: dasselbe Firefox-Cookie als Android-App sieht für Instagram nach gestohlenem Cookie aus
    (Sicherheitsprüfung 19.12.2026). Pausen und Tagesobergrenze regelt `pacing`.
    `fertig` ist False, wenn das Archiv noch nicht vollständig gelesen ist; der Auftrag läuft dann
    beim nächsten Mal weiter (Stand in `meta`).
    """
    cfg = _cfg()
    flags = _modus_flags(cfg)
    budget = int(cfg["max_posts_pro_lauf"])
    erg = Ergebnis(f"https://www.instagram.com/{name}/")
    profil_cache: dict = {}
    db.ausfuehren("INSERT OR IGNORE INTO beobachtet (plattform, name) VALUES ('instagram', ?)", (name,))
    beob = db.eins("SELECT * FROM beobachtet WHERE plattform = 'instagram' AND name = ?", (name,))
    schluessel = f"archiv:instagram:{name}"
    stand = _archiv_stand(schluessel)
    fertig = bool(beob and beob["archiv_fertig"])
    try:
        profil_cache[name] = _profil_mit_cache(name)
        _bio_fuer_account(name, profil_cache[name], erg)
    except instagram.NichtGefunden as e:
        erg.hinweise.append(f"Account nicht gefunden: {e}")
        return erg, True
    if profil_cache[name].get("privat"):
        erg.hinweise.append("Account ist privat, Posts nicht lesbar")   # keine sinnlosen Anfragen
        return erg, True

    def bearbeite(d: dict) -> None:
        nonlocal budget
        post = d.pop("_post", None)
        d["kommentar_liste"] = []
        if (flags["kommentare"] and d.get("kommentare") and post is not None
                and _kommentare_noetig(cfg)(d.get("caption") or "")):
            try:
                d["kommentar_liste"] = instagram.kommentare_von(post, flags["kommentare"])
            except (pacing.Gesperrt, pacing.Angehalten, instagram.NichtAngemeldet):
                raise
            except Exception as e:  # noqa: BLE001 - Kommentare sind Zugabe
                db.log(f"Kommentare zu {d['shortcode']} nicht lesbar: {e}", "warnung")
        r = instagram_beitrag(d["shortcode"], post_daten=d, profil_cache=profil_cache)
        erg.repos += [x for x in r.repos if x not in erg.repos]
        budget -= 1

    def bekannt(code: str) -> bool:
        return db.eins("SELECT 1 FROM gesehen WHERE plattform='instagram' AND kennung=?", (code,)) is not None

    # 1) Neue Posts oben: bis 3 bekannte (nicht angeheftete) in Folge
    if fertig or stand is not None:
        cursor, bekannte_in_folge = None, 0
        while budget > 0 and bekannte_in_folge < 3:
            posts, cursor = instagram.konto_seite(name, cursor)
            for d in posts:
                if budget <= 0 or bekannte_in_folge >= 3:
                    break
                if bekannt(d["shortcode"]):
                    if not d.get("angeheftet"):
                        bekannte_in_folge += 1
                    continue
                bekannte_in_folge = 0
                bearbeite(d)
            if not cursor:
                break

    # 2) Archiv weiterlesen (Stand = Cursor der Seite, auf der es weitergeht)
    if not fertig and budget > 0:
        cursor = (stand or {}).get("cursor") or None
        db.meta_setze(schluessel, json.dumps({"weg": WEG, "cursor": cursor or ""}))
        while budget > 0:
            posts, weiter = instagram.konto_seite(name, cursor)
            for d in posts:
                if budget <= 0:
                    break
                if not bekannt(d["shortcode"]):
                    bearbeite(d)
            else:
                if not weiter:
                    fertig = True
                    break
                cursor = weiter
                db.meta_setze(schluessel, json.dumps({"weg": WEG, "cursor": cursor}))
    if fertig:
        db.meta_setze(schluessel, "")
        db.ausfuehren("UPDATE beobachtet SET archiv_fertig = 1 WHERE plattform='instagram' AND name=?", (name,))
    db.ausfuehren("UPDATE beobachtet SET zuletzt_gelaufen = ? WHERE plattform='instagram' AND name=?",
                  (db.jetzt(), name))
    erg.hinweise.append("Archiv vollständig" if fertig else "Archiv wird beim nächsten Lauf fortgesetzt")
    return erg, fertig


WEG = "instaloader-web"


def _archiv_stand(schluessel: str) -> dict | None:
    """Fortsetzungsstand. Ein Stand aus einem anderen Weg (instagrapi, alter Instaloader-Stand) passt nicht:
    dann beginnt das Archiv von vorn (schon gelesene Posts werden übersprungen)."""
    roh = db.meta_hole(schluessel)
    if not roh:
        return None
    try:
        stand = json.loads(roh)
    except ValueError:
        return None
    return stand if isinstance(stand, dict) and stand.get("weg") == WEG else None


def _bio_fuer_account(name: str, profil: dict, erg: Ergebnis) -> None:
    s = Sammler(f"https://www.instagram.com/{name}/", "instagram", name)
    _bio(s, profil)
    erg.repos += [x for x in s.speichern() if x not in erg.repos]


def video_account(ziel: Ziel) -> tuple[Ergebnis, bool]:
    """TikTok- oder YouTube-Kanal über yt-dlp (flache Liste), neueste zuerst, nur Ungesehenes."""
    import yt_dlp
    cfg = _cfg()
    budget = int(cfg["max_posts_pro_lauf"])
    url = ziel.url + ("/shorts" if ziel.plattform == "youtube" and not ziel.url.endswith("/shorts") else "")
    with yt_dlp.YoutubeDL({"quiet": True, "extract_flat": True, "playlistend": 2000}) as ydl:
        liste = ydl.extract_info(url, download=False) or {}
    eintraege = [e for e in (liste.get("entries") or []) if e and e.get("id")]
    erg = Ergebnis(ziel.url)
    db.ausfuehren("INSERT OR IGNORE INTO beobachtet (plattform, name) VALUES (?, ?)", (ziel.plattform, ziel.kennung))
    offen = [e for e in eintraege
             if not db.eins("SELECT 1 FROM gesehen WHERE plattform=? AND kennung=?", (ziel.plattform, e["id"]))]
    for e in offen[:budget]:
        vurl = e.get("url") or e.get("webpage_url")
        if not vurl or not vurl.startswith("http"):
            vurl = (f"https://www.youtube.com/shorts/{e['id']}" if ziel.plattform == "youtube"
                    else f"https://www.tiktok.com/@{ziel.kennung}/video/{e['id']}")
        z = links.erkenne(vurl)
        try:
            r = video_beitrag(z)
            erg.repos += [x for x in r.repos if x not in erg.repos]
        except Exception as ex:  # noqa: BLE001
            db.log(f"Video übersprungen {vurl}: {ex}", "warnung")
        db.ausfuehren("INSERT OR IGNORE INTO gesehen (plattform, kennung, account, erstellt) VALUES (?, ?, ?, ?)",
                      (ziel.plattform, e["id"], ziel.kennung, db.jetzt()))
    fertig = len(offen) <= budget
    if fertig:
        db.ausfuehren("UPDATE beobachtet SET archiv_fertig = 1 WHERE plattform=? AND name=?",
                      (ziel.plattform, ziel.kennung))
    db.ausfuehren("UPDATE beobachtet SET zuletzt_gelaufen = ? WHERE plattform=? AND name=?",
                  (db.jetzt(), ziel.plattform, ziel.kennung))
    erg.hinweise.append(f"{min(len(offen), budget)} neue Videos gelesen" + ("" if fertig else ", Rest folgt"))
    return erg, fertig
