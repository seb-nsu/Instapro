import json
import sys
import types

from instapro import db, pacing
from instapro.module import lokal
from instapro.quellen import instagram, web

GEMEINDEN = [{"name": "Heilbronn", "art": "city", "lat": 49.14, "lon": 9.22, "km": 0.0},
             {"name": "Neckarsulm", "art": "town", "lat": 49.19, "lon": 9.22, "km": 5.6},
             {"name": "Bad Friedrichshall", "art": "town", "lat": 49.23, "lon": 9.21, "km": 10.1}]


def test_profilnamen_aus_suchtreffern():
    treffer = [{"url": "https://www.instagram.com/heilbronn.food/", "title": "Heilbronn Food (@heilbronn.food)"},
               {"url": "https://www.instagram.com/p/ABC123/", "title": "Kaffee (@cafe_hn) • Instagram"},
               {"url": "https://instagram.com/explore/locations/1/", "title": "Ort"},
               {"url": "https://www.instagram.com/reel/XYZ/", "title": "ohne Namen"}]
    assert web.profilnamen(treffer) == ["heilbronn.food", "cafe_hn"]


def test_ortsbezug():
    assert lokal.ortsbezug("heilbronn.food", "", "", GEMEINDEN)["text"] == "Name: Heilbronn"
    b = lokal.ortsbezug("anna", "Anna", "Fotografin aus Neckarsulm 📸", GEMEINDEN)
    assert b == {"gemeinde": "Neckarsulm", "km": 5.6, "text": "Bio: Neckarsulm"}
    assert lokal.ortsbezug("x", "", "Bad Friedrichshall ❤", GEMEINDEN)["gemeinde"] == "Bad Friedrichshall"
    assert lokal.ortsbezug("x", "", "badfriedrichshall", GEMEINDEN)["gemeinde"] == "Bad Friedrichshall"
    assert lokal.ortsbezug("x", "", "Urlaub in Berlin", GEMEINDEN) is None
    assert lokal.ortsbezug("laden", "", "", GEMEINDEN, "74172 Neckarsulm")["text"] == "Adresse: Neckarsulm"


def test_websuche_findet_profil_hinter_zusammengefasstem_treffer(monkeypatch):
    """Ab Spürnase 0.6.0 steht das Instagram-Profil bei gleichem Titel nur unter „duplicates“ des ersten Treffers."""
    titel = "Café Beispiel Heilbronn Innenstadt"
    treffer = {"title": titel, "url": "https://www.facebook.com/beispiel",
               "duplicates": [{"title": titel, "url": "https://www.instagram.com/cafe.beispiel/"}]}
    suche = types.ModuleType("spuernase.search")
    suche.search = lambda frage, **k: {"ok": True, "items": [] if k["site"] else [treffer]}
    monkeypatch.setitem(sys.modules, "spuernase", types.ModuleType("spuernase"))
    monkeypatch.setitem(sys.modules, "spuernase.search", suche)
    assert web.instagram_profile_suchen("Café Heilbronn") == ["cafe.beispiel"]


def test_lauf_findet_und_prueft_accounts(monkeypatch):
    profile = {
        "heilbronn.food": {"bio": "Essen in HN", "voller_name": "Heilbronn Food", "business": True},
        "anna.fotos": {"bio": "Fotografin aus Neckarsulm", "voller_name": "Anna", "business": False},
        "irgendwer": {"bio": "Reisen", "voller_name": "", "business": False},
    }
    monkeypatch.setattr(pacing, "warte", lambda *a, **k: None)
    monkeypatch.setattr(web, "instagram_profile_suchen",
                        lambda b: ["heilbronn.food", "irgendwer"] if b.startswith("Heilbronn") else [])
    monkeypatch.setattr(instagram, "konten_suchen", lambda b: [
        {"username": "anna.fotos", "owner_id": "5", "voller_name": "Anna", "privat": False}] if b == "Neckarsulm" else [])
    abgerufen = []

    def profil(name):
        abgerufen.append(name)
        p = profile[name]
        return {"username": name, "owner_id": "1", "voller_name": p["voller_name"], "follower": 1200,
                "bio": p["bio"], "externer_link": "", "business": p["business"], "kategorie": "", "privat": False,
                "beitraege": 10, "stadt": ""}

    monkeypatch.setattr(instagram, "profil", profil)
    par = lokal.standard_parameter("Heilbronn", 20)
    par["auswahl"] = ["accounts"]
    lid = db.ausfuehren("INSERT INTO lokal_laeufe (ort, radius_km, lat, lon, parameter, gemeinden, erstellt) "
                        "VALUES (?,?,?,?,?,?,?)", ("Heilbronn", 20, 49.14, 9.22, json.dumps(par),
                                                   json.dumps(GEMEINDEN), db.jetzt()))
    text, fertig = lokal.lauf(lid)
    assert fertig and "3 Accounts gefunden, 2 mit Ort" in text
    rows = {r["username"]: r for r in db.abfrage("SELECT * FROM lokal_konto_treffer WHERE lauf_id = ?", (lid,))}
    assert rows["anna.fotos"]["ortsbezug"] == "Bio: Neckarsulm" and rows["anna.fotos"]["quelle"] == "kontosuche"
    assert rows["heilbronn.food"]["ortsbezug"] == "Name: Heilbronn"
    assert rows["irgendwer"]["ortsbezug"] is None
    assert sorted(abgerufen) == ["anna.fotos", "heilbronn.food", "irgendwer"]
    # zweiter Lauf: Profile sind frisch, keine neuen Profilabfragen
    abgerufen.clear()
    lid2 = db.ausfuehren("INSERT INTO lokal_laeufe (ort, radius_km, lat, lon, parameter, gemeinden, erstellt) "
                         "VALUES (?,?,?,?,?,?,?)", ("Heilbronn", 20, 49.14, 9.22, json.dumps(par),
                                                    json.dumps(GEMEINDEN), db.jetzt()))
    lokal.lauf(lid2)
    assert abgerufen == []
    # Filter Person (nachher) blendet das Unternehmen aus
    f = lokal.standard_parameter()["filter"]
    f["person"].update(modus="nachher", art="person")
    food = db.eins("SELECT t.*, a.business, a.bio FROM lokal_konto_treffer t JOIN lokal_accounts a "
                   "ON a.username = t.username WHERE t.username = 'heilbronn.food'")
    assert lokal.konto_verletzt(food, f, "nachher") == ["person"]


def test_alte_datenbank_bekommt_neue_spalten(daten):
    import sqlite3
    db.schliessen()
    con = sqlite3.connect(db.datei())
    con.execute("DROP TABLE IF EXISTS lokal_accounts")
    con.execute("CREATE TABLE lokal_accounts (username TEXT PRIMARY KEY, owner_id TEXT, profil_url TEXT, "
                "follower INTEGER, kategorie TEXT, business INTEGER, bio TEXT, externer_link TEXT, "
                "status TEXT NOT NULL DEFAULT 'neu', notiz TEXT, profil_geladen TEXT, "
                "zuerst_gesehen TEXT NOT NULL, zuletzt_gesehen TEXT NOT NULL)")
    con.commit()
    con.close()
    spalten = {r["name"] for r in db.abfrage("PRAGMA table_info(lokal_accounts)")}
    assert {"voller_name", "privat", "stadt"} <= spalten


def test_stadt_aus_geschaeftsadresse():
    assert instagram._stadt('{"city_name": "Heilbronn", "zip_code": "74072"}') == "74072 Heilbronn"
    assert instagram._stadt(None) == "" and instagram._stadt("kaputt") == ""
