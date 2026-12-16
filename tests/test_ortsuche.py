from instapro import db, pacing
from instapro.quellen import instagram


def _medium(code, **kw):
    m = {"code": code, "pk": 1, "media_type": 2, "product_type": "clips", "taken_at": 1765000000,
         "caption": {"text": "Abend am Neckar #heilbronn #Anzeige"}, "like_count": 12, "comment_count": 3,
         "play_count": 400, "user": {"username": "jemand", "pk": 77},
         "location": {"pk": 9, "name": "Neckarmeile", "lat": 49.14, "lng": 9.21}}
    m.update(kw)
    return m


def test_orte_aus_beiden_formaten():
    venues = {"venues": [{"external_id": 11, "name": "Marktplatz"}]}
    items = {"items": [{"location": {"pk": "2", "name": "Wartberg", "lat": 49.15, "lng": 9.23}}]}
    assert instagram._orte_aus(venues, 49.1, 9.2) == [
        {"id": "11", "name": "Marktplatz", "slug": None, "lat": 49.1, "lng": 9.2}]
    assert instagram._orte_aus(items)[0]["id"] == "2"
    assert instagram._orte_aus({"status": "ok"}) == []


def test_orte_suchen_probiert_naechsten_weg(monkeypatch):
    aufrufe = []

    def anfrage(weg, name, lat, lng):
        aufrufe.append(weg)
        if weg == "location_search":
            return {"venues": []}
        return {"items": [{"location": {"pk": 5, "name": "Ort", "lat": 1.0, "lng": 2.0}}]}

    monkeypatch.setattr(instagram, "_ortsuche_anfrage", anfrage)
    monkeypatch.setattr(pacing, "warte", lambda *a, **k: None)
    assert [o["id"] for o in instagram.orte_suchen("Heilbronn", 49.1, 9.2)] == ["5"]
    assert aufrufe == ["location_search", "fbsearch_places"]
    assert db.meta_hole("ig_ortsuche_weg") == "fbsearch_places"
    aufrufe.clear()
    instagram.orte_suchen("Weinsberg", 49.15, 9.28)
    assert aufrufe == ["fbsearch_places"]          # funktionierender Weg zuerst


def test_orte_suchen_protokolliert_leeres_ergebnis(monkeypatch):
    monkeypatch.setattr(instagram, "_ortsuche_anfrage", lambda w, n, a, b: {})
    monkeypatch.setattr(pacing, "warte", lambda *a, **k: None)
    assert instagram.orte_suchen("Nirgendwo", 0, 0) == []
    zeile = db.eins("SELECT * FROM protokoll ORDER BY id DESC LIMIT 1")
    assert "Nirgendwo" in zeile["text"] and "leer" in zeile["text"]


def test_iphone_zu_dict():
    d = instagram.iphone_zu_dict(_medium("ABC"))
    assert d["typ"] == "reel" and d["url"] == "https://www.instagram.com/reel/ABC/"
    assert d["autor"] == "jemand" and d["aufrufe"] == 400 and d["werbung"] is True
    assert d["ort"]["name"] == "Neckarmeile" and d["hashtags"] == ["heilbronn", "anzeige"]
    assert d["datum"].endswith("+00:00")
    bild = instagram.iphone_zu_dict(_medium("X", media_type=1, product_type="feed", location=None,
                                             caption=None))
    assert bild["typ"] == "bild" and bild["aufrufe"] is None and bild["ort"] is None and bild["werbung"] is False


def test_sections_blaettern(monkeypatch):
    seiten = [
        {"sections": [{"layout_content": {"medias": [{"media": _medium("A")}, {"media": _medium("B")}]}}],
         "more_available": True, "next_max_id": "m1", "next_page": 1, "next_media_ids": [1, 2]},
        {"sections": [{"layout_content": {"one_by_two_item": {"clips": {"items": [{"media": _medium("C")}]}},
                                          "fill_items": [{"media": _medium("D")}]}}],
         "more_available": False},
    ]
    gesendet = []

    def mobil(path, *, params=None, data=None):
        gesendet.append((path, data))
        return seiten[len(gesendet) - 1]

    monkeypatch.setattr(instagram, "_mobil", mobil)
    monkeypatch.setattr(pacing, "warte", lambda *a, **k: None)
    codes = [d["shortcode"] for d in instagram.hashtag_posts("heilbronn")]
    assert sorted(codes) == ["A", "B", "C", "D"]
    assert gesendet[0][0] == "tags/heilbronn/sections/" and gesendet[1][1]["max_id"] == "m1"
    assert gesendet[1][1]["page"] == 1 and gesendet[1][1]["next_media_ids"] == "[1, 2]"


def test_kontosuche_wege(monkeypatch):
    aufrufe = []

    def anfrage(weg, begriff):
        aufrufe.append(weg)
        if weg == "account_serp":
            raise instagram.NichtGefunden("404")
        return {"list": [{"user": {"username": "HN.Food", "pk": 3, "full_name": "HN"}}, {"place": {}}]}

    monkeypatch.setattr(instagram, "_kontosuche_anfrage", anfrage)
    monkeypatch.setattr(pacing, "warte", lambda *a, **k: None)
    bericht = []
    konten = instagram.konten_suchen("Heilbronn", protokoll=bericht)
    assert konten == [{"username": "hn.food", "owner_id": "3", "voller_name": "HN", "privat": False}]
    assert aufrufe == ["account_serp", "topsearch_flat"]
    assert db.meta_hole("ig_kontosuche_weg") == "topsearch_flat"
    assert instagram._konten_aus({"users": [{"user": {"username": "a"}}, {"username": "b"}]})[1]["username"] == "b"
