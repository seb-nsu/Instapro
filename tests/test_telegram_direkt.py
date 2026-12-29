from instapro import db, einstellungen, geheim, worker
from instapro import telegram_direkt as tgd
from instapro.quellen import github


class Antwort:
    def __init__(self, code, daten):
        self.status_code, self._d = code, daten

    def json(self):
        return self._d


def _github(monkeypatch, antworten):
    aufrufe = []

    def anfrage(methode, pfad, **kw):
        aufrufe.append((methode, pfad))
        for muster, a in antworten.items():
            if muster in pfad:
                return a
        return Antwort(404, {})
    monkeypatch.setattr(github, "anfrage", anfrage)
    return aufrufe


def test_abrechnung_wird_erkannt(monkeypatch):
    _github(monkeypatch, {
        "/runs/7/jobs": Antwort(200, {"jobs": [{"id": 9, "conclusion": "failure", "steps": []}]}),
        "/check-runs/9/annotations": Antwort(200, [{"message": "The job was not started because recent account "
                                                              "payments have failed or your spending limit needs "
                                                              "to be increased."}]),
        "telegram-eingang.yml/runs": Antwort(200, {"workflow_runs": [
            {"id": 7, "status": "completed", "conclusion": "failure", "created_at": tgd._jetzt().isoformat()}]}),
    })
    z = tgd.action_pruefen("a/b")
    assert not z["ok"] and z["abrechnung"] and "billing" in z["meldung"]
    assert tgd.letzter_zustand()["abrechnung"]


def test_action_ok_und_zu_alt(monkeypatch):
    lauf = {"id": 1, "status": "completed", "conclusion": "success", "created_at": tgd._jetzt().isoformat()}
    _github(monkeypatch, {"telegram-eingang.yml/runs": Antwort(200, {"workflow_runs": [lauf]})})
    assert tgd.action_pruefen("a/b")["ok"]
    lauf["created_at"] = "2020-01-01T00:00:00Z"
    z = tgd.action_pruefen("a/b")
    assert not z["ok"] and not z["abrechnung"]


def _bot(monkeypatch, updates):
    monkeypatch.setattr(geheim, "hole", lambda name: "123:abc" if name == tgd.BOT else "")
    cfg = einstellungen.lade()
    cfg["eingang"]["chat_id"] = "42"
    einstellungen.speichere(cfg)
    bestaetigt = []

    def get(url, params=None, timeout=None):
        if params and "offset" in params:
            bestaetigt.append(params["offset"])
            return Antwort(200, {"result": []})
        return Antwort(200, {"result": updates})
    monkeypatch.setattr(tgd.requests, "get", get)
    return bestaetigt


def test_direktabruf_nur_eigener_chat_und_ohne_doppelte(monkeypatch):
    updates = [
        {"update_id": 10, "message": {"chat": {"id": 42}, "text": "schau https://github.com/a/b"}},
        {"update_id": 11, "message": {"chat": {"id": 99}, "text": "https://github.com/fremd/x"}},
        {"update_id": 12, "message": {"chat": {"id": 42}, "text": "Reel",
                                      "entities": [{"type": "text_link", "url": "https://www.instagram.com/p/Q1/"}]}},
    ]
    bestaetigt = _bot(monkeypatch, updates)
    assert tgd.abholen(lambda t: worker.links_einreihen(t, "telegram")) == 2
    eingaben = {a["eingabe"] for a in db.abfrage("SELECT eingabe FROM auftraege")}
    assert "https://github.com/fremd/x" not in str(eingaben)
    assert bestaetigt == [13]
    assert tgd.gesehen() == {"10", "12"}
    db.ausfuehren("UPDATE auftraege SET status = 'fertig'")
    assert tgd.abholen(lambda t: worker.links_einreihen(t, "telegram")) == 0   # schon gesehen


def test_eingang_weicht_bei_abrechnung_aus(monkeypatch):
    _bot(monkeypatch, [{"update_id": 5, "message": {"chat": {"id": 42}, "text": "https://github.com/a/b"}}])
    cfg = einstellungen.lade()
    cfg["eingang"]["repo"] = "a/eingang"
    einstellungen.speichere(cfg)
    geschlossen = []
    monkeypatch.setattr(github, "eingang_issues", lambda repo: [
        {"nr": 3, "titel": "https://github.com/c/d", "text": "https://github.com/c/d\n<!-- tg:5 -->"}])
    monkeypatch.setattr(github, "eingang_schliessen", lambda repo, nr, notiz="": geschlossen.append((nr, notiz)))
    monkeypatch.setattr(tgd, "action_pruefen", lambda repo: {"ok": False, "abrechnung": True, "meldung": "Abrechnung"})
    n = worker.eingang_abholen()
    # Issue mit tg:5 wurde zuerst übernommen, der Direktabruf überspringt dieselbe Nachricht
    assert n == 1 and not geschlossen
    assert db.meta_hole("telegram_direkt_zuletzt")
    assert any("Abrechnung" in p["text"] for p in db.abfrage("SELECT text FROM protokoll"))


def test_issue_schon_direkt_uebernommen_wird_geschlossen(monkeypatch):
    tgd.merke_gesehen(["7"])
    cfg = einstellungen.lade()
    cfg["eingang"]["repo"] = "a/eingang"
    einstellungen.speichere(cfg)
    geschlossen = []
    monkeypatch.setattr(github, "eingang_issues", lambda repo: [
        {"nr": 4, "titel": "x", "text": "https://github.com/c/d\n<!-- tg:7 -->"}])
    monkeypatch.setattr(github, "eingang_schliessen", lambda repo, nr, notiz="": geschlossen.append(nr))
    monkeypatch.setattr(tgd, "action_pruefen", lambda repo: {"ok": True, "meldung": ""})
    assert worker.eingang_abholen() == 0 and geschlossen == [4]


def test_token_nicht_im_fehler(monkeypatch):
    monkeypatch.setattr(geheim, "hole", lambda name: "123456:" + "A" * 30)
    cfg = einstellungen.lade()
    cfg["eingang"]["chat_id"] = "42"
    einstellungen.speichere(cfg)

    def kaputt(url, **kw):
        raise tgd.requests.ConnectionError(f"failed for {url}")
    monkeypatch.setattr(tgd.requests, "get", kaputt)
    try:
        tgd.abholen(lambda t: 0)
    except RuntimeError as e:
        assert "AAAA" not in str(e)
    else:
        raise AssertionError


def _direkt_an(monkeypatch, bot: bool):
    monkeypatch.setattr(geheim, "hole", lambda name: "123456:" + "A" * 30 if bot and name == tgd.BOT else "")
    cfg = einstellungen.lade()
    cfg["eingang"].update(repo="a/eingang", chat_id="42")
    einstellungen.speichere(cfg)

    def weg(*a, **k):
        raise github.requests.ConnectionError("GitHub nicht erreichbar")
    monkeypatch.setattr(github, "anfrage", weg)


def test_github_ganz_weg_der_bot_wird_trotzdem_abgefragt(monkeypatch):
    _direkt_an(monkeypatch, bot=True)
    monkeypatch.setattr(tgd, "abholen", lambda einreihen: einreihen("https://github.com/c/d"))
    assert worker.eingang_abholen() == 1
    assert db.eins("SELECT eingabe FROM auftraege")["eingabe"] == "https://github.com/c/d"


def test_github_weg_ohne_ausweichweg_meldet_den_fehler(monkeypatch):
    import pytest
    _direkt_an(monkeypatch, bot=False)
    with pytest.raises(github.requests.ConnectionError):
        worker.eingang_abholen()
