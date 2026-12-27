"""Einzelne öffentliche Instagram-Beiträge ohne Konto lesen, in einem normalen Browser im Hintergrund.

Öffnet einen Beitrag wie ein Besucher ohne Anmeldung: unsichtbar, stumm, ohne Cookies und ohne Tarnung. Bilder werden
abfotografiert, Videos einmal abgespielt und dabei samt Ton mitgeschnitten (nur in einen temporären Ordner).

- Immer nur ein Beitrag, dazwischen Pausen, mit eigener Tagesobergrenze.
- Verlangt Instagram eine Anmeldung oder drosselt es, ist hier 24 Stunden Schluss. Kein Umgehen.
- Nie die Session des Zweit-Accounts benutzen, nie ganze Accounts lesen.
"""
from __future__ import annotations

import base64
import random
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .. import db, einstellungen, pacing
from .instagram import NichtGefunden

SPERRE = "ig_browser_gesperrt_bis"
ZAEHLER = "ig_browser_anfragen"
SPERRE_H = 24
MAX_BILDER = 20
KANAELE = ("msedge", "chrome", None)           # Edge ist bei Windows dabei; None = mitgeliefertes Chromium
BASIS_URL = "https://www.instagram.com"

_COOKIES_ABLEHNEN = re.compile(r"optionale cookies ablehnen|nicht erforderliche cookies ablehnen|"
                               r"decline optional cookies|only allow essential", re.I)
_WEITER = re.compile(r"^(weiter|next)$", re.I)
_SCHLIESSEN = re.compile(r"^(schließen|close)$", re.I)
_WEG = re.compile(r"seite ist leider nicht verfügbar|beitrag ist nicht verfügbar|page isn.t available|"
                  r"post isn.t available|profile isn.t available", re.I)
_MEHR = re.compile(r"\n(?:mehr beiträge von|weitere beiträge von|more posts from)\b.*", re.I | re.S)

# Nimmt das laufende Video samt Ton auf und reicht die Teile an Python weiter
_AUFNAHME = """async (v) => {
  v.loop = false; v.muted = false; v.currentTime = 0;
  await v.play();
  const typ = ['video/webm;codecs=vp8,opus', 'video/webm'].find(t => MediaRecorder.isTypeSupported(t));
  const r = new MediaRecorder(v.captureStream(), {mimeType: typ, videoBitsPerSecond: 4000000});
  let kette = Promise.resolve();
  r.ondataavailable = e => { kette = kette.then(async () => {
    const b = new Uint8Array(await e.data.arrayBuffer());
    let s = ''; for (let i = 0; i < b.length; i += 32768) s += String.fromCharCode(...b.subarray(i, i + 32768));
    await window.instaproTeil(btoa(s)); }); };
  const ende = new Promise(ok => { r.onstop = () => kette.then(ok); });
  window.instaproStopp = async () => { if (r.state !== 'inactive') r.stop(); await ende; };
  r.start(1000);
}"""


class Gesperrt(pacing.Gesperrt):
    """Instagram zeigt Besuchern ohne Anmeldung gerade nichts, oder die Tagesgrenze ist erreicht."""


def _cfg() -> dict:
    return einstellungen.lade()["instagram"]


def aktiv() -> bool:
    return _cfg().get("weg", "browser") == "browser"


def heute() -> int:
    tag, _, n = db.meta_hole(ZAEHLER, "").partition(":")
    return int(n) if tag == datetime.now().astimezone().date().isoformat() and n else 0


def gesperrt_bis() -> datetime | None:
    """Sperre von Instagram oder erreichte Tagesgrenze."""
    if wert := db.meta_hole(SPERRE, ""):
        bis = datetime.fromisoformat(wert)
        if bis > datetime.now(timezone.utc):
            return bis
    if heute() >= int(_cfg()["browser_max_pro_tag"]):
        morgen = datetime.now().astimezone().replace(hour=0, minute=5, second=0, microsecond=0) + timedelta(days=1)
        return morgen.astimezone(timezone.utc)
    return None


def _sperre(grund: str) -> Gesperrt:
    bis = datetime.now(timezone.utc) + timedelta(hours=SPERRE_H)
    db.meta_setze(SPERRE, bis.isoformat())
    db.log(f"Instagram ohne Konto: {grund}. Pause {SPERRE_H} h.", "warnung")
    return Gesperrt(bis, f"Instagram zeigt Beiträge gerade nicht ohne Anmeldung ({grund}). Nächster Versuch in "
                         f"{SPERRE_H} Stunden.")


_letzte: float | None = None


def _warte() -> None:
    """Pause zwischen zwei Beiträgen, Tagesgrenze zählen. „Anhalten“ greift sofort."""
    global _letzte
    pacing.pruefe_anhalten()
    pacing.pruefe()                               # hat Instagram den Zweit-Account gedrosselt, gilt das auch hier
    if bis := gesperrt_bis():
        raise Gesperrt(bis, f"Instagram ohne Konto pausiert bis {bis.astimezone().strftime('%d.%m. %H:%M')}.")
    if _letzte is not None:
        rest = random.uniform(60, 120) - (time.monotonic() - _letzte)
        if rest > 0 and pacing.anhalten.wait(rest):
            raise pacing.Angehalten("Angehalten")
    _letzte = time.monotonic()
    db.meta_setze(ZAEHLER, f"{datetime.now().astimezone().date().isoformat()}:{heute() + 1}")


def _starte(p):
    fehler = None
    for kanal in KANAELE:
        try:
            return p.chromium.launch(channel=kanal, headless=True,
                                     args=["--mute-audio", "--autoplay-policy=no-user-gesture-required"])
        except Exception as e:  # noqa: BLE001
            fehler = e
    raise RuntimeError(f"Kein Browser gefunden (Edge, Chrome oder Chromium): {fehler}")


def _klick(seite, name: re.Pattern, timeout: int = 1500) -> bool:
    try:
        seite.get_by_role("button", name=name).first.click(timeout=timeout)
        return True
    except Exception:  # noqa: BLE001 - Knopf ist nicht da
        return False


def _hinweis_schliessen(seite) -> None:
    """Den Hinweis „Registrieren“ schließen, wie ihn jeder Besucher schließen kann (X, teils ohne Beschriftung)."""
    if seite.query_selector('[role="dialog"]') is None:
        return
    seite.keyboard.press("Escape")
    seite.wait_for_timeout(500)
    if seite.query_selector('[role="dialog"]') is not None:
        _klick(seite, _SCHLIESSEN)


def _pruefe_seite(seite, status: int) -> None:
    if status == 429:
        raise _sperre("zu viele Anfragen")
    if status in (401, 403) or re.search(r"/(accounts/login|challenge|accounts/suspended)", seite.url):
        raise _sperre("Anmeldung verlangt")
    if status == 404 or _WEG.search(seite.inner_text("body")):
        raise NichtGefunden("Beitrag gelöscht, privat oder nicht ohne Anmeldung sichtbar.")


def _bilder(seite, ordner: Path) -> list[Path]:
    """Alle Bilder des Beitrags abfotografieren, bei Serien weiterblättern. Verlinkte Vorschauen anderer Beiträge
    und Profilbilder zählen nicht."""
    out: list[Path] = []
    gesehen: set[str] = set()
    oben: float | None = None                     # Lage des Hauptbilds; Vorschauen anderer Beiträge stehen darunter
    for _ in range(MAX_BILDER):
        pacing.pruefe_anhalten()
        for img in seite.query_selector_all("main img, article img"):
            src = img.evaluate("""e => e.closest('a[href*="/p/"], a[href*="/reel/"]') || !e.complete
                                  || e.naturalWidth < 300 || e.getBoundingClientRect().width < 200 ? '' : e.src""")
            if not src or src in gesehen:
                continue
            y = img.evaluate("e => e.getBoundingClientRect().top + window.scrollY")
            if oben is not None and abs(y - oben) > 80:
                continue
            try:
                datei = ordner / f"bild_{len(out):02d}.png"
                img.screenshot(path=str(datei), timeout=5000)
            except Exception:  # noqa: BLE001 - gerade nicht sichtbar, beim Weiterblättern noch einmal
                continue
            oben = y if oben is None else oben
            gesehen.add(src)
            out.append(datei)
        if len(out) >= MAX_BILDER or not _klick(seite, _WEITER):
            break
        seite.wait_for_timeout(1500)
    return out


def _video(seite, ordner: Path) -> Path | None:
    v = seite.query_selector("main video, article video, video")
    if v is None:
        return None
    try:
        seite.wait_for_function("e => e.readyState >= 2 && isFinite(e.duration)", arg=v, timeout=20000)
    except Exception:  # noqa: BLE001
        db.log(f"Video startet nicht: {seite.url}", "warnung")
        return None
    ziel = ordner / "video.webm"
    dauer = min(float(v.evaluate("e => e.duration")), float(_cfg()["browser_max_video_s"]))
    with ziel.open("wb") as f:
        seite.expose_function("instaproTeil", lambda b64: f.write(base64.b64decode(b64)) and None)
        v.evaluate(_AUFNAHME)
        ende = time.monotonic() + dauer * 1.5 + 10           # Nachladen kann das Abspielen bremsen
        while time.monotonic() < ende:
            pacing.pruefe_anhalten()
            zeit, fertig = v.evaluate("e => { if (e.paused && !e.ended) e.play(); return [e.currentTime, e.ended]; }")
            if fertig or zeit >= dauer:
                break
            seite.wait_for_timeout(500)
        seite.evaluate("window.instaproStopp()")
    return ziel if ziel.stat().st_size else None


def _meta(seite, name: str) -> str:
    e = seite.query_selector(f'meta[property="{name}"]')
    return (e.get_attribute("content") or "") if e else ""


def beschreibung_aus(og_beschreibung: str, og_titel: str) -> tuple[str, str]:
    """(Autor, Beschreibung) aus den Vorschau-Angaben der Seite."""
    m = (re.search(r"-\s*([A-Za-z0-9._]{1,30}) (?:on|am) ", og_beschreibung)
         or re.match(r"([A-Za-z0-9._]{1,30}) (?:on|auf) ", og_titel))
    return (m.group(1) if m else ""), re.sub(r"^.*?:\s*[\"“„]", "", og_beschreibung, count=1).rstrip("\"”“ .")


def beitrag(kennung: str, ordner: Path) -> dict:
    """Liest einen Beitrag. Bilder und Video liegen danach als Dateien in `ordner`."""
    _warte()
    from playwright.sync_api import sync_playwright
    url = f"{BASIS_URL}/p/{kennung}/"
    with sync_playwright() as p:
        browser = _starte(p)
        try:
            seite = browser.new_context(locale="de-DE", viewport={"width": 1280, "height": 1000},
                                        device_scale_factor=2).new_page()
            antwort = seite.goto(url, wait_until="domcontentloaded", timeout=45000)
            seite.wait_for_timeout(4000)
            _pruefe_seite(seite, antwort.status if antwort else 0)
            _klick(seite, _COOKIES_ABLEHNEN)
            _hinweis_schliessen(seite)
            autor, text = beschreibung_aus(_meta(seite, "og:description"), _meta(seite, "og:title"))
            haupt = seite.query_selector("main") or seite.query_selector("body")
            sichtbar = _MEHR.sub("", haupt.inner_text())
            video = _video(seite, ordner)
            bilder = [] if video else _bilder(seite, ordner)
        finally:
            browser.close()
    if not (text or video or bilder):
        raise _sperre("Beitrag leer")
    return {"shortcode": kennung, "url": url, "typ": "reel" if video else "post", "autor": autor, "caption": text,
            "videos": [video] if video else [], "bilder": bilder, "seitentext": sichtbar}
