"""Seitenleiste der Oberfläche, mit einem Worker, der nichts tut."""
from pathlib import Path

import pytest

from instapro import pacing, worker
from instapro.quellen import instagram

APP = str(Path(__file__).resolve().parent.parent / "instapro" / "app.py")


@pytest.fixture
def oberflaeche(monkeypatch):
    st = pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest
    w = worker.Worker()
    monkeypatch.setattr(w, "start", lambda: None)
    monkeypatch.setattr(worker, "Worker", lambda: w)
    st.cache_resource.clear()
    yield w, AppTest.from_file(APP, default_timeout=30)
    st.cache_resource.clear()
    pacing.anhalten.clear()


def _knopf(at, text):
    return next(b for b in at.sidebar.button if text in b.label)


def test_knoepfe_stehen_ueber_den_statuszeilen(oberflaeche):
    """Sonst rutscht beim Aktualisieren „Anhalten“ unter den Mauszeiger."""
    w, at = oberflaeche
    w.aktuell = {"eingabe": "https://example.org"}
    at.run()
    assert not at.exception
    assert [e.type for e in at.sidebar][:4] == ["sidebar", "title", "button", "button"]
    _knopf(at, "Aktualisieren").click().run()
    assert not w.pause.is_set() and not pacing.anhalten.is_set()
    _knopf(at, "Anhalten").click().run()
    assert w.pause.is_set() and pacing.anhalten.is_set()
    assert [e.type for e in at.sidebar][:4] == ["sidebar", "title", "button", "button"]
    _knopf(at, "Fortsetzen").click().run()
    assert not w.pause.is_set() and not pacing.anhalten.is_set()


def test_abgelaufene_anmeldung_nennt_den_grund(oberflaeche, monkeypatch):
    w, at = oberflaeche
    monkeypatch.setattr(worker, "zeitplan", lambda: None)
    monkeypatch.setattr(worker, "naechster_auftrag", lambda: {"eingabe": "x"})

    def abgelaufen(a):
        w.halt.set()
        raise instagram.SitzungAbgelaufen("Sitzung abgelaufen")
    monkeypatch.setattr(worker, "bearbeite", abgelaufen)
    w.run()
    assert w.pause.is_set()
    at.run()
    assert "Von selbst angehalten: Sitzung abgelaufen" in at.sidebar.error[0].value


# ----------------------------------------------- Zustände der Oberfläche ----

@pytest.fixture
def ohne_karte(monkeypatch):
    from instapro import landkarte
    monkeypatch.setattr(landkarte, "bestand", lambda *a, **k: {})


def _repo(name, **felder):
    from instapro import db
    from instapro.module import speicher
    speicher.repo_merken(name, inhalt_url="https://www.instagram.com/p/A1/", fundort="link", stufe=1, pruefen=False)
    for k, v in felder.items():
        db.ausfuehren(f"UPDATE repos SET {k} = ? WHERE full_name = ?", (v, name))


def _tabelle(at):
    """Zeilen der Repo-Tabelle (Editor-Tabellen kennt AppTest nur als DataFrame)."""
    return next((d.value for d in at.tabs[2].dataframe if "stand" in d.value.columns), None)


def _texte(liste):
    return " ".join(e.value for e in liste)


def test_leer_sagt_was_zu_tun_ist(oberflaeche):
    _, at = oberflaeche
    at.run()
    assert not at.exception
    assert "Noch keine Repos" in _texte(at.tabs[0].info) and "Noch keine Repos" in _texte(at.tabs[2].info)
    assert "Noch nichts gemerkt" in _texte(at.tabs[3].info)
    at.tabs[1].text_area[0].set_value("nur Text ohne Link").run()
    next(b for b in at.tabs[1].button if b.label == "Einreihen").click().run()
    assert "Kein Link" in _texte(at.tabs[1].warning)
    assert at.tabs[1].text_area[0].value == "nur Text ohne Link"        # Eingabe bleibt stehen


def test_filter_nach_stand_und_projekt(oberflaeche, ohne_karte):
    _repo("a/eins", projekt="Alpha, Beta")
    _repo("a/zwei", status="geprueft")
    _repo("a/drei", status="verworfen", projekt="Alpha")
    _, at = oberflaeche
    at.run()
    assert not at.exception

    def namen():
        t = _tabelle(at)
        return set() if t is None else {r.rsplit("/", 1)[1] for r in t["repo"]}
    assert namen() == {"eins", "zwei"}
    stand = next(m for m in at.tabs[2].multiselect if m.label == "Stand")
    projekt = next(m for m in at.tabs[2].multiselect if m.label == "Projekt")
    assert stand.options == ["neu", "geprüft", "übernommen", "verworfen"]
    assert projekt.options == ["(ohne Projekt)", "Alpha", "Beta"]
    projekt.set_value(["Alpha"]).run()
    assert namen() == {"eins"}
    next(m for m in at.tabs[2].multiselect if m.label == "Stand").set_value(["neu", "verworfen"]).run()
    assert namen() == {"eins", "drei"}
    next(m for m in at.tabs[2].multiselect if m.label == "Projekt").set_value(["(ohne Projekt)"]).run()
    assert namen() == set() and "Kein Repo passt" in _texte(at.tabs[2].info)


def test_verlesener_name_mit_vorschlag(oberflaeche, ohne_karte, monkeypatch):
    import json
    from instapro import db
    from instapro.module import vorschlaege
    _repo("a/verlesen", existiert=0, vorschlaege=json.dumps(
        [{"full_name": "A/Richtig", "beschreibung": "x", "sterne": 3, "aehnlich": 0.9}]))
    _, at = oberflaeche
    at.run()
    assert not at.exception and _tabelle(at) is None

    def kaputt(*a):
        raise RuntimeError("GitHub weg")
    monkeypatch.setattr(vorschlaege, "annehmen", kaputt)
    next(b for b in at.tabs[2].button if b.label == "Das ist es").click().run()
    assert not at.exception and "GitHub weg" in _texte(at.tabs[2].error)
    next(b for b in at.tabs[2].button if b.label == "Verwerfen").click().run()
    assert db.eins("SELECT status FROM repos")["status"] == "verworfen" and vorschlaege.liste() == []


def test_landkarte_nicht_erreichbar_bremst_nicht_jeden_klick(monkeypatch, tmp_path):
    from instapro import einstellungen, landkarte
    from instapro.quellen import github
    einstellungen.speichere({"landkarte": {"pfad": str(tmp_path / "fehlt")}})
    aufrufe = []

    def weg(*a, **k):
        aufrufe.append(1)
        raise github.requests.ConnectionError("kein Netz")
    monkeypatch.setattr(github, "anfrage", weg)
    assert landkarte.bestand() == {} and landkarte.bestand() == {}
    assert len(aufrufe) == 1 and "kein Netz" in landkarte.fehler()
    monkeypatch.setattr(landkarte, "_lies", lambda datei: {"repos": {"A/B": {}}} if datei == "eingang.json" else {})
    assert landkarte.bestand(neu_laden=True) == {"a/b": "Eingang: neu"} and landkarte.fehler() == ""


def test_viele_beitraege_seitenweise(oberflaeche):
    from instapro.module import speicher
    for n in range(35):
        speicher.inhalt_speichern({"url": f"https://x.test/{n}", "plattform": "web", "titel": f"T{n}"})
    _, at = oberflaeche
    at.run()

    def beitraege():
        return sum(1 for b in at.tabs[3].button if b.key and b.key.startswith("sp"))
    assert not at.exception and beitraege() == 30
    next(n for n in at.tabs[3].number_input if n.label.startswith("Seite")).set_value(2).run()
    assert beitraege() == 5
