import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("INSTAPRO_HOME", str(Path(__file__).resolve().parent / "_tmp_home"))


@pytest.fixture(autouse=True)
def daten(tmp_path, monkeypatch):
    """Jede Prüfung bekommt eine eigene, leere Datenbank. Kein Netz."""
    from instapro import db, einstellungen
    db.schliessen()
    monkeypatch.setattr(einstellungen, "DATEN", tmp_path)
    monkeypatch.setenv("GITHUB_TOKEN", "")
    yield tmp_path
    db.schliessen()
