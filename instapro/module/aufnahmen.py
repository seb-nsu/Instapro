"""Instagram-Beiträge aus eigenen Bildschirmaufnahmen lesen.

Der Nutzer öffnet den Beitrag selbst im Browser und nimmt ihn mit Windows auf (Screenshot oder Video mit Ton).
Instapro liest nur diese Dateien: keine Anfrage an Instagram, kein Konto, keine Browser-Steuerung.
"""
from __future__ import annotations

import os
import shutil
import sys
import time
from pathlib import Path

from .. import db, einstellungen, links
from . import speicher
from .github_finder import Ergebnis, Sammler, _cfg, _medien_auswerten, _modus_flags, _webseiten

BILDER = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
VIDEOS = {".mp4", ".mkv", ".webm", ".mov", ".avi"}


def _windows_ordner(name: str) -> Path | None:
    """„My Pictures“/„My Video“ aus der Registry, damit auch nach OneDrive verschobene Ordner stimmen."""
    if sys.platform != "win32":
        return None
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as k:
            return Path(os.path.expandvars(winreg.QueryValueEx(k, name)[0]))
    except OSError:
        return None


def ordner() -> list[Path]:
    """Ordner, in denen Windows Screenshots und Bildschirmaufnahmen ablegt, dazu ein eigener aus den Einstellungen."""
    bilder = _windows_ordner("My Pictures") or Path.home() / "Pictures"
    videos = _windows_ordner("My Video") or Path.home() / "Videos"
    alle = [bilder / "Screenshots", videos / "Screen Recordings", videos / "Bildschirmaufzeichnungen",
            videos / "Captures"]
    if eigener := einstellungen.lade()["aufnahmen"]["ordner"].strip():
        alle.append(Path(eigener))
    return [p for p in dict.fromkeys(alle) if p.is_dir()]


def neue_dateien(seit: float) -> list[Path]:
    """Fertig geschriebene Bilder und Videos seit `seit` (Unix-Zeit), älteste zuerst."""
    treffer = []
    for o in ordner():
        for f in o.iterdir():
            try:
                s = f.stat()
            except OSError:
                continue
            if f.suffix.lower() in BILDER | VIDEOS and s.st_size and seit <= s.st_mtime <= time.time() - 2:
                treffer.append((s.st_mtime, f))
    return [f for _, f in sorted(treffer)]


def beitrag(url: str) -> links.Ziel | None:
    z = links.erkenne((url or "").strip())
    return z if z and z.plattform == "instagram" and z.art in {"post", "reel"} else None


def _ablage(kennung: str) -> Path:
    # Instagram-Kürzel unterscheiden Groß und klein, Windows-Ordner nicht: Kürzel zusätzlich kodieren
    return einstellungen.pfad("aufnahmen", f"{kennung}_{kennung.encode().hex()}")


def ablegen(url: str, dateien: list[tuple[str, bytes | Path]], text: str = "") -> str:
    """Kopiert Aufnahmen (Name, Inhalt oder Pfad) in den Datenordner. Die Originale bleiben, wo sie sind."""
    z = beitrag(url)
    if z is None:
        raise ValueError("Das ist kein Link zu einem Instagram-Beitrag oder Reel.")
    passend = [(n, q) for n, q in dateien if Path(n).suffix.lower() in BILDER | VIDEOS]
    if not passend and not text.strip():
        raise ValueError("Keine Aufnahme und kein Text angegeben.")
    ziel = _ablage(z.kennung)
    ziel.mkdir(parents=True, exist_ok=True)
    stempel = time.time_ns()
    for i, (name, quelle) in enumerate(passend):
        f = ziel / f"{stempel}_{i:03d}{Path(name).suffix.lower()}"
        if isinstance(quelle, Path):
            shutil.copyfile(quelle, f)
        else:
            f.write_bytes(quelle)
    if text.strip():
        (ziel / f"{stempel}_text.txt").write_text(text.strip(), encoding="utf-8")
    return z.url


def _ergaenze(alt: str | None, neu: str) -> str:
    """Eine zweite Aufnahme desselben Beitrags ergänzt die erste, statt sie zu ersetzen."""
    if not alt or not neu or neu in alt:
        return alt or neu
    return f"{alt}\n{neu}"


def auswerten(url: str) -> Ergebnis:
    z = beitrag(url)
    ziel = _ablage(z.kennung)
    dateien = sorted(ziel.iterdir()) if ziel.is_dir() else []
    if not dateien:
        raise ValueError("Die Aufnahme ist nicht mehr da. Bitte noch einmal aufnehmen.")
    flags = {**_modus_flags(_cfg()), "ocr": True, "audio": True}      # dafür ist die Aufnahme da
    text = "\n".join(f.read_text(encoding="utf-8") for f in dateien if f.suffix == ".txt")
    s = Sammler(z.url, "instagram", "")
    s.text(text, "caption")
    andere = s.kurz_links(text, "link")
    ocr_text, transkript = _medien_auswerten(
        s, flags, bilder=[f for f in dateien if f.suffix in BILDER], videos=[f for f in dateien if f.suffix in VIDEOS])
    hinweise = ["aus Aufnahme gelesen"]
    if not (text or ocr_text or transkript):
        hinweise.append("weder Text noch Sprache erkannt")
    alt = db.eins("SELECT caption, ocr_text, transkript FROM inhalte WHERE url = ?", (z.url,)) or {}
    speicher.inhalt_speichern({
        "url": z.url, "plattform": "instagram", "typ": z.art,
        "caption": _ergaenze(alt.get("caption"), text), "ocr_text": _ergaenze(alt.get("ocr_text"), ocr_text),
        "transkript": _ergaenze(alt.get("transkript"), transkript),
        "webtext": _webseiten(s, andere) if flags["web"] else "",
    })
    repos = s.speichern()
    for f in dateien:                          # nur die Kopien; später dazugekommene Dateien bleiben liegen
        f.unlink(missing_ok=True)
    return Ergebnis(z.url, repos, hinweise)
