from datetime import datetime, timezone

import pytest

from instapro import db, einstellungen, pacing
from instapro.module import lokal
from instapro.quellen import hiker, igapi, instagram


def test_quelle_waehlen(monkeypatch):
    monkeypatch.setattr(igapi, "aktiv", lambda: True)
    monkeypatch.setattr(hiker, "aktiv", lambda: False)
    assert lokal.quelle_waehlen({"quelle": "instagrapi"}) is igapi
    assert lokal.quelle_waehlen({"quelle": "hikerapi"}) is None       # kein Schlüssel
    assert lokal.quelle_waehlen({"quelle": "web"}) is None
    assert einstellungen.lade()["lokal"]["quelle"] == "instagrapi"


@pytest.mark.parametrize("fehler, erwartet", [
    ("PleaseWaitFewMinutes", pacing.Gesperrt), ("RateLimitError", pacing.Gesperrt),
    ("FeedbackRequired", pacing.Gesperrt), ("ChallengeRequired", instagram.NichtAngemeldet),
    ("LoginRequired", instagram.NichtAngemeldet), ("LocationNotFound", instagram.NichtGefunden)])
def test_fehler_werden_uebersetzt(fehler, erwartet):
    from instagrapi import exceptions as ex
    with pytest.raises(erwartet):
        with igapi.fehlerbehandlung():
            raise getattr(ex, fehler)("x")
    if erwartet is not instagram.NichtGefunden:
        assert pacing.gesperrt_bis() is not None       # Drosselung und Challenge sperren sofort
        pacing.entsperre()


def test_obergrenze_und_medium(monkeypatch):
    monkeypatch.setattr(igapi, "client", lambda: object())
    monkeypatch.setattr(pacing, "warte", lambda *a, **k: None)
    igapi.budget_setzen(1)
    assert igapi._anfrage(lambda cl: 42) == 42
    with pytest.raises(igapi.Abbruch):
        igapi._anfrage(lambda cl: 43)
    igapi.budget_setzen(10**9)

    class M:
        def model_dump(self):
            return {"pk": "1", "code": "ABC", "taken_at": datetime(2026, 12, 15, 18, tzinfo=timezone.utc),
                    "media_type": 1, "product_type": "feed", "user": {"pk": "7", "username": "Anna"},
                    "caption_text": "Hallo #neckarsulm", "like_count": 3, "comment_count": 0,
                    "location": {"pk": 5, "name": "Marktplatz", "lat": 49.19, "lng": 9.22}}

    d = igapi._medium(M())
    assert d["autor"] == "anna" and d["datum"] == "2026-12-15T18:00:00+00:00" and d["ort"]["id"] == "5"


def test_anmeldung_nur_ueber_sitzung(monkeypatch):
    einstellungen.speichere({**einstellungen.lade(), "instagram": {**einstellungen.lade()["instagram"],
                                                                    "account": "zweit"}})
    assert igapi.aktiv() is False
    with pytest.raises(instagram.NichtAngemeldet):
        igapi.client()
    instagram.speichere_session("zweit", {"sessionid": "123456789%3Aabc", "csrftoken": "x"})
    assert igapi.aktiv() is True
    db.schliessen()


FEEDBACK = ('Query to https://www.instagram.com/graphql/query responded with "400 Bad Request": '
            '{"message":"feedback_required","spam":true,"feedback_title":"Try Again Later"}')


@pytest.mark.parametrize("art", ["AbortDownloadException", "ConnectionException"])
def test_instaloader_feedback_sperrt(art):
    """„feedback_required“ (400) ist eine Drosselung: sofort sperren, nicht wiederholen."""
    from instaloader import exceptions as ex
    with pytest.raises(pacing.Gesperrt):
        with instagram.fehlerbehandlung():
            raise getattr(ex, art)(FEEDBACK)
    assert pacing.gesperrt_bis() is not None
    pacing.entsperre()
