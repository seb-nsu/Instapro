from instapro import db
from instapro.module import github_finder, speicher
from instapro.quellen import github


def test_sammler_und_instagram_beitrag(monkeypatch):
    monkeypatch.setattr(github, "repo_daten", lambda n: {
        "full_name": n, "github_id": 1, "url": f"https://github.com/{n}", "beschreibung": "d", "sterne": 5,
        "sprache": "Python", "lizenz": "MIT", "topics": [], "archiviert": False, "fork": False, "letzter_push": ""})
    monkeypatch.setattr(github_finder, "_cfg", lambda: {"modus": "schnell", "kommentare": 5,
                                                       "max_posts_pro_lauf": 10})
    d = {"shortcode": "X1", "url": "https://www.instagram.com/p/X1/", "autor": "gittrend.io", "typ": "bild",
         "caption": "Tool des Tages: github.com/Foo/Bar ⭐", "alt_text": "",
         "kommentar_liste": [{"autor": "gittrend.io", "text": "Link: https://github.com/foo/bar", "vom_autor": True},
                             {"autor": "fan", "text": "auch gut: github.com/x/y", "vom_autor": False}]}
    erg = github_finder.instagram_beitrag("X1", post_daten=d)
    assert set(erg.repos) == {"foo/bar", "x/y"}
    f = {(r["repo"], r["fundort"]): r["stufe"] for r in db.abfrage("SELECT * FROM fundstellen")}
    assert f[("foo/bar", "kommentar_autor")] == 1 and f[("x/y", "kommentar")] == 2
    assert db.eins("SELECT 1 FROM gesehen WHERE kennung='X1'")
    assert db.eins("SELECT caption FROM inhalte")["caption"].startswith("Tool des Tages")
    assert speicher.FUNDORT_NAMEN["kommentar_autor"]




def _konto_seite_falsch(posts, seite=2):
    """Ersetzt instagram.konto_seite: Seiten zu je `seite` Posts, Cursor = Index als Text."""
    aufrufe = []

    def konto_seite(name, cursor=None):
        i = int(cursor or 0)
        aufrufe.append(i)
        teil = [{"shortcode": c, "url": f"https://www.instagram.com/p/{c}/", "autor": "acc", "typ": "bild",
                 "caption": f"github.com/acc/{c.lower()}", "kommentare": 0, "_post": object(),
                 "angeheftet": False, "videos": [], "bilder": []} for c in posts[i:i + seite]]
        return teil, (str(i + seite) if i + seite < len(posts) else None)
    return konto_seite, aufrufe


def test_account_fortsetzbar_und_nur_neues(monkeypatch):
    from instapro.quellen import igapi, instagram
    posts = [f"P{n}" for n in range(5)]
    monkeypatch.setattr(github_finder, "_cfg", lambda: {"modus": "schnell", "kommentare": 0,
                                                       "max_posts_pro_lauf": 3})
    monkeypatch.setattr(github_finder, "_profil_mit_cache",
                        lambda n: {"bio": "", "externer_link": "", "owner_id": "7"})
    seite, aufrufe = _konto_seite_falsch(posts)
    monkeypatch.setattr(instagram, "konto_seite", seite)
    monkeypatch.setattr(igapi, "client", lambda: (_ for _ in ()).throw(AssertionError("keine Android-App")))
    monkeypatch.setattr(speicher.github, "repo_daten", lambda n: None)
    db.meta_setze("archiv:instagram:acc", '{"weg": "instagrapi", "cursor": "x"}')   # alter Stand: von vorn

    erg, fertig = github_finder.instagram_account("acc")
    assert not fertig and len(erg.repos) == 3
    assert aufrufe == [0, 2]                           # eine Abfrage je Seite
    erg, fertig = github_finder.instagram_account("acc")
    assert fertig and set(erg.repos) == {"acc/p3", "acc/p4"}
    posts.insert(0, "NEU")                             # neuer Post oben
    erg, fertig = github_finder.instagram_account("acc")
    assert fertig and erg.repos == ["acc/neu"]


def test_account_sperre_behaelt_stand(monkeypatch):
    import pytest

    from instapro import pacing
    from instapro.quellen import instagram
    monkeypatch.setattr(github_finder, "_cfg", lambda: {"modus": "schnell", "kommentare": 0,
                                                       "max_posts_pro_lauf": 50})
    monkeypatch.setattr(github_finder, "_profil_mit_cache",
                        lambda n: {"bio": "", "externer_link": "", "owner_id": "7"})
    monkeypatch.setattr(speicher.github, "repo_daten", lambda n: None)
    seite, aufrufe = _konto_seite_falsch([f"P{n}" for n in range(10)])

    def mit_grenze(name, cursor=None):
        if len(aufrufe) >= 3:
            raise pacing.Gesperrt(pacing.datetime.now(pacing.timezone.utc), "Tagesobergrenze erreicht")
        return seite(name, cursor)
    monkeypatch.setattr(instagram, "konto_seite", mit_grenze)
    with pytest.raises(pacing.Gesperrt):
        github_finder.instagram_account("acc")
    assert '"cursor": "6"' in db.meta_hole("archiv:instagram:acc")


def test_konto_seite_ueber_instaloader(monkeypatch):
    """Seiten über den Instaloader-Iterator; Folgeseiten nutzen ihn weiter (kein neues Profil)."""
    from collections import namedtuple

    from instapro import pacing
    from instapro.quellen import instagram
    monkeypatch.setattr(pacing, "warte", lambda *a, **k: None)
    Stand = namedtuple("Stand", "pos")

    class It:
        def __init__(self, n):
            self.i, self.n = 0, n

        def __next__(self):
            if self.i >= self.n:
                raise StopIteration
            self.i += 1
            return P(f"C{self.i}")

        def freeze(self):
            return Stand(self.i)

    class P:
        is_video, typename, is_pinned, comments = False, "GraphImage", False, 2

        def __init__(self, c):
            self.shortcode = c

    profile = []
    monkeypatch.setattr(instagram, "profil_posts", lambda n, e=None: (profile.append(e) or It(5), None))
    monkeypatch.setattr(instagram, "post_zu_dict", lambda p, mit_medien: {"shortcode": p.shortcode})
    posts, weiter = instagram.konto_seite("acc", None, groesse=3)
    assert [d["shortcode"] for d in posts] == ["C1", "C2", "C3"] and weiter == '{"pos": 3}'
    posts, weiter = instagram.konto_seite("acc", weiter, groesse=3)
    assert [d["shortcode"] for d in posts] == ["C4", "C5"] and weiter is None
    assert profile == [None] and posts[0]["kommentare"] == 2 and posts[0]["_post"].shortcode == "C4"


def _beitrag(caption):
    return {"shortcode": "B1", "url": "https://www.instagram.com/p/B1/", "autor": "pycode.hubb", "typ": "karussell",
            "caption": caption, "alt_text": "", "kommentar_liste": [], "videos": [], "bilder": []}


def test_bio_nur_wenn_der_beitrag_dorthin_zeigt(monkeypatch):
    monkeypatch.setattr(github_finder, "_cfg", lambda: {"modus": "standard", "ocr": False, "audio": False,
                                                       "kommentare": 0, "max_posts_pro_lauf": 10})
    monkeypatch.setattr(speicher.github, "repo_daten", lambda n: None)
    gefragt = []
    monkeypatch.setattr(github_finder, "_profil_mit_cache",
                        lambda n: gefragt.append(n) or {"bio": "", "externer_link": ""})
    erg = github_finder.instagram_beitrag("B1", post_daten=_beitrag("The Only AI Engineer Roadmap you need"))
    assert erg.repos == [] and gefragt == []                  # kein Repo, kein Hinweis: keine Anfrage
    erg = github_finder.instagram_beitrag(
        "B1", post_daten=_beitrag('6 Python Projects\n\nComment "Python" for Links'))
    assert gefragt == [] and "Direktnachricht" in " ".join(erg.hinweise)
    github_finder.instagram_beitrag("B1", post_daten=_beitrag("Repo? Link in Bio"))
    github_finder.instagram_beitrag("B1", post_daten=_beitrag("Open source on GitHub"))
    assert gefragt == ["pycode.hubb", "pycode.hubb"]


def test_karussell_liest_alle_bilder(monkeypatch):
    import sys
    import types

    import requests
    monkeypatch.setattr(github_finder, "_cfg", lambda: {"modus": "standard", "ocr": True, "audio": False,
                                                       "kommentare": 0, "max_posts_pro_lauf": 10})

    def ungeprueft(n):                                        # GitHub gerade nicht erreichbar: Funde bleiben
        raise speicher.github.GitHubFehler("Test")
    monkeypatch.setattr(speicher.github, "repo_daten", ungeprueft)
    monkeypatch.setattr(requests, "get", lambda u, timeout: types.SimpleNamespace(
        content=u, raise_for_status=lambda: None))
    ocr = types.SimpleNamespace(lies_bild=lambda b: f"github.com/acc/{b}")
    monkeypatch.setitem(sys.modules, "instapro.analyse.ocr", ocr)
    monkeypatch.setattr("instapro.analyse.ocr", ocr, raising=False)
    d = {**_beitrag("6 Repos, swipe"), "bilder": [f"bild{n}" for n in range(20)]}
    erg = github_finder.instagram_beitrag("B1", post_daten=d)
    assert set(erg.repos) == {f"acc/bild{n}" for n in range(20)}
    assert "acc/bild19" in db.eins("SELECT ocr_text FROM inhalte")["ocr_text"]


def test_ohne_anmeldung_bleibt_der_auftrag_wartend():
    from instapro import einstellungen
    import pytest

    from instapro import worker
    from instapro.quellen import instagram
    einstellungen.speichere({"instagram": {"weg": "konto"}})
    worker.links_einreihen("https://www.instagram.com/p/B1/")
    with pytest.raises(instagram.NichtAngemeldet):
        worker.bearbeite(db.eins("SELECT * FROM auftraege"))
    assert db.eins("SELECT status, versuche FROM auftraege") == {"status": "wartend", "versuche": 0}
    assert db.eins("SELECT COUNT(*) AS n FROM inhalte")["n"] == 0
