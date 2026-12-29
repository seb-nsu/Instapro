"""SQLite-Datenbank: eine Datei `daten/instapro.db`. CSV und JSON sind nur Exporte.

WAL-Modus, damit Worker und Oberfläche gleichzeitig lesen und schreiben können.
"""
from __future__ import annotations

import json
import sqlite3
import tempfile
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from . import einstellungen
from .geheim import schwaerze

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (schluessel TEXT PRIMARY KEY, wert TEXT);

CREATE TABLE IF NOT EXISTS auftraege (
    id INTEGER PRIMARY KEY,
    art TEXT NOT NULL,                 -- link | account | lokal
    eingabe TEXT NOT NULL,
    quelle TEXT NOT NULL DEFAULT 'pc', -- pc | telegram | beobachtet
    issue_nr INTEGER,
    status TEXT NOT NULL DEFAULT 'wartend',
    versuche INTEGER NOT NULL DEFAULT 0,
    fehler TEXT,
    ergebnis TEXT,
    erstellt TEXT NOT NULL,
    aktualisiert TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS auftraege_issue ON auftraege(issue_nr) WHERE issue_nr IS NOT NULL;

CREATE TABLE IF NOT EXISTS inhalte (
    id INTEGER PRIMARY KEY,
    url TEXT NOT NULL UNIQUE,
    plattform TEXT, autor TEXT, datum TEXT, typ TEXT, titel TEXT,
    caption TEXT, kommentare TEXT, ocr_text TEXT, transkript TEXT, webtext TEXT,
    status TEXT NOT NULL DEFAULT 'neu', notiz TEXT,
    erstellt TEXT NOT NULL, aktualisiert TEXT NOT NULL
);
CREATE VIRTUAL TABLE IF NOT EXISTS inhalte_fts USING fts5(
    titel, caption, kommentare, ocr_text, transkript, webtext, notiz,
    content='inhalte', content_rowid='id', tokenize='unicode61 remove_diacritics 2'
);
CREATE TRIGGER IF NOT EXISTS inhalte_ai AFTER INSERT ON inhalte BEGIN
  INSERT INTO inhalte_fts(rowid, titel, caption, kommentare, ocr_text, transkript, webtext, notiz)
  VALUES (new.id, new.titel, new.caption, new.kommentare, new.ocr_text, new.transkript, new.webtext, new.notiz);
END;
CREATE TRIGGER IF NOT EXISTS inhalte_ad AFTER DELETE ON inhalte BEGIN
  INSERT INTO inhalte_fts(inhalte_fts, rowid, titel, caption, kommentare, ocr_text, transkript, webtext, notiz)
  VALUES ('delete', old.id, old.titel, old.caption, old.kommentare, old.ocr_text, old.transkript, old.webtext, old.notiz);
END;
CREATE TRIGGER IF NOT EXISTS inhalte_au AFTER UPDATE ON inhalte BEGIN
  INSERT INTO inhalte_fts(inhalte_fts, rowid, titel, caption, kommentare, ocr_text, transkript, webtext, notiz)
  VALUES ('delete', old.id, old.titel, old.caption, old.kommentare, old.ocr_text, old.transkript, old.webtext, old.notiz);
  INSERT INTO inhalte_fts(rowid, titel, caption, kommentare, ocr_text, transkript, webtext, notiz)
  VALUES (new.id, new.titel, new.caption, new.kommentare, new.ocr_text, new.transkript, new.webtext, new.notiz);
END;

CREATE TABLE IF NOT EXISTS repos (
    full_name TEXT PRIMARY KEY,        -- klein geschrieben: besitzer/repo
    anzeige TEXT, github_id INTEGER, url TEXT, beschreibung TEXT,
    sterne INTEGER, sprache TEXT, lizenz TEXT, topics TEXT,
    archiviert INTEGER, fork INTEGER, letzter_push TEXT,
    existiert INTEGER,                 -- 1 ja, 0 nein, NULL ungeprüft
    status TEXT NOT NULL DEFAULT 'neu',-- neu | geprueft | uebernommen | verworfen
    fuer_extern INTEGER NOT NULL DEFAULT 0,
    erstmals TEXT NOT NULL, zuletzt TEXT NOT NULL, geprueft_am TEXT,
    projekt TEXT,                      -- wofür: frei eingetragen, mehrere mit Komma
    vorschlaege TEXT,                  -- JSON: ähnliche Namen, falls es das Repo nicht gibt; NULL = noch nicht gesucht
    ersetzt_durch TEXT                 -- vom Nutzer bestätigter richtiger Name
);

CREATE TABLE IF NOT EXISTS fundstellen (
    id INTEGER PRIMARY KEY,
    repo TEXT NOT NULL REFERENCES repos(full_name),
    inhalt_url TEXT NOT NULL,
    plattform TEXT, autor TEXT,
    fundort TEXT NOT NULL,             -- link | caption | kommentar_autor | kommentar | bio | ocr | ocr_ohne_domain | audio | web
                                       -- | eingang | auswertung
    stufe INTEGER NOT NULL,            -- 1 sicher ... 4 unsicher
    zeit_s REAL, textauszug TEXT,
    erstellt TEXT NOT NULL,
    UNIQUE (repo, inhalt_url, fundort)
);

CREATE TABLE IF NOT EXISTS beobachtet (
    id INTEGER PRIMARY KEY,
    plattform TEXT NOT NULL, name TEXT NOT NULL,
    aktiv INTEGER NOT NULL DEFAULT 1,
    archiv_fertig INTEGER NOT NULL DEFAULT 0,
    zuletzt_gelaufen TEXT,
    UNIQUE (plattform, name)
);

CREATE TABLE IF NOT EXISTS gesehen (
    plattform TEXT NOT NULL, kennung TEXT NOT NULL, account TEXT, erstellt TEXT NOT NULL,
    PRIMARY KEY (plattform, kennung)
);

CREATE TABLE IF NOT EXISTS cache (
    schluessel TEXT PRIMARY KEY, wert TEXT NOT NULL, gespeichert REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS lokal_laeufe (
    id INTEGER PRIMARY KEY, ort TEXT, radius_km INTEGER, lat REAL, lon REAL,
    parameter TEXT, gemeinden TEXT, erstellt TEXT NOT NULL, fertig TEXT
);

CREATE TABLE IF NOT EXISTS lokal_posts (
    shortcode TEXT PRIMARY KEY, url TEXT, typ TEXT, username TEXT, owner_id TEXT,
    ort_name TEXT, ort_id TEXT, lat REAL, lon REAL,
    entfernung_km REAL, entfernung_bezug TEXT,   -- ortsmarkierung | gemeinde | unbekannt
    gemeinde TEXT, quelle TEXT,                 -- location:<id> | #hashtag
    datum TEXT, likes INTEGER, kommentare INTEGER, aufrufe INTEGER,
    caption TEXT, werbung INTEGER, gefiltert TEXT,
    lauf_id INTEGER, zuerst_gesehen TEXT NOT NULL, zuletzt_gesehen TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS lokal_treffer (
    lauf_id INTEGER NOT NULL, shortcode TEXT NOT NULL, PRIMARY KEY (lauf_id, shortcode)
);

CREATE TABLE IF NOT EXISTS lokal_konto_treffer (
    lauf_id INTEGER NOT NULL, username TEXT NOT NULL,
    gemeinde TEXT, km REAL, quelle TEXT,          -- web | kontosuche (mehrere mit Komma)
    ortsbezug TEXT, privat INTEGER,               -- z. B. "Bio: Neckarsulm" oder leer
    PRIMARY KEY (lauf_id, username)
);

CREATE TABLE IF NOT EXISTS lokal_accounts (
    username TEXT PRIMARY KEY, owner_id TEXT, profil_url TEXT,
    follower INTEGER, kategorie TEXT, business INTEGER, bio TEXT, externer_link TEXT,
    status TEXT NOT NULL DEFAULT 'neu',          -- neu | interessant | kontaktiert | uninteressant
    notiz TEXT, profil_geladen TEXT,
    zuerst_gesehen TEXT NOT NULL, zuletzt_gesehen TEXT NOT NULL,
    voller_name TEXT, privat INTEGER, stadt TEXT
);

CREATE TABLE IF NOT EXISTS auswertungen (
    inhalt_id INTEGER PRIMARY KEY REFERENCES inhalte(id) ON DELETE CASCADE,
    ergebnis TEXT NOT NULL,            -- JSON von Claude (module/auswerten.py)
    modell TEXT, stand TEXT NOT NULL,  -- stand = inhalte.aktualisiert zum Zeitpunkt der Auswertung
    erstellt TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS protokoll (
    id INTEGER PRIMARY KEY, zeit TEXT NOT NULL, stufe TEXT NOT NULL, text TEXT NOT NULL
);
"""

_lokal = threading.local()


def jetzt() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


_kopie: Path | None = None              # gesetzt, solange `auf_kopie` läuft


def datei() -> Path:
    return _kopie or einstellungen.pfad("instapro.db")


# Spalten, die nach der ersten Version dazukamen (bestehende Datenbanken bekommen sie hier)
NACHTRAEGE = {"lokal_accounts": {"voller_name": "TEXT", "privat": "INTEGER", "stadt": "TEXT"},
              "repos": {"projekt": "TEXT", "vorschlaege": "TEXT", "ersetzt_durch": "TEXT"}}


def _nachruesten(con: sqlite3.Connection) -> None:
    for tabelle, spalten in NACHTRAEGE.items():
        da = {r[1] for r in con.execute(f"PRAGMA table_info({tabelle})")}
        for name, typ in spalten.items():
            if name not in da:
                try:
                    con.execute(f"ALTER TABLE {tabelle} ADD COLUMN {name} {typ}")
                except sqlite3.OperationalError as e:      # ein anderer Thread oder Prozess war schneller
                    if "duplicate column" not in str(e):
                        raise
    _stand_umbenennen(con)


def _stand_umbenennen(con: sqlite3.Connection) -> None:
    """Aus „angesehen“ wird „geprüft“. Nur der Name ändert sich; „übernommen“ und Sterne bleiben unberührt.

    Vorher entsteht einmalig eine Sicherung, die nicht mit den täglichen Sicherungen gelöscht wird.
    """
    if not con.execute("SELECT 1 FROM repos WHERE status = 'angesehen' LIMIT 1").fetchone():
        return
    ziel = datei().parent / "sicherung" / "vor-umstellung-stand.db"
    if not ziel.exists():
        ziel.parent.mkdir(parents=True, exist_ok=True)
        dst = sqlite3.connect(ziel)
        try:
            con.backup(dst)
        finally:
            dst.close()
    con.execute("UPDATE repos SET status = 'geprueft' WHERE status = 'angesehen'")


def verbindung() -> sqlite3.Connection:
    con = getattr(_lokal, "con", None)
    if con is None:
        con = sqlite3.connect(datei(), timeout=30, isolation_level=None, check_same_thread=False)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA foreign_keys=ON")
        con.executescript(SCHEMA)
        _nachruesten(con)
        _lokal.con = con
    return con


def schliessen() -> None:
    con = getattr(_lokal, "con", None)
    if con is not None:
        con.close()
        _lokal.con = None


@contextmanager
def auf_kopie() -> Iterator[Path]:
    """Arbeitet im Block auf einer Wegwerf-Kopie. Die echte Datenbank wird nur lesend geöffnet."""
    global _kopie
    echt = datei()
    schliessen()
    with tempfile.TemporaryDirectory(prefix="instapro-vorschau-") as ordner:
        ziel = Path(ordner) / "instapro.db"
        if echt.exists():
            src, dst = sqlite3.connect(f"{echt.resolve().as_uri()}?mode=ro", uri=True), sqlite3.connect(ziel)
            try:
                src.backup(dst)
            finally:
                dst.close()
                src.close()
        _kopie = ziel
        try:
            yield ziel
        finally:
            schliessen()                   # sonst kann Windows den Ordner nicht löschen
            _kopie = None


@contextmanager
def transaktion() -> Iterator[sqlite3.Connection]:
    con = verbindung()
    con.execute("BEGIN IMMEDIATE")
    try:
        yield con
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise


def abfrage(sql: str, params: tuple | dict = ()) -> list[dict]:
    return [dict(r) for r in verbindung().execute(sql, params).fetchall()]


def eins(sql: str, params: tuple | dict = ()) -> dict | None:
    r = verbindung().execute(sql, params).fetchone()
    return dict(r) if r else None


def ausfuehren(sql: str, params: tuple | dict = ()) -> int:
    cur = verbindung().execute(sql, params)
    return cur.lastrowid or cur.rowcount


# ---------------------------------------------------------------- Kleinkram ----

def log(text: str, stufe: str = "info") -> None:
    text = schwaerze(str(text))[:2000]
    try:
        ausfuehren("INSERT INTO protokoll (zeit, stufe, text) VALUES (?, ?, ?)", (jetzt(), stufe, text))
        ausfuehren("DELETE FROM protokoll WHERE id < (SELECT MAX(id) - 5000 FROM protokoll)")
    except sqlite3.Error:
        pass
    print(f"[{stufe}] {text}", flush=True)


def meta_hole(schluessel: str, standard: str = "") -> str:
    r = eins("SELECT wert FROM meta WHERE schluessel = ?", (schluessel,))
    return r["wert"] if r else standard


def meta_setze(schluessel: str, wert: str) -> None:
    ausfuehren("INSERT INTO meta (schluessel, wert) VALUES (?, ?) "
               "ON CONFLICT(schluessel) DO UPDATE SET wert = excluded.wert", (schluessel, wert))


def cache_hole(schluessel: str, max_alter_s: float) -> Any | None:
    r = eins("SELECT wert, gespeichert FROM cache WHERE schluessel = ?", (schluessel,))
    if not r or time.time() - r["gespeichert"] > max_alter_s:
        return None
    return json.loads(r["wert"])


def cache_setze(schluessel: str, wert: Any) -> None:
    ausfuehren("INSERT INTO cache (schluessel, wert, gespeichert) VALUES (?, ?, ?) "
               "ON CONFLICT(schluessel) DO UPDATE SET wert = excluded.wert, gespeichert = excluded.gespeichert",
               (schluessel, json.dumps(wert, ensure_ascii=False), time.time()))


TAG = 86400
