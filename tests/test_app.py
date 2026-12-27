"""Seitenleiste der Oberfläche, mit einem Worker, der nichts tut."""
from pathlib import Path

import pytest

from instapro import pacing, worker
from instapro.quellen import instagram

APP = str(Path(__file__).resolve().parent.parent / "instapro" / "app.py")


@pytest.fixture
def oberflaeche(monkeypatch):
    st = pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest
    w = worker.Worker()
    monkeypatch.setattr(w, "start", lambda: None)
    monkeypatch.setattr(worker, "Worker", lambda: w)
    st.cache_resource.clear()
    yield w, AppTest.from_file(APP, default_timeout=30)
    st.cache_resource.clear()
    pacing.anhalten.clear()


def _knopf(at, text):
    return next(b for b in at.sidebar.button if text in b.label)


def test_knoepfe_stehen_ueber_den_statuszeilen(oberflaeche):
    """Sonst rutscht beim Aktualisieren „Anhalten“ unter den Mauszeiger."""
    w, at = oberflaeche
    w.aktuell = {"eingabe": "https://example.org"}
    at.run()
    assert not at.exception
    assert [e.type for e in at.sidebar][:4] == ["sidebar", "title", "button", "button"]
    _knopf(at, "Aktualisieren").click().run()
    assert not w.pause.is_set() and not pacing.anhalten.is_set()
    _knopf(at, "Anhalten").click().run()
    assert w.pause.is_set() and pacing.anhalten.is_set()
    assert [e.type for e in at.sidebar][:4] == ["sidebar", "title", "button", "button"]
    _knopf(at, "Fortsetzen").click().run()
    assert not w.pause.is_set() and not pacing.anhalten.is_set()


def test_abgelaufene_anmeldung_nennt_den_grund(oberflaeche, monkeypatch):
    w, at = oberflaeche
    monkeypatch.setattr(worker, "zeitplan", lambda: None)
    monkeypatch.setattr(worker, "naechster_auftrag", lambda: {"eingabe": "x"})

    def abgelaufen(a):
        w.halt.set()
        raise instagram.SitzungAbgelaufen("Sitzung abgelaufen")
    monkeypatch.setattr(worker, "bearbeite", abgelaufen)
    w.run()
    assert w.pause.is_set()
    at.run()
    assert "Von selbst angehalten: Sitzung abgelaufen" in at.sidebar.error[0].value
