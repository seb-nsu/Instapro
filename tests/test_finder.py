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


class _It:
    def __init__(self, posts, start=0):
        self.posts, self.i = posts, start

    def freeze(self):
        i = self.i

        class F:
            def _asdict(self):
                return {"i": i}
        return F()


def test_account_fortsetzbar_und_nur_neues(monkeypatch):
    from instapro import pacing
    from instapro.quellen import instagram
    posts = [_Post(f"P{n}") for n in range(5)]
    monkeypatch.setattr(pacing, "warte", lambda: None)
    monkeypatch.setattr(github_finder, "_cfg", lambda: {"modus": "schnell", "kommentare": 0,
                                                       "max_posts_pro_lauf": 3})
    monkeypatch.setattr(github_finder, "_profil_mit_cache", lambda n: {"bio": "", "externer_link": ""})
    monkeypatch.setattr(instagram, "profil_posts", lambda n, st=None: (_It(posts, (st or {}).get("i", 0)), None))

    def naechster(it):
        if it.i >= len(it.posts):
            return None
        it.i += 1
        return it.posts[it.i - 1]
    monkeypatch.setattr(instagram, "naechster", naechster)
    monkeypatch.setattr(instagram, "post_zu_dict", lambda p, mit_medien=False: {
        "shortcode": p.shortcode, "url": f"https://www.instagram.com/p/{p.shortcode}/", "autor": "acc",
        "caption": f"github.com/acc/{p.shortcode.lower()}", "typ": "bild"})
    monkeypatch.setattr(speicher.github, "repo_daten", lambda n: None)

    erg, fertig = github_finder.instagram_account("acc")
    assert not fertig and len(erg.repos) == 3
    erg, fertig = github_finder.instagram_account("acc")
    assert fertig and {r for r in erg.repos} == {"acc/p3", "acc/p4"}
    posts.insert(0, _Post("NEU"))                      # neuer Post oben
    erg, fertig = github_finder.instagram_account("acc")
    assert fertig and erg.repos == ["acc/neu"]
