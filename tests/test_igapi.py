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
    ("FeedbackRequired", pacing.Gesperrt), ("ChallengeRequired", pacing.Gesperrt),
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
    monkeypatch.setattr(github_finder, "_instagram_ohne_login", lambda sc: ohne.append(sc) or {
        "shortcode": sc, "url": f"https://www.instagram.com/p/{sc}/", "autor": "a", "caption": "Repo im Kommentar",
        "typ": "", "videos": [], "bilder": [], "kommentar_liste": []})
    with pytest.raises(instagram.SitzungAbgelaufen):
        github_finder.instagram_beitrag("X1")
    assert ohne == []                                          # kein Ausweichen ohne Anmeldung
    worker.links_einreihen("https://www.instagram.com/p/X1/\nhttps://www.instagram.com/p/X2/")
    monkeypatch.setattr(instagram, "session_vorhanden", lambda: True)
    monkeypatch.setattr(worker, "anderer_worker_aktiv", lambda: False)
    monkeypatch.setattr(worker, "zeitplan", lambda: None)
    aufrufe = []
    monkeypatch.setattr(worker, "_ausfuehren", lambda a: (aufrufe.append(a["id"]),
                                                          github_finder.instagram_beitrag("X1"))[1])
    worker.einmal()
    assert len(aufrufe) == 1                                   # nach dem ersten Auftrag Schluss
    assert {a["status"] for a in db.abfrage("SELECT status FROM auftraege")} == {"wartend"}


def test_beitrag_erst_ohne_anmeldung(monkeypatch):
    """Wahlweise (aus als Standard): Steht das Repo schon in der öffentlichen Beschreibung, bleibt der Zweit-Account
    unbenutzt."""
    from instapro.module import github_finder
    from instapro.quellen import github
    monkeypatch.setattr(github, "repo_daten", lambda n: {
        "full_name": n, "github_id": 1, "url": f"https://github.com/{n}", "beschreibung": "", "sterne": 1,
        "sprache": "", "lizenz": "", "topics": [], "archiviert": False, "fork": False, "letzter_push": ""})
    monkeypatch.setattr(github_finder, "_cfg", lambda: {"modus": "schnell", "kommentare": 5,
                                                       "erst_ohne_anmeldung": True})
    monkeypatch.setattr(github_finder, "_instagram_ohne_login", lambda sc: {
        "shortcode": sc, "url": f"https://www.instagram.com/p/{sc}/", "autor": "a",
        "caption": "Heute: github.com/foo/bar", "typ": "", "videos": [], "bilder": [], "kommentar_liste": []})
    angemeldet = []
    monkeypatch.setattr(instagram, "post", lambda *a, **k: angemeldet.append(a))
    erg = github_finder.instagram_beitrag("X9")
    assert erg.repos == ["foo/bar"] and angemeldet == []


def test_pausen_untergrenze_und_tagesgrenze(monkeypatch):
    """Alte Einstellungen (3–8 s) gelten nicht mehr: mindestens 20 s. Über der Tagesgrenze: Gesperrt."""
    import random
    gesehen = []
    monkeypatch.setattr(random, "uniform", lambda a, b: gesehen.append((a, b)) or 0.0)
    cfg = einstellungen.lade()
    cfg["pausen"].update({"min": 3.0, "max": 8.0, "max_pro_tag": 2})
    einstellungen.speichere(cfg)
    pacing.warte(anhaltbar=False)
    assert gesehen[0][0] >= pacing.PAUSE_MIN_S and gesehen[0][1] >= pacing.PAUSE_MAX_S
    pacing.warte(anhaltbar=False)
    with pytest.raises(pacing.Gesperrt, match="Tagesobergrenze"):
        pacing.warte(anhaltbar=False)
    assert pacing.gesperrt_bis() is None                      # keine Drosselungs-Sperre, nur bis morgen


def test_sperre_mindestens_6h_und_erfolg_setzt_nicht_zurueck():
    from datetime import timedelta
    bis = pacing.sperre(grund="feedback_required")
    assert bis - datetime.now(timezone.utc) > timedelta(hours=5, minutes=59)
    pacing.entsperre()
    pacing.erfolg()                                            # ein Erfolg direkt danach
    bis2 = pacing.sperre(grund="feedback_required")
    assert bis2 - datetime.now(timezone.utc) > timedelta(hours=11, minutes=59)   # verdoppelt
    pacing.entsperre()


@pytest.mark.parametrize("art, text", [
    ("AbortDownloadException", 'Query to https://www.instagram.com/graphql/query responded with "400 Bad Request": '
                               '{"message":"checkpoint_required","checkpoint_url":"/challenge/"}'),
    ("LoginRequiredException", "users/search/: {\"message\":\"challenge_required\"}")])
def test_sicherheitspruefung_sperrt_bis_freigabe(art, text):
    from datetime import timedelta
    from instaloader import exceptions as ex
    with pytest.raises(pacing.Gesperrt, match="Freigabe"):
        with instagram.fehlerbehandlung():
            raise getattr(ex, art)(text)
    assert pacing.gesperrt_bis() - datetime.now(timezone.utc) > timedelta(days=20)
    pacing.entsperre()


def test_kommentare_nur_ohne_repo_in_beschreibung():
    from instapro.module import github_finder
    noetig = github_finder._kommentare_noetig({})
    assert noetig("Tool: github.com/foo/bar") is False
    assert noetig("Link in Bio! github.com/foo/bar") is True
    assert noetig("Repo in den Kommentaren 👇") is True
    assert github_finder._kommentare_noetig({"kommentare_immer": True})("github.com/foo/bar") is True
