from instapro import links


def test_instagram_post_reel_account():
    z = links.erkenne("https://www.instagram.com/reel/DgdEVIiFC_0/?igsh=abc")
    assert (z.plattform, z.art, z.kennung) == ("instagram", "reel", "DgdEVIiFC_0")
    z = links.erkenne("https://instagram.com/p/ABC123/")
    assert (z.art, z.kennung, z.url) == ("post", "ABC123", "https://www.instagram.com/p/ABC123/")
    z = links.erkenne("https://www.instagram.com/gittrend.io/?hl=de")
    assert (z.art, z.kennung) == ("account", "gittrend.io")
    assert links.erkenne("https://www.instagram.com/explore/tags/x/").plattform == "web"


def test_tiktok_youtube():
    z = links.erkenne("https://www.tiktok.com/@dev.tips/video/7312345678901234567?is_from_webapp=1")
    assert (z.plattform, z.art, z.kennung) == ("tiktok", "video", "7312345678901234567")
    assert links.erkenne("https://www.tiktok.com/@dev.tips").art == "account"
    z = links.erkenne("https://youtube.com/shorts/abcDEF12345?si=xyz")
    assert (z.plattform, z.kennung) == ("youtube", "abcDEF12345")
    assert links.erkenne("https://youtu.be/abcDEF12345").kennung == "abcDEF12345"
    assert links.erkenne("https://www.youtube.com/@fireship").art == "account"


def test_github_link_und_weiterleitung():
    z = links.erkenne("https://www.google.com/url?sa=t&url=https%3A%2F%2Fgithub.com%2FFoo%2FBar&usg=x")
    assert (z.plattform, z.kennung) == ("github", "foo/bar")
    z = links.erkenne("https://l.instagram.com/?u=https%3A%2F%2Fgithub.com%2Fa%2Fb.git&e=1")
    assert z.kennung == "a/b"


def test_github_repos_ausschluesse():
    t = ("Schau github.com/topics/ai und https://github.com/sponsors/x und github.com/orgs/y/repos "
         "und https://github.com/microsoft/markitdown. Logo: github.com/a/b/raw/main/logo.png")
    namen = {f.full_name for f in links.github_repos(t)}
    assert "microsoft/markitdown" in namen
    assert not any(n.startswith(("topics/", "sponsors/", "orgs/")) for n in namen)


def test_github_stufen_und_ocr():
    funde = {f.full_name: f for f in links.github_repos("https://github.com/A/B und github.com/c/d")}
    assert funde["a/b"].stufe == 1 and funde["c/d"].stufe == 2
    ocr = {f.full_name: f for f in links.github_repos("g1thub . com/ x/y-z  sowie owner/tool-x 24/7", ocr=True)}
    assert ocr["x/y-z"].stufe == 3
    assert ocr["owner/tool-x"].stufe == 4 and ocr["owner/tool-x"].ohne_domain
    assert "24/7" not in ocr
    assert links.github_repos("owner/tool-x") == []          # ohne ocr=True keine Funde ohne Domain


def test_github_io_raw():
    namen = {f.full_name for f in links.github_repos(
        "https://raw.githubusercontent.com/user1/proj/main/README.md https://user2.github.io/site/")}
    assert {"user1/proj", "user2/site"} <= namen


def test_eingaben_aus_text():
    t = "Hier: https://www.instagram.com/p/X1/ und https://www.instagram.com/p/X1/\n@gittrend.io\nkein link"
    e = links.eingaben_aus_text(t)
    assert e == ["https://www.instagram.com/p/X1/", "https://www.instagram.com/gittrend.io/"]


def test_besitzer_link():
    assert links.github_besitzer_link("https://github.com/seb-nsu") == "seb-nsu"
    assert links.github_besitzer_link("https://github.com/topics/x") is None
