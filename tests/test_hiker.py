import json

import pytest

from instapro import db, geheim
from instapro.module import lokal
from instapro.quellen import hiker, web

GEMEINDEN = [{"name": "Heilbronn", "art": "city", "lat": 49.14, "lon": 9.22, "km": 0.0},
             {"name": "Neckarsulm", "art": "town", "lat": 49.19, "lon": 9.22, "km": 5.6}]


def _m(code, user, **kw):
    m = {"pk": "1", "code": code, "taken_at": "2026-12-15T18:00:00Z", "media_type": 2, "product_type": "clips",
         "user": {"pk": "9", "username": user, "full_name": user.title()}, "caption_text": "Abend #heilbronn",
         "like_count": 50, "comment_count": 2, "play_count": 900,
         "location": {"pk": 111, "name": "Neckarmeile", "lat": 49.143, "lng": 9.21}}
    m.update(kw)
    return m


def test_medium_zu_dict_und_suche_in_verpackung():
    d = hiker.medium_zu_dict(_m("A1", "Anna.HN"))
    assert d["typ"] == "reel" and d["autor"] == "anna.hn" and d["datum"] == "2026-12-15T18:00:00+00:00"
    assert d["ort"]["name"] == "Neckarmeile" and d["aufrufe"] == 900 and d["hashtags"] == ["heilbronn"]
    verpackt = [[_m("A", "x"), _m("B", "y")], "cursor123"]
    assert [m["code"] for m in hiker._alle(verpackt, hiker._ist_medium)] == ["A", "B"]
    assert hiker._cursor(verpackt) == "cursor123"
    assert hiker._cursor({"response": {"next_page_id": "p2"}}) == "p2"


def test_fehlercodes(monkeypatch):
    import requests

    class Antwort:
        def __init__(self, code):
            self.status_code, self.text = code, "{}"

        def json(self):
            return {}

    geheim_werte = {"hikerapi": "abc"}
    monkeypatch.setattr(geheim, "hole", lambda n: geheim_werte.get(n, ""))
    for code, text in ((402, "Guthaben"), (401, "Schlüssel"), (429, "drosselt")):
        monkeypatch.setattr(requests, "get", lambda *a, c=code, **k: Antwort(c))
        with pytest.raises(hiker.HikerFehler, match=text):
            hiker._get("/v1/x")
    monkeypatch.setattr(requests, "get", lambda *a, **k: Antwort(404))
    with pytest.raises(hiker.NichtGefunden):
        hiker._get("/v1/x")
    hiker.budget_setzen(0)
    with pytest.raises(hiker.HikerFehler, match="Obergrenze"):
        hiker._get("/v1/x")
    hiker.budget_setzen(10**9)
    assert hiker.anfragen_gesamt() == 4


def test_lauf_mit_hiker(monkeypatch):
    monkeypatch.setattr(lokal, "quelle_waehlen", lambda cfg: hiker)
    monkeypatch.setattr(web, "instagram_profile_suchen", lambda *a, **k: pytest.fail("keine Websuche mit Hiker"))
    monkeypatch.setattr(hiker, "orte", lambda lat, lng: [
        {"id": "111", "name": "Neckarmeile", "lat": 49.143, "lng": 9.21},
        {"id": "999", "name": "Weit weg", "lat": 50.5, "lng": 9.2}] if lat < 49.15 else [])

    def posts(pk):
        assert pk == "111"
        yield hiker.medium_zu_dict(_m("A", "anna.hn"))
        yield hiker.medium_zu_dict(_m("B", "cafe.neckar", media_type=1, product_type="feed"))

    monkeypatch.setattr(hiker, "ort_posts", posts)
    monkeypatch.setattr(hiker, "hashtag_posts", lambda tag: iter(
        [hiker.medium_zu_dict(_m("C", "nsu.blog", location=None))] if tag == "neckarsulm" else []))
    monkeypatch.setattr(hiker, "konten_suchen", lambda q: [])
    monkeypatch.setattr(hiker, "profil", lambda n: {
        "username": n, "owner_id": "9", "voller_name": n, "follower": 3000, "bio": "Blog aus Neckarsulm",
        "externer_link": "", "business": n.startswith("cafe"), "kategorie": "", "privat": False,
        "beitraege": 5, "stadt": ""})
    par = lokal.standard_parameter("Heilbronn", 10)
    lid = db.ausfuehren("INSERT INTO lokal_laeufe (ort, radius_km, lat, lon, parameter, gemeinden, erstellt) "
                        "VALUES (?,?,?,?,?,?,?)", ("Heilbronn", 10, 49.14, 9.22, json.dumps(par),
                                                   json.dumps(GEMEINDEN), db.jetzt()))
    text, fertig = lokal.lauf(lid)
    assert fertig and "3 Accounts gefunden, 3 mit Ortsbezug" in text and "3 Posts" in text
    t = {r["username"]: r for r in db.abfrage("SELECT * FROM lokal_konto_treffer WHERE lauf_id = ?", (lid,))}
    assert t["anna.hn"]["ortsbezug"].startswith("Post: Neckarmeile")
    assert t["nsu.blog"]["ortsbezug"].startswith("Post: #neckarsulm")
    assert t["cafe.neckar"]["quelle"] == "post"
    assert db.eins("SELECT business FROM lokal_accounts WHERE username = 'cafe.neckar'")["business"] == 1


def test_lauf_bricht_bei_leerem_guthaben_ab(monkeypatch):
    monkeypatch.setattr(lokal, "quelle_waehlen", lambda cfg: hiker)

    def leer(*a):
        raise hiker.HikerFehler("HikerAPI: Guthaben aufgebraucht (402).")

    monkeypatch.setattr(hiker, "orte", leer)
    par = lokal.standard_parameter("Heilbronn", 10)
    lid = db.ausfuehren("INSERT INTO lokal_laeufe (ort, radius_km, lat, lon, parameter, gemeinden, erstellt) "
                        "VALUES (?,?,?,?,?,?,?)", ("Heilbronn", 10, 49.14, 9.22, json.dumps(par),
                                                   json.dumps(GEMEINDEN), db.jetzt()))
    text, fertig = lokal.lauf(lid)
    assert fertig and text.startswith("Abgebrochen: HikerAPI: Guthaben")
    assert db.eins("SELECT fertig FROM lokal_laeufe WHERE id = ?", (lid,))["fertig"]
