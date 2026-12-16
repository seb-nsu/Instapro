"""Videos holen: Instagram-Video-URLs direkt, TikTok und YouTube über yt-dlp.

Videos landen nur kurz in einem Temp-Ordner für OCR und Audio und werden danach gelöscht.
Größenlimit aus den Einstellungen (Standard 200 MB). Inhalte werden nie ausgeführt.
"""
from __future__ import annotations

import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

import requests

from .. import einstellungen


class ZuGross(RuntimeError):
    pass


def _limit() -> int:
    return int(einstellungen.lade()["github_finder"]["max_video_mb"]) * 1024 * 1024


@contextmanager
def temp_ordner() -> Iterator[Path]:
    d = Path(tempfile.mkdtemp(prefix="instapro_"))
    try:
        yield d
    finally:
        shutil.rmtree(d, ignore_errors=True)


def lade_direkt(url: str, ziel: Path) -> Path:
    """Lädt eine Medien-URL (Instagram-CDN) mit Größenlimit."""
    limit = _limit()
    with requests.get(url, stream=True, timeout=60, headers={"User-Agent": "Mozilla/5.0"}) as r:
        r.raise_for_status()
        if int(r.headers.get("content-length") or 0) > limit:
            raise ZuGross(f"Video größer als {limit // 2**20} MB")
        groesse = 0
        with open(ziel, "wb") as f:
            for teil in r.iter_content(1 << 16):
                groesse += len(teil)
                if groesse > limit:
                    raise ZuGross(f"Video größer als {limit // 2**20} MB")
                f.write(teil)
    return ziel


def _ydl_optionen(ordner: Path | None) -> dict:
    o = {
        "quiet": True, "no_warnings": True, "noplaylist": True, "max_filesize": _limit(),
        # eine einzelne Datei mit Bild und Ton, damit kein ffmpeg zum Zusammenfügen nötig ist
        "format": "best[ext=mp4][vcodec!=none][acodec!=none]/best[vcodec!=none][acodec!=none]/best",
        "socket_timeout": 30, "retries": 2,
    }
    if ordner:
        o["outtmpl"] = str(ordner / "video.%(ext)s")
    else:
        o["skip_download"] = True
    return o


def info(url: str) -> dict:
    """Metadaten über yt-dlp, ohne Download: Titel, Beschreibung, Autor, Datum, Dauer."""
    import yt_dlp
    with yt_dlp.YoutubeDL(_ydl_optionen(None)) as ydl:
        i = ydl.extract_info(url, download=False) or {}
    datum = i.get("upload_date") or ""
    if len(datum) == 8:
        datum = f"{datum[:4]}-{datum[4:6]}-{datum[6:]}T00:00:00+00:00"
    return {
        "id": i.get("id"), "url": i.get("webpage_url") or url, "titel": i.get("title") or "",
        "beschreibung": i.get("description") or "", "autor": i.get("uploader_id") or i.get("uploader") or "",
        "datum": datum, "dauer": i.get("duration"), "aufrufe": i.get("view_count"), "likes": i.get("like_count"),
    }


def lade_ytdlp(url: str, ordner: Path) -> Path | None:
    import yt_dlp
    with yt_dlp.YoutubeDL(_ydl_optionen(ordner)) as ydl:
        ydl.extract_info(url, download=True)
    dateien = sorted(p for p in ordner.glob("video.*") if p.suffix not in {".part", ".ytdl"})
    return dateien[0] if dateien else None
