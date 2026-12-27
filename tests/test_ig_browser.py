"""Instagram ohne Konto: Warteschlange, Grenzen und das Lesen im Browser (mit einer nachgebauten Seite, ohne Netz)."""
import functools
import http.server
import threading
from datetime import datetime, timedelta, timezone

import pytest

from instapro import db, einstellungen, links, pacing, worker
from instapro.module import github_finder
from instapro.quellen import ig_browser, instagram


@pytest.fixture(autouse=True)
def frisch(monkeypatch):
    monkeypatch.setattr(ig_browser, "_letzte", None)
    pacing.anhalten.clear()


def test_einzelne_beitraege_brauchen_kein_konto():
    worker.links_einreihen("https://www.instagram.com/gittrend.io/\nhttps://www.instagram.com/reel/R1/")
    a = worker.naechster_auftrag()
    assert a["eingabe"] == "https://www.instagram.com/reel/R1/"
    db.ausfuehren("UPDATE auftraege SET status = 'fertig' WHERE id = ?", (a["id"],))
    assert worker.naechster_auftrag() is None                    # ganze Accounts warten
    einstellungen.speichere({"lokal": {"quelle": "instagrapi"}})
    worker.neu("lokal", "1")
    assert worker.naechster_auftrag() is None
    einstellungen.speichere({"lokal": {"quelle": "hikerapi"}})
    assert worker.naechster_auftrag()["art"] == "lokal"


def test_sperre_und_tagesgrenze_lassen_andere_auftraege_durch(monkeypatch):
    einstellungen.speichere({"instagram": {"browser_max_pro_tag": 1}})
    worker.links_einreihen("https://www.instagram.com/p/A1/\nhttps://example.org/x")
    ig_browser._warte()
    assert ig_browser.heute() == 1
    assert "example.org" in worker.naechster_auftrag()["eingabe"]
    with pytest.raises(pacing.Gesperrt):
        ig_browser._warte()
    einstellungen.speichere({})
    assert "instagram.com" in worker.naechster_auftrag()["eingabe"]
    ig_browser._sperre("Test")
    assert "example.org" in worker.naechster_auftrag()["eingabe"]


def test_drosselung_des_kontos_gilt_auch_ohne_konto():
    db.meta_setze(pacing.SPERRE, (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat())
    worker.links_einreihen("https://www.instagram.com/p/A1/")
    assert worker.naechster_auftrag() is None
    with pytest.raises(pacing.Gesperrt):
        ig_browser._warte()


def test_geloeschter_beitrag_wird_nicht_wiederholt(monkeypatch):
    def weg(*a, **k):
        raise instagram.NichtGefunden("weg")
    monkeypatch.setattr(github_finder, "instagram_ohne_konto", weg)
    worker.links_einreihen("https://www.instagram.com/p/A1/")
    worker.bearbeite(worker.naechster_auftrag())
    assert db.eins("SELECT status, versuche FROM auftraege") == {"status": "fehler", "versuche": 1}


def test_beschreibung_und_preise():
    assert ig_browser.beschreibung_aus('383 likes, 8 comments - dev.one am December 24, 2026: "Hallo: Welt". ', "") \
        == ("dev.one", "Hallo: Welt")
    assert links.github_repos("Verdiene $10K/month", ocr=True) == []


# ------------------------------------------------- mit echtem Browser ----

def _video(datei):
    av = pytest.importorskip("av")
    import numpy as np
    with av.open(str(datei), "w") as c:
        v = c.add_stream("libvpx", rate=10)
        v.codec_context.width, v.codec_context.height, v.codec_context.pix_fmt = 320, 480, "yuv420p"
        a = c.add_stream("libopus", rate=48000)
        for i in range(30):
            bild = np.full((480, 320, 3), 40 if i < 15 else 220, np.uint8)
            c.mux(v.encode(av.VideoFrame.from_ndarray(bild, format="rgb24")))
        ton = (np.sin(np.arange(48000 * 3) / 17) * 9000).astype(np.int16)
        for k in range(0, len(ton), 960):
            f = av.AudioFrame.from_ndarray(np.repeat(ton[k:k + 960], 2)[None], format="s16", layout="stereo")
            f.sample_rate, f.pts = 48000, k
            c.mux(a.encode(f))
        c.mux(v.encode(None))
        c.mux(a.encode(None))


KOPF = """<meta charset=utf-8><meta property="og:description" content='5 likes, 1 comments - dev.one am 1. Mai: "Zwei Tools"'>
<div role=dialog id=c style="position:fixed;inset:0;background:#fff8;z-index:9">
<button onclick="document.cookie='x=1';c.remove()">Optionale Cookies ablehnen</button></div><main>"""


@pytest.fixture
def seite(tmp_path, monkeypatch):
    pytest.importorskip("playwright")
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            ig_browser._starte(p).close()
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"kein Browser: {e}")
    wurzel = tmp_path / "web"
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(wurzel))
    handler.log_message = lambda *a: None
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(ig_browser, "BASIS_URL", f"http://127.0.0.1:{server.server_port}")

    def baue(code, inhalt):
        ordner = wurzel / "p" / code
        ordner.mkdir(parents=True)
        (ordner / "index.html").write_text(KOPF + inhalt, encoding="utf-8")
        return ordner
    yield baue
    server.shutdown()


def test_reel_mit_ton(seite, tmp_path, monkeypatch):
    ordner = seite("R1", "<video src=v.webm width=320 loop></video><p>nutzer: github.com/acme/tool</p>"
                         "<h2>Mehr Beiträge von dev.one</h2><p>github.com/fremd/repo</p>")
    _video(ordner / "v.webm")
    ziel = tmp_path / "aus"
    ziel.mkdir()
    d = ig_browser.beitrag("R1", ziel)
    assert (d["autor"], d["caption"], d["bilder"]) == ("dev.one", "Zwei Tools", [])
    assert "acme/tool" in d["seitentext"] and "fremd" not in d["seitentext"]
    from instapro.analyse import audio
    ton = audio.lade_ton(d["videos"][0])
    assert 16000 * 2 < ton.size < 16000 * 5 and abs(ton).max() > 0.1      # stumm für den PC, nicht im Mitschnitt
    cv2 = pytest.importorskip("cv2")
    cap = cv2.VideoCapture(str(d["videos"][0]))
    hell = []
    while (r := cap.read())[0]:
        hell.append(r[1].mean())
    assert min(hell) < 80 and max(hell) > 180
    from instapro.analyse import ocr
    monkeypatch.setattr(ocr, "lies_bild", lambda b: "hell" if b.mean() > 128 else "dunkel")
    texte = ocr.lies_video(d["videos"][0], 0.5)             # Mitschnitte nennen weder Bildrate noch Bildzahl richtig
    assert [t for _, t in texte] == ["dunkel", "hell"] and 0.8 < texte[1][0] < 2.6


def test_seitentext_ohne_beschreibung_und_verlesenes_repo(monkeypatch):
    text = github_finder._nur_kommentare("dev.one\nFolgen\nTolles Tool\nGefällt\xa0mir\nnutzer\nSuper\nAntworten",
                                         "Tolles Tool")
    assert text == "dev.one\nnutzer\nSuper"
    from instapro.module import speicher
    from instapro.quellen import github
    monkeypatch.setattr(github, "repo_daten", lambda n: None)
    assert speicher.repo_merken("thu-haic/openmaic", inhalt_url="x", fundort="ocr", stufe=2) is None
    assert speicher.repo_merken("a/b", inhalt_url="x", fundort="caption", stufe=2) == "a/b"


def test_bilderserie_ohne_vorschauen(seite, tmp_path):
    svg = "data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' width='600' height='600'><rect width='{}' height='600'/></svg>"
    ordner = seite("P1", """<img id=b width=500><button aria-label=Weiter onclick="weiter()">›</button>
      <a href="/p/X/"><img id=v width=300></a><img id=u width=300 style="display:block">
      <script src=s.js></script>""")
    bilder = [svg.format(n) for n in (100, 200, 300)]
    (ordner / "s.js").write_text(
        f"const B={bilder!r}; let i=0; b.src=B[0]; v.src=u.src={svg.format(50)!r};"
        "function weiter(){ b.src=B[++i]; if(i==2) document.querySelector('[aria-label=Weiter]').remove(); }",
        encoding="utf-8")
    ziel = tmp_path / "aus"
    ziel.mkdir()
    d = ig_browser.beitrag("P1", ziel)
    assert len(d["bilder"]) == 3 and d["videos"] == []


def test_anmeldepflicht_sperrt(seite, tmp_path):
    seite("L1", "<script>history.replaceState(0, 0, '/accounts/login/')</script>")
    with pytest.raises(pacing.Gesperrt):
        ig_browser.beitrag("L1", tmp_path)
    assert ig_browser.gesperrt_bis() is not None
