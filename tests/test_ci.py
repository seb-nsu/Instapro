"""Grundschutz: Bericht ohne Werte, Workflows mit festem Commit und Leserecht."""
import json
import re
import runpy
import socket
from pathlib import Path

import pytest

GITHUB = Path(__file__).resolve().parent.parent / ".github"
BERICHT = runpy.run_path(str(GITHUB / "skripte" / "gitleaks_bericht.py"))


def test_bericht_nennt_nie_den_wert(tmp_path, capsys):
    datei = tmp_path / "r.json"
    datei.write_text(json.dumps([{"RuleID": "regel", "File": "a/b.py", "Commit": "0123456789abcdef", "StartLine": 3,
                                  "Secret": "GEHEIMWERT", "Match": "x = GEHEIMWERT", "Message": "GEHEIMWERT",
                                  "Author": "jemand", "Email": "jemand@example.org"}]), encoding="utf-8")
    assert BERICHT["main"](str(datei)) == 1
    aus = capsys.readouterr().out
    assert "a/b.py" in aus and "0123456789ab" in aus
    assert "GEHEIMWERT" not in aus and "jemand" not in aus


def test_bericht_leer_und_kaputt(tmp_path, capsys):
    datei = tmp_path / "r.json"
    datei.write_text("[]", encoding="utf-8")
    assert BERICHT["main"](str(datei)) == 0
    datei.write_text("GEHEIMWERT", encoding="utf-8")
    assert BERICHT["main"](str(datei)) == 2
    assert BERICHT["main"](str(tmp_path / "fehlt.json")) == 2
    assert "GEHEIMWERT" not in capsys.readouterr().out


def test_workflows_fester_commit_und_nur_lesen():
    dateien = list((GITHUB / "workflows").glob("*.yml"))
    assert dateien
    for d in dateien:
        text = d.read_text(encoding="utf-8")
        for action in re.findall(r"uses:\s*(\S+)", text):
            assert re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}", action), f"{d.name}: {action}"
        assert re.search(r"^permissions:\n  contents: read\n(?! )", text, re.M), d.name
        assert ": write" not in text and "pull_request_target" not in text


def test_netz_ist_in_tests_gesperrt(kein_netz):
    with socket.socket() as s, pytest.raises(OSError, match="Kein Netz"):
        s.connect(("example.org", 80))
    assert kein_netz == ["example.org"]
    kein_netz.clear()                      # hier gewollt; sonst schlägt die Prüfung am Ende fehl
