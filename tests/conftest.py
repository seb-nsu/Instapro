import ipaddress
import os
import socket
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


def _lokal(adresse) -> bool:
    if not isinstance(adresse, tuple):                    # Unix-Socket
        return True
    try:
        return ipaddress.ip_address(adresse[0]).is_loopback
    except ValueError:
        return adresse[0] == "localhost"


@pytest.fixture(autouse=True)
def kein_netz(monkeypatch):
    """Verbindungen nach außen scheitern, und die Prüfung schlägt fehl, auch wenn der Code den Fehler schluckt."""
    versuche = []

    def bewacht(name):
        echt = getattr(socket.socket, name)

        def verbinden(self, adresse):
            if not _lokal(adresse):
                versuche.append(str(adresse[0]))
                raise OSError("Kein Netz in den Tests")
            return echt(self, adresse)
        return verbinden

    def aufloesen(host, *a, **k):
        if host and not _lokal((host.decode() if isinstance(host, bytes) else host,)):
            versuche.append(str(host))
            raise socket.gaierror("Kein Netz in den Tests")
        return echt_aufloesen(host, *a, **k)

    echt_aufloesen = socket.getaddrinfo
    monkeypatch.setattr(socket.socket, "connect", bewacht("connect"))
    monkeypatch.setattr(socket.socket, "connect_ex", bewacht("connect_ex"))
    monkeypatch.setattr(socket, "getaddrinfo", aufloesen)
    yield versuche
    assert not versuche, f"Die Prüfung wollte ins Netz: {sorted(set(versuche))}"
