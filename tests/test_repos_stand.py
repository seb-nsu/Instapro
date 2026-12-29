"""Repos aus der Auswertung, verlesene Namen, Stand und Projekt, Umstellung alter Datenbanken, Nachtrag."""
import hashlib
import json
import sqlite3

import pytest

from instapro import cli, db, einstellungen
from instapro.module import auswerten, nachtrag, speicher, vorschlaege
from instapro.quellen import github

BEITRAG = {"url": "https://www.instagram.com/p/A1/", "plattform": "instagram", "autor": "dev.one",
           "caption": "Drei Tools, Namen im Bild", "ocr_text": "acme / tool-eins"}


def _daten(name: str) -> dict:
    return {"full_name": name, "github_id": 1, "url": f"https://github.com/{name}", "beschreibung": "B", "sterne": 5,
            "sprache": "Python", "lizenz": "MIT", "topics": [], "archiviert": False, "fork": False, "letzter_push": ""}


@pytest.fixture
def gh(monkeypatch):
    """GitHub ohne Netz: nur die Namen in `da` gibt es. Sterne sind verboten."""
    da = {"acme/tool-eins": "Acme/Tool-Eins", "acme/skill": "acme/skill"}
    monkeypatch.setattr(github, "repo_daten", lambda n: _daten(da[n.lower()]) if n.lower() in da else None)
    monkeypatch.setattr(github, "stern", lambda *a, **k: pytest.fail("Stern gesetzt"))
    return da


def _inhalt(d=BEITRAG) -> dict:
    return db.eins("SELECT * FROM inhalte WHERE id = ?", (speicher.inhalt_speichern(d),))


def _eintrag(**kw) -> dict:
    return {"art": "tool", "name": "X", "zweck": "", "nutzen": "", "einbinden": "", "wo": "nicht genannt",
            "frei": True, **kw}


def _ergebnis(*eintraege, **kw) -> dict:
    return {"zusammenfassung": "", "wert": "hoch", "koeder": "", "merken": "", "nuetzlich": list(eintraege), **kw}


def _gespeichert(i: dict, ergebnis: dict) -> None:
    """Wie ein Lauf vor diesem Stand: Auswertung da, Repos nicht eingetragen."""
    db.ausfuehren("INSERT INTO auswertungen (inhalt_id, ergebnis, modell, stand, erstellt) VALUES (?, ?, 'm', ?, ?)",
                  (i["id"], json.dumps(ergebnis), i["aktualisiert"], db.jetzt()))


# ------------------------------------------------ Repos aus der Auswertung ----

def test_repos_im_ergebnis():
    f = auswerten.repos_im_ergebnis(_ergebnis(
        _eintrag(art="repo", name="Acme/Tool-Eins"),
        _eintrag(art="repo", name="Tool Zwei", wo="GitHub: acme/zwei"),
        _eintrag(art="skill", einbinden="Allgemein: npx skills add acme/skill"),
        _eintrag(wo="https://github.com/acme/drei.git."),
        _eintrag(name="HTML/CSS", zweck="für HTML/CSS und 24/7", einbinden="npm install @scope/paket"),
        zusammenfassung="Mehr auf github.com/acme/vier"))
    assert {k: v["stufe"] for k, v in f.items()} == {
        "acme/tool-eins": 3, "acme/zwei": 3, "acme/skill": 3, "acme/drei": 3, "html/css": 4, "acme/vier": 3}


def test_auswerten_traegt_repos_ein(gh, monkeypatch):
    i = _inhalt()
    monkeypatch.setattr(auswerten, "frage_claude", lambda t, m: _ergebnis(
        _eintrag(art="repo", name="acme/tool-eins", zweck="Fragen an chef@example.org"), _eintrag(name="HTML/CSS")))
    auswerten.auswerten(i)
    r = db.abfrage("SELECT full_name, anzeige, status, existiert FROM repos")
    assert r == [{"full_name": "acme/tool-eins", "anzeige": "Acme/Tool-Eins", "status": "neu", "existiert": 1}]
    f = db.eins("SELECT fundort, stufe, textauszug FROM fundstellen")
    assert (f["fundort"], f["stufe"]) == ("auswertung", 3)
    assert "example.org" not in f["textauszug"] and "steht so nicht im Beitrag" in f["textauszug"]
    # was nur Claude genannt hat, gilt beim nächsten Mal nicht als „bei GitHub geprüft aus diesem Beitrag“
    assert auswerten.regeln(i)["repos"] == []


def test_auswertung_bleibt_wenn_github_ausfaellt(monkeypatch):
    def kaputt(n):
        raise github.requests.ConnectionError("weg")
    monkeypatch.setattr(github, "repo_daten", kaputt)
    monkeypatch.setattr(auswerten, "frage_claude", lambda t, m: _ergebnis(_eintrag(art="repo", name="a/bb")))
    i = _inhalt()
    auswerten.auswerten(i)
    assert auswerten.gespeichert(i["id"])["nuetzlich"][0]["name"] == "a/bb"


# --------------------------------------------------------- Verlesene Namen ----

def test_verlesener_name_bleibt_stehen_und_wird_nicht_ersetzt(gh, monkeypatch):
    assert speicher.repo_merken("acme/t00l-eins", inhalt_url="u", fundort="ocr", stufe=3) is None
    assert vorschlaege.offen() == ["acme/t00l-eins"]
    monkeypatch.setattr(github, "aehnliche", lambda n: [{"full_name": "Acme/Tool-Eins", "beschreibung": "", "sterne": 5,
                                                          "aehnlich": 0.95}])
    assert vorschlaege.suchen() == 1 and vorschlaege.offen() == []
    assert [r["full_name"] for r in db.abfrage("SELECT full_name FROM repos")] == ["acme/t00l-eins"]
    u = vorschlaege.liste()[0]
    assert u["inhalt_url"] == "u" and u["vorschlaege"][0]["full_name"] == "Acme/Tool-Eins"
    # erst der Nutzer entscheidet
    db.ausfuehren("UPDATE repos SET projekt = 'Alpha'")
    assert vorschlaege.annehmen("acme/t00l-eins", "Acme/Tool-Eins") == "acme/tool-eins"
    assert vorschlaege.liste() == []
    neu = db.eins("SELECT status, projekt, existiert FROM repos WHERE full_name = 'acme/tool-eins'")
    assert neu == {"status": "neu", "projekt": "Alpha", "existiert": 1}
    alt = db.eins("SELECT status, ersetzt_durch FROM repos WHERE full_name = 'acme/t00l-eins'")
    assert alt == {"status": "verworfen", "ersetzt_durch": "acme/tool-eins"}
    assert "gelesen als acme/t00l-eins" in db.eins("SELECT textauszug FROM fundstellen WHERE repo = 'acme/tool-eins'")["textauszug"]


def test_suche_hoert_bei_drosselung_auf(gh, monkeypatch):
    for n in ("a/eins", "a/zwei"):
        speicher.repo_merken(n, inhalt_url="u", fundort="link", stufe=1)
    aufrufe = []

    def gedrosselt(n):
        aufrufe.append(n)
        raise github.GitHubFehler("Limit")
    monkeypatch.setattr(github, "aehnliche", gedrosselt)
    assert vorschlaege.suchen() == 0 and len(aufrufe) == 1 and len(vorschlaege.offen()) == 2


class _Antwort:
    def __init__(self, status, items=()):
        self.status_code, self._i = status, list(items)

    def json(self):
        return {"items": self._i}


def test_aehnliche_namen(monkeypatch):
    fragen = []

    def anfrage(methode, pfad, params=None):
        fragen.append(params["q"])
        if params["q"].startswith("user:"):
            return _Antwort(422)                       # den verlesenen Besitzer gibt es nicht
        return _Antwort(200, [{"full_name": "ganz/anders", "stargazers_count": 9999},
                              {"full_name": "THU-MAIC/OpenMAIC", "stargazers_count": 10, "description": None}])
    monkeypatch.setattr(github, "anfrage", anfrage)
    assert [f["full_name"] for f in github.aehnliche("thu-haic/openmaic")] == ["THU-MAIC/OpenMAIC"]
    assert fragen == ["openmaic in:name", "user:thu-haic"]
    github.aehnliche("thu-haic/openmaic")
    assert len(fragen) == 2                            # zweites Mal aus dem Zwischenspeicher
    assert github._aehnlichkeit("acme/t00l-e1ns", "Acme/tool-eins") == 1


# -------------------------------------------------- Umstellung und Nachtrag ----

ALTES_SCHEMA = """
CREATE TABLE repos (full_name TEXT PRIMARY KEY, anzeige TEXT, github_id INTEGER, url TEXT, beschreibung TEXT,
    sterne INTEGER, sprache TEXT, lizenz TEXT, topics TEXT, archiviert INTEGER, fork INTEGER, letzter_push TEXT,
    existiert INTEGER, status TEXT NOT NULL DEFAULT 'neu', fuer_extern INTEGER NOT NULL DEFAULT 0,
    erstmals TEXT NOT NULL, zuletzt TEXT NOT NULL, geprueft_am TEXT);
INSERT INTO repos (full_name, existiert, status, erstmals, zuletzt) VALUES
    ('a/neu', 1, 'neu', 't', 't'), ('a/angesehen', 1, 'angesehen', 't', 't'),
    ('a/uebernommen', 1, 'uebernommen', 't', 't'), ('a/verworfen', 1, 'verworfen', 't', 't');
"""


def test_alte_datenbank_wird_umgestellt(gh, daten):
    con = sqlite3.connect(daten / "instapro.db")
    con.executescript(ALTES_SCHEMA)
    con.close()
    def stand():
        return {r["full_name"]: r["status"] for r in db.abfrage("SELECT full_name, status FROM repos")}
    soll = {"a/neu": "neu", "a/angesehen": "geprueft", "a/uebernommen": "uebernommen", "a/verworfen": "verworfen"}
    assert stand() == soll
    assert db.eins("SELECT projekt, vorschlaege, ersetzt_durch FROM repos LIMIT 1") == {
        "projekt": None, "vorschlaege": None, "ersetzt_durch": None}
    sicherung = sqlite3.connect(daten / "sicherung" / "vor-umstellung-stand.db")
    assert sicherung.execute("SELECT status FROM repos WHERE full_name = 'a/angesehen'").fetchone() == ("angesehen",)
    sicherung.close()
    db.schliessen()
    assert stand() == soll                             # zweites Öffnen ändert nichts


def _alter_bestand() -> None:
    i = _inhalt()
    _gespeichert(i, _ergebnis(_eintrag(art="repo", name="acme/tool-eins"), _eintrag(art="repo", name="acme/verlesen"),
                              _eintrag(art="repo", name="acme/bekannt"), _eintrag(name="HTML/CSS")))
    speicher.repo_merken("acme/bekannt", inhalt_url="u", fundort="link", stufe=1, pruefen=False)
    db.ausfuehren("UPDATE repos SET status = 'uebernommen', projekt = 'Alpha'")


def _namen(plan, schl):
    return [e["name"] for e in plan[schl]]


def test_nachtrag_vorschau_aendert_nichts(gh, daten, capsys):
    _alter_bestand()
    db.schliessen()
    vorher = hashlib.sha256((daten / "instapro.db").read_bytes()).hexdigest()
    assert cli.main(["nachtrag"]) == 0
    aus = capsys.readouterr().out
    assert "VORSCHAU" in aus and "eingetragen (Stand „neu“): 1" in aus and "gekennzeichnet: 1" in aus
    assert "acme/bekannt" not in aus
    assert hashlib.sha256((daten / "instapro.db").read_bytes()).hexdigest() == vorher
    assert not (daten / "sicherung").exists()
    assert len(db.abfrage("SELECT 1 FROM repos")) == 1


def test_nachtrag_ausfuehren(gh, daten):
    _alter_bestand()
    assert cli.main(["nachtrag", "--ausfuehren"]) == 0
    r = {x["full_name"]: (x["status"], x["existiert"], x["projekt"]) for x in db.abfrage("SELECT * FROM repos")}
    assert r == {"acme/tool-eins": ("neu", 1, None), "acme/verlesen": ("neu", 0, None),
                 "acme/bekannt": ("uebernommen", None, "Alpha")}
    assert len(list((daten / "sicherung").glob("vor-nachtrag-*.db"))) == 1
    plan, gesichert = nachtrag.ausfuehren()            # noch einmal: nichts mehr zu tun
    assert not plan["eintragen"] and not plan["kennzeichnen"] and gesichert == ""


def test_nachtrag_macht_nach_drosselung_weiter(gh, monkeypatch):
    _alter_bestand()
    echt = github.repo_daten

    def gedrosselt(n):
        if n == "acme/verlesen":
            raise github.GitHubFehler("Limit erreicht")
        return echt(n)
    monkeypatch.setattr(github, "repo_daten", gedrosselt)
    plan, _ = nachtrag.ausfuehren()
    assert _namen(plan, "eintragen") == ["acme/tool-eins"] and "acme/verlesen" in _namen(plan, "ungeprueft")
    assert "Limit erreicht" in nachtrag.bericht(plan)
    monkeypatch.setattr(github, "repo_daten", echt)
    plan, _ = nachtrag.ausfuehren()
    assert plan["eintragen"] == [] and _namen(plan, "kennzeichnen") == ["acme/verlesen"]


def test_nachtrag_auch_aus_texten(gh):
    _inhalt({**BEITRAG, "ocr_text": "github.com/acme/skill und src/app"})
    assert nachtrag.planen()["eintragen"] == []
    assert _namen(nachtrag.planen(auch_texte=True), "eintragen") == ["acme/skill"]


def test_kopie_wird_auch_nach_fehler_verlassen(daten):
    speicher.inhalt_speichern(BEITRAG)
    with pytest.raises(ValueError), db.auf_kopie() as ort:
        db.ausfuehren("DELETE FROM inhalte")
        raise ValueError
    assert not ort.exists() and db.datei() == einstellungen.pfad("instapro.db")
    assert len(db.abfrage("SELECT 1 FROM inhalte")) == 1
