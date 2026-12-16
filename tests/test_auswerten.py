from instapro import db
from instapro.module import auswerten, speicher

DOCS_REEL = {
    "url": "https://www.instagram.com/reel/DgPJkHaO0rv/", "plattform": "instagram", "autor": "switech_solution",
    "typ": "reel",
    "caption": "📄 4 Essential Documents Every Vibe Coder Should Have Before Launching an App\n\n"
               "01 🔒 SECURITY.md — Defines security rules\n02 🎨 DESIGN-SYSTEM.md — Establishes colors\n"
               "03 🏗️ ARCHITECTURE.md — Explains your application's structure\n"
               "04 🤖 AGENTS.md — Provides AI coding agents with project instructions\n\n"
               "👇 💬 Comment \"DOCS\" and I'll send you all 4 document templates!",
    "kommentare": "mr.monstron: DOCS\nswitech_solution: link is in my bio\nayush_09_10: Docs",
    "ocr_text": "[2s] 1. Security.md\nSECURITY.md ×\nPRD.md\nAGENTS.md\nDESIGN_SYSTEM.md\nSECURITY,md\n"
                "CODE_STYLE.md\nARCHITECTURE.md\nTESTING.md\nREADME.md\n[9s] Save This Video!",
    "transkript": "[2s] Save it, reach it now.",
}
ACHT_DOCS = {
    "url": "https://www.instagram.com/reel/Df3t8XeB0xw/", "plattform": "instagram", "autor": "crissasystems",
    "caption": "Make sure AI knows everything before it writes a single line of code\n"
               "Comment DOCS and I'll send you all 8\n#docs #claude",
    "kommentare": "sltomato: Docs",
    "ocr_text": "DESIGN_SYSTEM.me\nARCHITECTURE/md\nDAIABASEd\nCODE_STLEmd\nAGENTS.md\nPR0.me\nDATABASE.md\n"
                "ARCHITECTUME.md\nPRD.md\nSECURITY.nd\nDESION_SYSTEM.me",
}


def _anlegen(d: dict) -> dict:
    i_id = speicher.inhalt_speichern(d)
    return db.eins("SELECT * FROM inhalte WHERE id = ?", (i_id,))


def test_regeln_docs_reel():
    r = auswerten.regeln(_anlegen(DOCS_REEL))
    for name in ("SECURITY.md", "DESIGN_SYSTEM.md", "ARCHITECTURE.md", "AGENTS.md", "PRD.md", "CODE_STYLE.md"):
        assert any(d.replace("-", "_") == name for d in r["dateien"]), (name, r["dateien"])
    assert len([d for d in r["dateien"] if "SECURITY" in d]) == 1
    assert r["koeder"] == {"wort": "DOCS", "link_in_bio": True}
    assert "dokument" in r["arten"]


def test_regeln_ocr_fehler_zusammengefasst():
    r = auswerten.regeln(_anlegen(ACHT_DOCS))
    namen = {d.replace("-", "_") for d in r["dateien"]}
    assert {"AGENTS.md", "DATABASE.md", "ARCHITECTURE.md", "DESIGN_SYSTEM.md"} <= namen, namen
    assert r["koeder"]["wort"] == "DOCS" and not r["koeder"]["link_in_bio"]


def test_eingabe_ohne_fremde_kommentare():
    t = auswerten.eingabe(_anlegen(DOCS_REEL))
    assert "link is in my bio" in t and "mr.monstron" not in t and "ayush" not in t
    assert t.startswith("<beitrag>") and t.endswith("</beitrag>")


def test_auswerten_speichert_und_sammelt(monkeypatch):
    i = _anlegen(DOCS_REEL)
    antwort = {"zusammenfassung": "Vier Markdown-Dateien für KI-Projekte.", "wert": "mittel", "koeder": "DOCS",
               "merken": "Die Vorlagen lassen sich leicht selbst schreiben.",
               "nuetzlich": [{"art": "dokument", "name": "AGENTS.md", "zweck": "Regeln für Coding-Agenten",
                              "nutzen": "weniger Raten", "einbinden": "Allgemein: im Repo-Wurzelordner",
                              "wo": "per Kommentar DOCS", "frei": False}]}
    gesendet = []
    monkeypatch.setattr(auswerten, "frage_claude", lambda text, modell: gesendet.append(modell) or antwort)
    assert [x["id"] for x in auswerten.offen()] == [i["id"]]
    n, fehler = auswerten.offene_auswerten()
    assert (n, fehler) == (1, []) and gesendet == ["claude-opus-5-5"]
    assert auswerten.offen() == []
    assert auswerten.gespeichert(i["id"])["nuetzlich"][0]["name"] == "AGENTS.md"
    # zweiter Beitrag ohne Claude: Regel-Funde landen in der Sammlung, AGENTS.md zusammengefasst
    _anlegen(ACHT_DOCS)
    monkeypatch.setattr(auswerten, "offen", lambda grenze=1000: [])
    samm = auswerten.sammlung()
    agents = [e for e in samm if e["name"] == "AGENTS.md"]
    assert len(agents) == 1 and len(agents[0]["quellen"]) == 2 and agents[0]["zweck"]
    md = auswerten.als_markdown(samm)
    assert "## Dokumente und Vorlagen" in md and "### AGENTS.md" in md


def test_veraltet_und_loeschen(monkeypatch):
    i = _anlegen(DOCS_REEL)
    monkeypatch.setattr(auswerten, "frage_claude", lambda t, m: {"zusammenfassung": "", "wert": "keiner",
                                                                  "nuetzlich": [], "koeder": "", "merken": ""})
    auswerten.auswerten(i)
    db.ausfuehren("UPDATE inhalte SET aktualisiert = '2999-01-01T00:00:00+00:00' WHERE id = ?", (i["id"],))
    assert len(auswerten.offen()) == 1
    db.ausfuehren("DELETE FROM inhalte WHERE id = ?", (i["id"],))
    assert db.eins("SELECT COUNT(*) n FROM auswertungen")["n"] == 0


def test_abbruch_bei_schluesselfehler(monkeypatch):
    _anlegen(DOCS_REEL)
    _anlegen(ACHT_DOCS)
    aufrufe = []

    def fehler(t, m):
        aufrufe.append(1)
        raise auswerten.AuswertungsFehler("Anthropic-Schlüssel ungültig.")
    monkeypatch.setattr(auswerten, "frage_claude", fehler)
    n, f = auswerten.offene_auswerten()
    assert n == 0 and len(aufrufe) == 1 and len(f) == 1


class _Lauf:
    def __init__(self, stdout, stderr=""):
        self.stdout, self.stderr = stdout, stderr


def test_claude_code_aufruf(monkeypatch):
    import json
    import subprocess
    gesehen = {}

    def lauf(befehl, **kw):
        gesehen["befehl"], gesehen["kw"] = befehl, kw
        return _Lauf(json.dumps({"type": "result", "is_error": False, "result": "",
                                 "structured_output": {"zusammenfassung": "ok", "wert": "hoch", "nuetzlich": [],
                                                       "koeder": "", "merken": ""}}))
    monkeypatch.setattr(auswerten, "claude_programm", lambda: "claude")
    monkeypatch.setattr(subprocess, "run", lauf)
    i = _anlegen(DOCS_REEL)
    assert auswerten.auswerten(i)["wert"] == "hoch"
    b = gesehen["befehl"]
    assert b[b.index("--tools") + 1] == "" and "--strict-mcp-config" in b and "--no-session-persistence" in b
    assert b[b.index("--model") + 1] == "claude-opus-5-5"
    assert json.loads(b[b.index("--json-schema") + 1]) == auswerten.SCHEMA
    assert "link is in my bio" in gesehen["kw"]["input"] and "mr.monstron" not in gesehen["kw"]["input"]
    assert gesehen["kw"]["cwd"] != str(db.datei().parent)


def test_claude_code_nicht_angemeldet(monkeypatch):
    import json
    import subprocess

    import pytest
    monkeypatch.setattr(auswerten, "claude_programm", lambda: "claude")
    monkeypatch.setattr(subprocess, "run", lambda b, **kw: _Lauf(json.dumps(
        {"type": "result", "is_error": True, "result": "Not logged in · Please run /login"})))
    with pytest.raises(auswerten.AuswertungsFehler, match="Not logged in"):
        auswerten.frage_claude("x", "claude-opus-5-5")
    monkeypatch.setattr(auswerten, "claude_programm", lambda: None)
    with pytest.raises(auswerten.AuswertungsFehler, match="nicht gefunden"):
        auswerten.frage_claude("x", "claude-opus-5-5")


def test_koeder_nur_grossbuchstaben_oder_zahl():
    r = auswerten.regeln({"url": "u", "caption": "Type one line like, explain how it works. Comment 2027 and I'll send it"})
    assert r["koeder"]["wort"] == "2027"
    assert auswerten.regeln({"url": "u2", "caption": "Type one line, and Claude builds it"})["koeder"] is None
