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


class _Post:
    def __init__(self, code):
        self.shortcode, self.is_video, self.typename, self.is_pinned = code, False, "GraphImage", False


class _Iter:
    """Ersetzt den Instaloader-NodeIterator: Stand = Index."""

    def __init__(self, posts, start=0):
        self.posts, self.i = posts, start

    def __next__(self):
        if self.i >= len(self.posts):
            raise StopIteration
        self.i += 1
        return _Post(self.posts[self.i - 1])


def _instaloader_falsch(monkeypatch, posts):
    """Account-Lesen ohne Netz: profil_posts/konto_post/iterator_stand ersetzt, Anfragen gezählt."""
    from instapro import pacing
    from instapro.quellen import instagram
    anfragen = []
    monkeypatch.setattr(pacing, "warte", lambda *a, **k: anfragen.append(1))
    monkeypatch.setattr(instagram, "profil_posts",
                        lambda name, eingefroren=None: (_Iter(posts, (eingefroren or {}).get("i", 0)), None))
    monkeypatch.setattr(instagram, "iterator_stand", lambda it: {"i": it.i})
    monkeypatch.setattr(instagram, "konto_post", lambda p, k=0: {
        "shortcode": p.shortcode, "url": f"https://www.instagram.com/p/{p.shortcode}/", "autor": "acc",
        "typ": "bild", "caption": f"github.com/acc/{p.shortcode.lower()}", "videos": [], "bilder": [],
        "kommentar_liste": []})
    return anfragen


def test_account_fortsetzbar_und_nur_neues(monkeypatch):
    from instapro.quellen import igapi
    posts = [f"P{n}" for n in range(5)]
    monkeypatch.setattr(github_finder, "_cfg", lambda: {"modus": "schnell", "kommentare": 0,
                                                       "max_posts_pro_lauf": 3})
    monkeypatch.setattr(github_finder, "_profil_mit_cache",
                        lambda n: {"bio": "", "externer_link": "", "owner_id": "7"})
    monkeypatch.setattr(speicher.github, "repo_daten", lambda n: None)
    monkeypatch.setattr(igapi, "client", lambda: (_ for _ in ()).throw(AssertionError("kein instagrapi")))
    _instaloader_falsch(monkeypatch, posts)
    db.meta_setze("archiv:instagram:acc", '{"weg": "instagrapi", "cursor": "abc"}')   # alter Stand: von vorn

    erg, fertig = github_finder.instagram_account("acc")
    assert not fertig and len(erg.repos) == 3
    assert '"weg": "instaloader"' in db.meta_hole("archiv:instagram:acc")
    erg, fertig = github_finder.instagram_account("acc")
    assert fertig and set(erg.repos) == {"acc/p3", "acc/p4"}
    assert db.meta_hole("archiv:instagram:acc") == ""
    posts.insert(0, "NEU")                             # neuer Post oben
    erg, fertig = github_finder.instagram_account("acc")
    assert fertig and erg.repos == ["acc/neu"]


def test_account_privat_liest_keine_posts(monkeypatch):
    monkeypatch.setattr(github_finder, "_cfg", lambda: {"modus": "schnell", "kommentare": 0,
                                                       "max_posts_pro_lauf": 50})
    monkeypatch.setattr(github_finder, "_profil_mit_cache",
                        lambda n: {"bio": "", "externer_link": "", "privat": True})
    monkeypatch.setattr(speicher.github, "repo_daten", lambda n: None)
    anfragen = _instaloader_falsch(monkeypatch, ["P1"])
    erg, fertig = github_finder.instagram_account("acc")
    assert fertig and erg.repos == [] and anfragen == [] and "privat" in " ".join(erg.hinweise)


def test_profil_nur_ueber_instaloader(monkeypatch):
    from instapro.quellen import igapi, instagram
    monkeypatch.setattr(igapi, "aktiv", lambda: True)
    monkeypatch.setattr(igapi, "profil", lambda n: (_ for _ in ()).throw(AssertionError("kein instagrapi")))
    monkeypatch.setattr(instagram, "profil", lambda n: {"username": n, "bio": "github.com/a/b"})
    assert github_finder._profil_mit_cache("acc")["bio"] == "github.com/a/b"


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
