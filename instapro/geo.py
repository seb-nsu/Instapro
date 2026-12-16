"""Orte und Umkreis über OpenStreetMap: Nominatim (Ort → Koordinaten) und Overpass (Gemeinden im Umkreis).

Ergebnisse werden 30 Tage zwischengespeichert. Nominatim erlaubt höchstens eine Anfrage pro Sekunde.
"""
from __future__ import annotations

import math
import time

import requests

from . import db

UA = {"User-Agent": "Instapro/0.1 (private Desktop-Anwendung)"}
NOMINATIM = "https://nominatim.openstreetmap.org/search"
OVERPASS = "https://overpass-api.de/api/interpreter"

_letzte_nominatim = 0.0


def entfernung_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return round(2 * r * math.asin(math.sqrt(a)), 1)


def ort_finden(name: str) -> dict | None:
    """{'name', 'lat', 'lon'} oder None."""
    global _letzte_nominatim
    schluessel = f"geo:{name.lower().strip()}"
    if (t := db.cache_hole(schluessel, 30 * db.TAG)) is not None:
        return t or None
    warte = 1.1 - (time.monotonic() - _letzte_nominatim)
    if warte > 0:
        time.sleep(warte)
    r = requests.get(NOMINATIM, params={"q": name, "format": "jsonv2", "limit": 1, "countrycodes": "de,at,ch",
                                        "accept-language": "de"}, headers=UA, timeout=30)
    _letzte_nominatim = time.monotonic()
    r.raise_for_status()
    j = r.json()
    ergebnis = {"name": j[0]["display_name"].split(",")[0], "lat": float(j[0]["lat"]),
                "lon": float(j[0]["lon"])} if j else {}
    db.cache_setze(schluessel, ergebnis)
    return ergebnis or None


def gemeinden(lat: float, lon: float, radius_km: int, arten: list[str]) -> list[dict]:
    """Orte (place=city/town/village) im Umkreis, sortiert nach Entfernung."""
    arten = sorted(set(arten)) or ["city", "town"]
    schluessel = f"gemeinden:{lat:.4f}:{lon:.4f}:{radius_km}:{','.join(arten)}"
    if (t := db.cache_hole(schluessel, 30 * db.TAG)) is not None:
        return t
    anfrage = (f'[out:json][timeout:60];node["place"~"^({"|".join(arten)})$"]'
               f"(around:{int(radius_km * 1000)},{lat},{lon});out tags center;")
    r = requests.post(OVERPASS, data={"data": anfrage}, headers=UA, timeout=90)
    r.raise_for_status()
    out, namen = [], set()
    for el in r.json().get("elements", []):
        name = (el.get("tags") or {}).get("name")
        if not name or name in namen:
            continue
        namen.add(name)
        out.append({"name": name, "art": el["tags"].get("place"), "lat": el["lat"], "lon": el["lon"],
                    "km": entfernung_km(lat, lon, el["lat"], el["lon"])})
    out.sort(key=lambda g: g["km"])
    db.cache_setze(schluessel, out)
    return out


def hashtag_fuer(name: str) -> str:
    """'Bad Friedrichshall' → 'badfriedrichshall' (Umlaute bleiben, Instagram erlaubt sie)."""
    return "".join(ch for ch in name.lower() if ch.isalnum())
