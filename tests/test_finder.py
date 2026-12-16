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
    """Ersetzt igapi.konto_seite: Seiten zu je `seite` Posts, Cursor = Index als Text."""
    aufrufe = []

    def konto_seite(uid, cursor=None):
        i = int(cursor or 0)
        aufrufe.append(i)
        teil = [{"shortcode": c, "url": f"https://www.instagram.com/p/{c}/", "autor": "acc", "typ": "bild",
                 "caption": f"github.com/acc/{c.lower()}", "kommentare": 0, "media_id": c,
                 "angeheftet": False, "videos": [], "bilder": []} for c in posts[i:i + seite]]
        return teil, (str(i + seite) if i + seite < len(posts) else None)
    return konto_seite, aufrufe


def test_account_fortsetzbar_und_nur_neues(monkeypatch):
    from instapro.quellen import igapi
    posts = [f"P{n}" for n in range(5)]
    monkeypatch.setattr(github_finder, "_cfg", lambda: {"modus": "schnell", "kommentare": 0,
                                                       "max_posts_pro_lauf": 3})
    monkeypatch.setattr(github_finder, "_profil_mit_cache",
                        lambda n: {"bio": "", "externer_link": "", "owner_id": "7"})
    seite, aufrufe = _konto_seite_falsch(posts)
    monkeypatch.setattr(igapi, "konto_seite", seite)
    monkeypatch.setattr(speicher.github, "repo_daten", lambda n: None)
    db.meta_setze("archiv:instagram:acc", '{"query_hash": null}')     # alter Instaloader-Stand: von vorn

    erg, fertig = github_finder.instagram_account("acc")
    assert not fertig and len(erg.repos) == 3
    assert aufrufe == [0, 2]                           # eine Anfrage je Seite, nicht je Post
    erg, fertig = github_finder.instagram_account("acc")
    assert fertig and set(erg.repos) == {"acc/p3", "acc/p4"}
    posts.insert(0, "NEU")                             # neuer Post oben
    erg, fertig = github_finder.instagram_account("acc")
    assert fertig and erg.repos == ["acc/neu"]
    assert igapi._budget["rest"] == 10**9              # Obergrenze nach dem Lauf zurückgesetzt


def test_account_obergrenze_behaelt_stand(monkeypatch):
    from instapro import pacing
    from instapro.quellen import igapi
    monkeypatch.setattr(pacing, "warte", lambda *a, **k: None)
    monkeypatch.setattr(github_finder, "_cfg", lambda: {"modus": "schnell", "kommentare": 0,
                                                       "max_posts_pro_lauf": 50})
    monkeypatch.setattr(github_finder, "_profil_mit_cache",
                        lambda n: {"bio": "", "externer_link": "", "owner_id": "7"})
    monkeypatch.setattr(speicher.github, "repo_daten", lambda n: None)
    seite, _ = _konto_seite_falsch([f"P{n}" for n in range(10)])
    monkeypatch.setattr(igapi, "client", lambda: object())
    monkeypatch.setattr(igapi, "konto_seite", lambda uid, c=None: igapi._anfrage(lambda cl: seite(uid, c)))
    monkeypatch.setattr(igapi, "budget_setzen", lambda n: igapi._budget.__setitem__("rest", min(n, 2)))
    erg, fertig = github_finder.instagram_account("acc")
    assert not fertig and len(erg.repos) == 4 and "Obergrenze" in " ".join(erg.hinweise)
    assert '"cursor": "4"' in db.meta_hole("archiv:instagram:acc")
