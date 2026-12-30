import json
from pathlib import Path

from instapro import db, pacing, worker

HIER = Path(__file__).resolve().parent.parent


def test_einreihen_ohne_doppelte():
    t = "https://www.instagram.com/p/X1/\nhttps://www.instagram.com/gittrend.io/\nhttps://github.com/a/b"
    assert worker.links_einreihen(t) == 3
    assert worker.links_einreihen(t) == 0
    arten = {a["eingabe"]: a["art"] for a in db.abfrage("SELECT * FROM auftraege")}
    assert arten["https://www.instagram.com/gittrend.io/"] == "account"


def _anmelden():
    from instapro import einstellungen
    from instapro.quellen import instagram
    cfg = einstellungen.lade()
    cfg["instagram"]["account"] = "zweit"
    einstellungen.speichere(cfg)
    instagram.speichere_session("zweit", {"sessionid": "x"})


def test_ohne_anmeldung_warten_instagram_links():
    from instapro import einstellungen
    einstellungen.speichere({"instagram": {"weg": "konto"}})
    worker.links_einreihen("https://www.instagram.com/p/X1/\nhttps://example.org/artikel")
    a = worker.naechster_auftrag()
    assert a["eingabe"].startswith("https://example.org")
    db.ausfuehren("UPDATE auftraege SET status = 'fertig' WHERE id = ?", (a["id"],))
    assert worker.naechster_auftrag() is None
    _anmelden()
    assert worker.naechster_auftrag()["eingabe"].startswith("https://www.instagram.com")


def test_unvollstaendige_nachholen():
    alt = "0 Repo(s); ohne Anmeldung gelesen (nur Beschreibung); Bio nicht lesbar"
    for code, ergebnis in (("A", alt), ("B", "1 Repo(s)"), ("C", alt)):
        worker.links_einreihen(f"https://www.instagram.com/p/{code}/")
        db.ausfuehren("UPDATE auftraege SET status = 'fertig', ergebnis = ? WHERE status = 'wartend'", (ergebnis,))
    worker.links_einreihen("https://www.instagram.com/p/C/")          # schon neu geteilt: nicht doppelt
    assert worker.unvollstaendige() == 1
    assert worker.unvollstaendige_nachholen() == 1
    assert worker.unvollstaendige() == 0
    offen = [a["eingabe"] for a in db.abfrage("SELECT eingabe FROM auftraege WHERE status = 'wartend'")]
    assert sorted(offen) == ["https://www.instagram.com/p/A/", "https://www.instagram.com/p/C/"]


def test_sperre_laesst_andere_laufen():
    _anmelden()
    worker.links_einreihen("https://www.instagram.com/p/X1/\nhttps://example.org/artikel")
    pacing.sperre(30, "test")
    a = worker.naechster_auftrag()
    assert a["eingabe"].startswith("https://example.org")
    pacing.entsperre()
    assert worker.naechster_auftrag()["eingabe"].startswith("https://www.instagram.com")


def test_bearbeite_fehler_und_erneut(monkeypatch):
    worker.links_einreihen("https://example.org/x")
    monkeypatch.setattr(worker, "_ausfuehren", lambda a: (_ for _ in ()).throw(RuntimeError("kaputt")))
    for _ in range(worker.MAX_VERSUCHE):
        a = worker.naechster_auftrag()
        worker.bearbeite(a)
    assert db.eins("SELECT status FROM auftraege")["status"] == "fehler"


def test_gesperrt_bleibt_wartend(monkeypatch):
    _anmelden()
    worker.links_einreihen("https://www.instagram.com/p/X1/")

    def gesperrt(a):
        raise pacing.Gesperrt(pacing.sperre(30))
    monkeypatch.setattr(worker, "_ausfuehren", gesperrt)
    worker.bearbeite(worker.naechster_auftrag())
    assert db.eins("SELECT status, versuche FROM auftraege") == {"status": "wartend", "versuche": 0}


def test_workflow_aktuell():
    from instapro.eingang_einrichten import workflow_text
    datei = HIER / "eingang-action" / ".github" / "workflows" / "telegram-eingang.yml"
    assert datei.read_text(encoding="utf-8") == workflow_text(), "Workflow neu erzeugen (siehe CLAUDE.md)"


def test_telegram_links_aus():
    import importlib.util
    spec = importlib.util.spec_from_file_location("tg", HIER / "eingang-action" / "telegram_to_issues.py")
    tg = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tg)
    text, urls = tg.links_aus({"text": "schau https://www.instagram.com/reel/A1/ und hier",
                               "entities": [{"type": "text_link", "url": "https://github.com/a/b"}]})
    assert urls == ["https://www.instagram.com/reel/A1/", "https://github.com/a/b"]
    assert json.dumps(urls)


def test_anhalten_greift_mitten_im_auftrag(monkeypatch):
    import pytest
    monkeypatch.setattr(pacing.time, "sleep", lambda s: None)    # Pausen sind mindestens 20 s
    worker.anhalten(True)
    with pytest.raises(pacing.Angehalten):
        pacing.warte()
    pacing.warte(anhaltbar=False)                    # Anmeldeprüfung geht trotzdem
    worker.links_einreihen("https://example.org/y")
    a = worker.naechster_auftrag()
    monkeypatch.setattr(worker, "_ausfuehren", lambda a: pacing.warte())
    worker.bearbeite(a)
    zeile = db.eins("SELECT status, fehler, versuche FROM auftraege WHERE id = ?", (a["id"],))
    assert zeile["status"] == "wartend" and zeile["fehler"] == "angehalten" and zeile["versuche"] == 0
    worker.anhalten(False)
    assert not pacing.anhalten.is_set()


def test_lokal_suche_abbrechen():
    lid = db.ausfuehren("INSERT INTO lokal_laeufe (ort, radius_km, lat, lon, parameter, gemeinden, erstellt) "
                        "VALUES ('Heilbronn', 20, 49.1, 9.2, '{}', '[]', ?)", (db.jetzt(),))
    worker.neu("lokal", str(lid))
    db.ausfuehren("UPDATE auftraege SET status = 'laeuft' WHERE art = 'lokal'")
    worker.lokal_abbrechen(lid)
    assert db.eins("SELECT status FROM auftraege WHERE art = 'lokal'")["status"] == "abgebrochen"
    assert db.eins("SELECT fertig FROM lokal_laeufe WHERE id = ?", (lid,))["fertig"]
    assert pacing.anhalten.is_set()
    worker.anhalten(False)


def test_nichts_wird_von_selbst_abgeholt(monkeypatch):
    """Eingang und beobachtete Accounts nur auf Knopfdruck, auch wenn alles eingerichtet ist."""
    from instapro import einstellungen, telegram_direkt
    einstellungen.speichere({"eingang": {"repo": "a/eingang", "abruf_minuten": 60, "chat_id": "42"}})
    monkeypatch.setattr(telegram_direkt, "aktiv", lambda: True)
    geholt = []
    monkeypatch.setattr(worker, "eingang_abholen", lambda: geholt.append(1))
    db.ausfuehren("INSERT INTO beobachtet (plattform, name, aktiv) VALUES ('youtube', '@kanal', 1)")
    worker.zeitplan()
    worker.einmal()
    assert geholt == []
    assert db.abfrage("SELECT * FROM auftraege") == []
    assert worker.beobachtete_einreihen() == 1          # der Knopf reiht weiter ein
