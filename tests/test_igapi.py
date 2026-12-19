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


def test_konto_seite_und_kommentare(monkeypatch):
    monkeypatch.setattr(pacing, "warte", lambda *a, **k: None)
    gefragt = []

    class Cl:
        rank_token = "r"

        def private_request(self, pfad, params=None):
            gefragt.append(pfad)
            if pfad.startswith("feed/user/"):
                return {"more_available": True, "next_max_id": "abc", "items": [
                    {"pk": 11, "id": "11_7", "code": "K1", "media_type": 8, "taken_at": 1765900000,
                     "user": {"pk": 7, "username": "GitTrend.io"}, "caption": {"text": "github.com/a/b"},
                     "comment_count": 2, "carousel_media": [
                         {"image_versions2": {"candidates": [{"url": "klein", "width": 1, "height": 1},
                                                             {"url": "gross", "width": 9, "height": 9}]}},
                         {"video_versions": [{"url": "vid", "width": 5, "height": 5}]}]}]}
            return {"comments": [{"user": {"username": "gittrend.io"}, "text": "Link: github.com/c/d"},
                                 {"user": {"username": "fan"}, "text": "danke"}]}

    monkeypatch.setattr(igapi, "client", lambda: Cl())
    posts, weiter = igapi.konto_seite("7")
    assert weiter == "abc" and gefragt == ["feed/user/7/"]
    d = posts[0]
    assert d["shortcode"] == "K1" and d["typ"] == "karussell" and d["autor"] == "gittrend.io"
    assert d["bilder"] == ["gross"] and d["videos"] == ["vid"] and d["media_id"] == "11"
    k = igapi.kommentare("11", "gittrend.io", 5)
    assert [x["vom_autor"] for x in k] == [True, False]


def test_instagrapi_clienterror_feedback_sperrt():
    from instagrapi import exceptions as ex
    with pytest.raises(pacing.Gesperrt):
        with igapi.fehlerbehandlung():
            raise ex.ClientError('{"message":"feedback_required","spam":true}')
    pacing.entsperre()


@pytest.mark.parametrize("art, text", [
    ("ConnectionException", "JSON Query to graphql/query: 302 Found when accessing https://www.instagram.com/"),
    ("AbortDownloadException", "Redirected to login page. You've been logged out, please wait some time, "
                               "recreate the session and try again")])
def test_instaloader_umleitung_zur_anmeldung(art, text):
    """302 zur Anmeldeseite = Sitzung abgelaufen: sofort anhalten (nicht weiterprobieren), aber nicht sperren,
    damit die neue Anmeldung gleich geprüft werden kann."""
    from instaloader import exceptions as ex
    with pytest.raises(instagram.SitzungAbgelaufen, match="abgelaufen"):
        with instagram.fehlerbehandlung():
            raise getattr(ex, art)(text)
    assert pacing.gesperrt_bis() is None


def test_abgelaufene_sitzung_kein_ausweichweg(monkeypatch):
    """Bei abgelaufener Sitzung liest der GitHub-Finder nicht ohne Anmeldung weiter, der Worker hält an."""
    from instapro import worker
    from instapro.module import github_finder
    monkeypatch.setattr(github_finder, "_cfg", lambda: {"modus": "schnell", "kommentare": 5})
    monkeypatch.setattr(instagram, "post", lambda *a, **k: (_ for _ in ()).throw(
        instagram.SitzungAbgelaufen(instagram.ABGELAUFEN)))
    ohne = []
    monkeypatch.setattr(github_finder, "_instagram_ohne_login", lambda sc: ohne.append(sc))
    with pytest.raises(instagram.SitzungAbgelaufen):
        github_finder.instagram_beitrag("X1")
    assert ohne == []
    worker.links_einreihen("https://www.instagram.com/p/X1/\nhttps://www.instagram.com/p/X2/")
    monkeypatch.setattr(worker, "anderer_worker_aktiv", lambda: False)
    monkeypatch.setattr(worker, "zeitplan", lambda: None)
    aufrufe = []
    monkeypatch.setattr(worker, "_ausfuehren", lambda a: (aufrufe.append(a["id"]),
                                                          github_finder.instagram_beitrag("X1"))[1])
    worker.einmal()
    assert len(aufrufe) == 1                                   # nach dem ersten Auftrag Schluss
    assert {a["status"] for a in db.abfrage("SELECT status FROM auftraege")} == {"wartend"}
