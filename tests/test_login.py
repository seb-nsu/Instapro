import sqlite3

import pytest

from instapro import einstellungen, login
from instapro.quellen import instagram


def _firefox(tmp_path, monkeypatch, zeilen):
    profil = tmp_path / "appdata" / "Mozilla" / "Firefox" / "Profiles" / "abc.default-release"
    profil.mkdir(parents=True)
    con = sqlite3.connect(profil / "cookies.sqlite")
    con.execute("CREATE TABLE moz_cookies (name, value, host, originAttributes, lastAccessed)")
    con.executemany("INSERT INTO moz_cookies VALUES (?, ?, ?, ?, ?)", zeilen)
    con.commit()
    con.close()
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    return profil


def test_firefox_cookies_ohne_container(tmp_path, monkeypatch):
    profil = _firefox(tmp_path, monkeypatch, [
        ("sessionid", "haupt", ".instagram.com", "", 1), ("ds_user_id", "1", ".instagram.com", "", 1),
        ("sessionid", "container", ".instagram.com", "^userContextId=2", 2),
        ("sessionid", "fremd", ".example.com", "", 1)])
    assert login.firefox_profile() == [profil]
    assert login.firefox_cookies(profil) == {"sessionid": "haupt", "ds_user_id": "1"}


def test_falscher_account_wird_abgelehnt(tmp_path, monkeypatch):
    _firefox(tmp_path, monkeypatch, [("sessionid", "s", ".instagram.com", "", 1)])
    monkeypatch.setattr(instagram, "angemeldet", lambda: "hauptaccount")
    with pytest.raises(instagram.NichtAngemeldet, match="hauptaccount"):
        login.aus_firefox("zweit.account")
    assert not instagram.session_datei("zweit.account").exists()
    assert einstellungen.lade()["instagram"]["account"] == ""


def test_richtiger_account(tmp_path, monkeypatch):
    _firefox(tmp_path, monkeypatch, [("sessionid", "s", ".instagram.com", "", 1)])
    monkeypatch.setattr(instagram, "angemeldet", lambda: "Zweit.Account")
    assert login.aus_firefox("@zweit.account") == "Zweit.Account"
    assert instagram.session_datei("zweit.account").exists()
    assert einstellungen.lade()["instagram"]["account"] == "zweit.account"
