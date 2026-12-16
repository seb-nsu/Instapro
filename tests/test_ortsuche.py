from instapro import db, pacing
from instapro.quellen import instagram


def test_orte_aus_beiden_formaten():
    alt = {"places": [{"place": {"slug": "hn", "location": {"pk": 1, "name": "Heilbronn", "lat": 49.1, "lng": 9.2}}}]}
    neu = {"items": [{"location": {"pk": "2", "name": "Marktplatz", "lat": 49.14, "lng": 9.21}, "title": "x"}]}
    assert instagram._orte_aus(alt)[0]["id"] == "1"
    assert instagram._orte_aus(neu) == [{"id": "2", "name": "Marktplatz", "slug": None, "lat": 49.14, "lng": 9.21}]
    assert instagram._orte_aus({"status": "ok"}) == []


def test_orte_suchen_probiert_naechsten_weg(monkeypatch):
    aufrufe = []

    def anfrage(L, weg, name):
        aufrufe.append(weg)
        if weg == "topsearch_alt":
            return {"places": []}
        if weg == "topsearch_api":
            raise RuntimeError("kaputt")
        return {"items": [{"location": {"pk": 5, "name": "Ort", "lat": 1.0, "lng": 2.0}}]}

    monkeypatch.setattr(instagram, "loader", lambda: object())
    monkeypatch.setattr(instagram, "_ortsuche_anfrage", anfrage)
    monkeypatch.setattr(pacing, "warte", lambda *a, **k: None)
    assert [o["id"] for o in instagram.orte_suchen("Heilbronn")] == ["5"]
    assert aufrufe == ["topsearch_alt", "topsearch_api", "fbsearch_places"]
    assert db.meta_hole("ig_ortsuche_weg") == "fbsearch_places"
    aufrufe.clear()
    instagram.orte_suchen("Weinsberg")
    assert aufrufe == ["fbsearch_places"]          # funktionierender Weg zuerst


def test_orte_suchen_protokolliert_leeres_ergebnis(monkeypatch):
    monkeypatch.setattr(instagram, "loader", lambda: object())
    monkeypatch.setattr(instagram, "_ortsuche_anfrage", lambda L, w, n: {})
    monkeypatch.setattr(pacing, "warte", lambda *a, **k: None)
    assert instagram.orte_suchen("Nirgendwo") == []
    zeile = db.eins("SELECT * FROM protokoll ORDER BY rowid DESC LIMIT 1")
    assert "Nirgendwo" in zeile["text"] and "leer" in zeile["text"]
