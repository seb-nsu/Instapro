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


def test_sperre_laesst_andere_laufen():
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
