"""Einstellungen und Pfade. Alles Veränderliche liegt in `daten/` (nicht im Repo)."""
from __future__ import annotations

import json
import os
from copy import deepcopy
from pathlib import Path

BASIS = Path(os.environ.get("INSTAPRO_HOME", Path(__file__).resolve().parent.parent))
DATEN = BASIS / "daten"

STANDARD: dict = {
    "instagram": {"account": "", "user_agent": "",    # user_agent: Kennung des Browsers, aus dem das Cookie stammt
                  "weg": "browser",              # browser (ohne Konto, nur einzelne Beiträge) | konto (Zweit-Account)
                  "browser_max_pro_tag": 20, "browser_max_video_s": 180},
    "pausen": {"min": 20.0, "max": 45.0, "nach_drosselung_min": 360,
               "max_pro_tag": 150,               # Anfragen mit dem Zweit-Account je Tag (alle Module zusammen)
               "nach_anmeldung_min": 180},       # Ruhezeit nach einer neuen Anmeldung
    "eingang": {"repo": "", "abruf_minuten": 60, "chat_id": ""},
    "github_finder": {
        "modus": "standard",            # schnell | standard | vollstaendig
        "max_posts_pro_lauf": 50,
        "kommentare": 5,
        "kommentare_immer": False,      # False: Kommentare nur, wenn die Beschreibung kein Repo nennt
        "erst_ohne_anmeldung": False,   # True: Einzelbeiträge erst öffentlich lesen, Zweit-Account nur ohne Repo darin
        "ocr": True,
        "audio": True,
        "frame_abstand_s": 1.5,
        "whisper_modell": "small",
        "max_video_mb": 200,
    },
    "lokal": {
        "gemeindearten": ["city", "town"],
        "max_posts_pro_ort": 20,
        "max_posts_pro_hashtag": 20,
        "max_orte_pro_gemeinde": 3,
        "web_suchbegriffe": ["{gemeinde}", "{gemeinde} influencer", "{gemeinde} blogger"],
        "max_profile_pro_lauf": 80,          # jede Profilprüfung ist eine Anfrage
        "quelle": "instagrapi",              # instagrapi | hikerapi | web
        "ig_max_anfragen": 250,              # Obergrenze Instagram-Anfragen je Lauf über instagrapi
        "hiker_max_anfragen": 400,           # Obergrenze bezahlter HikerAPI-Anfragen je Lauf (≈ 0,25 $)
    },
    "auswertung": {
        "weg": "claude_code",                 # claude_code (Claude-Abo, `claude -p`) | api (Schlüssel „anthropic_api_key“)
        "modell": "claude-opus-5-5",
        "automatisch": False,                 # neue gemerkte Inhalte im Hintergrund auswerten
        "max_pro_lauf": 30,                   # Obergrenze Claude-Anfragen je Lauf (Kosten bzw. Abo-Kontingent)
    },
    "datenschutz": {"loeschen_nach_tagen": 365},
    "landkarte": {
        "pfad": str(Path.home() / "code" / "Projektlandkarte"),
        "stern_bei_uebernehmen": True,       # Landkarte liest die eigenen Sterne beim lokalen aktualisieren.ps1 in ihren Eingang
        "direkt_geteilte_sternen": True,      # GitHub-Links, die direkt geteilt wurden, gleich übernehmen
    },
}


def pfad(*teile: str) -> Path:
    p = DATEN.joinpath(*teile)
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _datei() -> Path:
    return pfad("einstellungen.json")


def _mische(basis: dict, neu: dict) -> dict:
    out = deepcopy(basis)
    for k, v in neu.items():
        out[k] = _mische(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def lade() -> dict:
    f = _datei()
    if f.exists():
        try:
            return _mische(STANDARD, json.loads(f.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
    return deepcopy(STANDARD)


def speichere(cfg: dict) -> None:
    f = _datei()
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, f)
