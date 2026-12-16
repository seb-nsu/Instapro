"""Befehle: `instapro start` (Oberfläche), `instapro geplant` (für die Windows-Aufgabe) und mehr."""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

BASIS = Path(__file__).resolve().parent.parent


def umgebung() -> None:
    """Wie umgebung.bat: Browser, Modelle und Programme aus dem Instapro-Ordner nehmen.

    So kann die Desktop-Verknüpfung direkt auf instapro.exe zeigen (keine .bat-Datei, die
    Virenscanner wie Bitdefender gern anschlagen lassen).
    """
    werkzeuge = BASIS / "werkzeuge"
    if werkzeuge.is_dir():
        os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(werkzeuge / "browser"))
        os.environ.setdefault("HF_HOME", str(werkzeuge / "modelle"))
    skripte = Path(sys.executable).parent
    if str(skripte) not in os.environ.get("PATH", "").split(os.pathsep):
        os.environ["PATH"] = str(skripte) + os.pathsep + os.environ.get("PATH", "")
    os.environ.setdefault("PYTHONUTF8", "1")


def main(argv: list[str] | None = None) -> int:
    umgebung()
    ap = argparse.ArgumentParser(prog="instapro", description="Instapro: GitHub-Finder, Lokal-Finder, Merken")
    sub = ap.add_subparsers(dest="befehl")
    sub.add_parser("start", help="Oberfläche im Browser öffnen (mit Hintergrund-Worker)")
    sub.add_parser("worker", help="nur den Worker laufen lassen (ohne Oberfläche)")
    g = sub.add_parser("geplant", help="Eingang holen und Aufträge abarbeiten, dann beenden")
    g.add_argument("--minuten", type=float, default=120)
    g.add_argument("--log", action="store_true", help="Ausgabe nach daten/geplant.log schreiben")
    l = sub.add_parser("link", help="Links oder @namen einreihen")
    l.add_argument("eingaben", nargs="+")
    a = sub.add_parser("login", help="Instagram-Anmeldung im Browserfenster")
    a.add_argument("name")
    a.add_argument("--firefox", action="store_true", help="Anmeldung aus Firefox übernehmen")
    sub.add_parser("status", help="Warteschlange und Sperren anzeigen")
    sub.add_parser("sichern", help="Datenbank jetzt sichern")
    t = sub.add_parser("test-lokal", help="wenige Testanfragen: liefert Instagram Orte, Ortsposts und Hashtags?")
    t.add_argument("ort")
    w_ = sub.add_parser("auswerten", help="gemerkte Inhalte nach Nützlichem durchsuchen (Claude)")
    w_.add_argument("--max", type=int, default=None, help="höchstens so viele Inhalte")
    w_.add_argument("--url", help="nur diesen Inhalt (neu) auswerten")
    w_.add_argument("--regeln", action="store_true", help="nur die Regel-Funde zeigen, ohne Claude")
    w_.add_argument("--markdown", help="Sammlung als Markdown in diese Datei schreiben")
    args = ap.parse_args(argv)

    if args.befehl in (None, "start"):
        app = Path(__file__).with_name("app.py")
        return subprocess.call([sys.executable, "-m", "streamlit", "run", str(app),
                                "--server.address", "127.0.0.1", "--server.port", "8517",
                                "--server.headless", "false", "--browser.gatherUsageStats", "false",
                                "--theme.base", "light"])
    from . import db, worker
    if args.befehl == "worker":
        w = worker.Worker()
        w.start()
        try:
            while w.is_alive():
                w.join(1)
        except KeyboardInterrupt:
            w.stop()
        return 0
    if args.befehl == "geplant":
        if args.log:
            from . import einstellungen
            datei = open(einstellungen.pfad("geplant.log"), "a", encoding="utf-8")  # noqa: SIM115
            sys.stdout = sys.stderr = datei
        n = worker.einmal(max_minuten=args.minuten)
        from . import export
        export.landkarte_datei()                  # Export für die Projektlandkarte beim täglichen Lauf
        print(f"{n} Aufträge bearbeitet")
        return 0
    if args.befehl == "link":
        n = worker.links_einreihen("\n".join(args.eingaben))
        print(f"{n} neue Aufträge")
        return 0
    if args.befehl == "login":
        from .login import anmelden, aus_firefox
        print("Angemeldet als", aus_firefox(args.name) if args.firefox else anmelden(args.name))
        return 0
    if args.befehl == "status":
        import json
        print(json.dumps(worker.status(), ensure_ascii=False, indent=2))
        return 0
    if args.befehl == "test-lokal":
        from .quellen import instagram
        for zeile in instagram.diagnose(args.ort):
            print(zeile)
        return 0
    if args.befehl == "auswerten":
        import json as _json
        from .module import auswerten
        if args.regeln:
            for i in db.abfrage("SELECT * FROM inhalte ORDER BY erstellt"):
                print(i["url"], _json.dumps(auswerten.regeln(i), ensure_ascii=False))
        elif args.url:
            i = db.eins("SELECT * FROM inhalte WHERE url = ?", (args.url,))
            if not i:
                print("Diesen Inhalt gibt es nicht.")
                return 1
            try:
                print(_json.dumps(auswerten.auswerten(i), ensure_ascii=False, indent=2))
            except auswerten.AuswertungsFehler as e:
                print(e)
                return 1
        else:
            n, fehler = auswerten.offene_auswerten(args.max, lambda k, g, i: print(f"{k + 1}/{g} {i['url']}"))
            print(f"{n} ausgewertet")
            for f in fehler:
                print("Fehler:", f)
        if args.markdown:
            Path(args.markdown).write_text(auswerten.als_markdown(auswerten.sammlung()), encoding="utf-8")
            print(f"Geschrieben: {args.markdown}")
        return 0
    if args.befehl == "sichern":
        from . import sicherung
        print(sicherung.sichern())
        return 0
    db.schliessen()
    return 0


if __name__ == "__main__":
    sys.exit(main())
