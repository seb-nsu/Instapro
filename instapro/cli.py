"""Befehle: `instapro start` (Oberfläche), `instapro geplant` (für die Windows-Aufgabe) und mehr."""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="instapro", description="Instapro: GitHub-Finder, Lokal-Finder, Merken")
    sub = ap.add_subparsers(dest="befehl")
    sub.add_parser("start", help="Oberfläche im Browser öffnen (mit Hintergrund-Worker)")
    sub.add_parser("worker", help="nur den Worker laufen lassen (ohne Oberfläche)")
    g = sub.add_parser("geplant", help="Eingang holen und Aufträge abarbeiten, dann beenden")
    g.add_argument("--minuten", type=float, default=120)
    l = sub.add_parser("link", help="Links oder @namen einreihen")
    l.add_argument("eingaben", nargs="+")
    a = sub.add_parser("login", help="Instagram-Anmeldung im Browserfenster")
    a.add_argument("name")
    a.add_argument("--firefox", action="store_true", help="Anmeldung aus Firefox übernehmen")
    sub.add_parser("status", help="Warteschlange und Sperren anzeigen")
    sub.add_parser("sichern", help="Datenbank jetzt sichern")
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
        n = worker.einmal(max_minuten=args.minuten)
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
    if args.befehl == "sichern":
        from . import sicherung
        print(sicherung.sichern())
        return 0
    db.schliessen()
    return 0


if __name__ == "__main__":
    sys.exit(main())
