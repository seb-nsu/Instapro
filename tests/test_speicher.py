from instapro import db, export, geheim
from instapro.module import merken, speicher


def test_kontaktdaten_entfernt():
    t = speicher.ohne_kontaktdaten("Mail: max@beispiel.de, Tel. 07131 123456 oder +49 171 2345678. Seit 2019.")
    assert "beispiel.de" not in t and "123456" not in t and "2345678" not in t and "2019" in t


def test_csv_formelschutz():
    assert export.zelle("=HYPERLINK(1)") == "'=HYPERLINK(1)"
    assert export.zelle("@x") == "'@x" and export.zelle("ok") == "ok"
    text = export.csv_text([{"a": "=1+1", "b": None}])
    assert "'=1+1" in text and text.startswith("﻿")


def test_schwaerzen():
    t = geheim.schwaerze("https://api.telegram.org/bot123456:ABCdefGHIjklMNOpqrSTUvwx/getUpdates "
                         "ghp_abcdefghijklmnopqrstuvwxyz sessionid=abc%3A123; csrftoken=zzz")
    assert "ABCdef" not in t and "ghp_abc" not in t and "abc%3A123" not in t and "zzz" not in t


def test_inhalt_und_volltext():
    speicher.inhalt_speichern({"url": "https://x.test/1", "plattform": "web", "titel": "Über Schränke",
                               "webtext": "Ein Werkzeug namens Markitdown wandelt Dateien."})
    speicher.inhalt_speichern({"url": "https://x.test/1", "notiz": None, "caption": "neu"})
    assert len(merken.suche("markit")) == 1
    assert len(merken.suche("schranke")) == 1          # Umlaute ohne Akzent
    assert merken.suche("nichtda") == []
    i = merken.suche("")[0]
    assert i["caption"] == "neu" and i["titel"] == "Über Schränke"
    merken.setze(i["id"], status="wichtig", notiz="merken!")
    assert merken.suche("merken", status="wichtig")


def test_repo_merken_ohne_pruefung():
    name = speicher.repo_merken("Foo/Bar", inhalt_url="https://i/p/1", fundort="caption", stufe=2, pruefen=False)
    assert name == "foo/bar"
    speicher.repo_merken("foo/bar", inhalt_url="https://i/p/1", fundort="caption", stufe=1, pruefen=False)
    f = db.abfrage("SELECT * FROM fundstellen")
    assert len(f) == 1 and f[0]["stufe"] == 1


def test_repo_unsicher_und_nicht_vorhanden(monkeypatch):
    from instapro.quellen import github
    monkeypatch.setattr(github, "repo_daten", lambda n: None)
    assert speicher.repo_merken("x/y", inhalt_url="u", fundort="ocr", stufe=4) is None
    assert db.abfrage("SELECT * FROM repos") == []
    assert speicher.repo_merken("x/y", inhalt_url="u", fundort="link", stufe=1) == "x/y"
    assert db.eins("SELECT existiert FROM repos")["existiert"] == 0
