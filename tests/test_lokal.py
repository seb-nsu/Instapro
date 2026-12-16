from datetime import datetime, timedelta, timezone

from instapro import geo
from instapro.module import lokal


def _post(**kw):
    p = {"shortcode": "a", "username": "u", "typ": "reel", "likes": 10, "aufrufe": 100, "caption": "Café in HN",
         "werbung": False, "entfernung_km": 12.0,
         "datum": (datetime.now(timezone.utc) - timedelta(days=3)).isoformat()}
    p.update(kw)
    return p


def _filter(**an):
    f = lokal.standard_parameter()["filter"]
    for name, werte in an.items():
        f[name].update(werte)
    return f


def test_filter_vorher_nachher():
    f = _filter(zeitraum={"modus": "vorher", "tage": 7}, werbung={"modus": "nachher", "zeigen": "ohne"})
    alt = _post(datum=(datetime.now(timezone.utc) - timedelta(days=30)).isoformat())
    assert lokal._verletzte_filter(alt, f, "vorher", {}) == ["zeitraum"]
    assert lokal._verletzte_filter(_post(werbung=True), f, "vorher", {}) == []
    assert lokal._verletzte_filter(_post(werbung=True), f, "nachher", {}) == ["werbung"]


def test_filter_stichworte_ring_max():
    f = _filter(stichworte={"modus": "vorher", "enthaelt": ["café"], "ohne": ["döner"]},
                ring={"modus": "vorher", "von_km": 20, "bis_km": 40},
                max_pro_account={"modus": "vorher", "n": 2})
    assert set(lokal._verletzte_filter(_post(), f, "vorher", {"u": 2})) == {"ring", "max_pro_account"}
    assert "stichworte" in lokal._verletzte_filter(_post(caption="Döner und Café"), f, "vorher", {})


def test_sichtbar_auswahl():
    par = lokal.standard_parameter()
    par["auswahl"] = ["reels"]
    assert lokal.sichtbar(_post(typ="reel"), par)
    assert not lokal.sichtbar(_post(typ="bild"), par)
    assert not lokal.sichtbar(_post(gefiltert="werbung"), par)
    par["filter"]["person"].update(modus="nachher", art="person")
    assert not lokal.sichtbar(_post(), par, {"business": 1})


def test_geo():
    assert abs(geo.entfernung_km(49.1427, 9.2109, 49.1925, 9.2245) - 5.6) < 0.3     # Heilbronn–Neckarsulm
    assert geo.hashtag_fuer("Bad Friedrichshall") == "badfriedrichshall"


def test_kennzeichen():
    assert geo.kennzeichen_ort("HN") == "Heilbronn"
    assert geo.kennzeichen_ort(" hn ") == "Heilbronn"
    assert geo.kennzeichen_ort("KUEN") == "Künzelsau"
    assert geo.kennzeichen_ort("Heilbronn") is None


def test_ort_finden_nutzt_kennzeichen(monkeypatch):
    gefragt = []

    class Antwort:
        def raise_for_status(self):
            pass

        def json(self):
            return [{"display_name": "Heilbronn, Baden-Württemberg, Deutschland", "lat": "49.14", "lon": "9.22",
                     "address": {"state": "Baden-Württemberg"}}]

    monkeypatch.setattr(geo.requests, "get", lambda url, params, **k: gefragt.append(params["q"]) or Antwort())
    o = geo.ort_finden("HN")
    assert gefragt == ["Heilbronn"] and o["name"] == "Heilbronn" and o["region"] == "Baden-Württemberg"
