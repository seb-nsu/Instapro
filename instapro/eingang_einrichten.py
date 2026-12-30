"""Einrichtungsassistent für den Telegram-Eingang.

Legt im (privaten) Eingangs-Repo den Workflow an, setzt die Secrets TELEGRAM_BOT_TOKEN und
TELEGRAM_CHAT_ID (verschlüsselt mit dem öffentlichen Schlüssel des Repos, PyNaCl) und das Label
„eingang“. Das Bot-Token wird auf dem PC nicht gespeichert.
"""
from __future__ import annotations

import base64
import textwrap
from pathlib import Path

import requests

from .quellen import github

SKRIPT = Path(__file__).resolve().parent.parent / "eingang-action" / "telegram_to_issues.py"
WORKFLOW_PFAD = ".github/workflows/telegram-eingang.yml"

KOPF = """\
# Von Instapro erzeugt. Holt geteilte Links vom Telegram-Bot und legt sie als Issues an.
# Nur von Hand (Actions → Telegram-Eingang → Run workflow): Ein Zeitplan kostet im privaten Repo Actions-Minuten.
# Normalerweise holt der PC die Links direkt vom Bot (Instapro: telegram_direkt.py, eingang-aufgabe.ps1).
# Keine fremden Actions, nur Python aus dem Runner. Rechte: nur Issues schreiben.
name: Telegram-Eingang
on:
  workflow_dispatch:
permissions:
  issues: write
concurrency:
  group: telegram-eingang
  cancel-in-progress: false
jobs:
  holen:
    runs-on: ubuntu-latest
    timeout-minutes: 5
    steps:
      - name: Links holen
        env:
          TELEGRAM_BOT_TOKEN: ${{ secrets.TELEGRAM_BOT_TOKEN }}
          TELEGRAM_CHAT_ID: ${{ secrets.TELEGRAM_CHAT_ID }}
          GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}
        run: |
          python3 - <<'PYTHON'
"""


def workflow_text() -> str:
    skript = SKRIPT.read_text(encoding="utf-8")
    return KOPF + textwrap.indent(skript, " " * 10) + " " * 10 + "PYTHON\n"


def chat_id_finden(bot_token: str) -> list[dict]:
    """Liest (ohne zu bestätigen) die letzten Nachrichten an den Bot und nennt die Absender-Chats."""
    r = requests.get(f"https://api.telegram.org/bot{bot_token}/getUpdates", timeout=20)
    if r.status_code != 200:
        raise ValueError("Bot-Token ungültig")
    chats = {}
    for u in r.json().get("result", []):
        c = (u.get("message") or u.get("channel_post") or {}).get("chat") or {}
        if c.get("id"):
            chats[c["id"]] = {"id": c["id"], "name": c.get("first_name") or c.get("title") or c.get("username")}
    return list(chats.values())


def _secret(repo: str, name: str, wert: str) -> None:
    from nacl import encoding, public
    k = github.anfrage("GET", f"/repos/{repo}/actions/secrets/public-key")
    if k.status_code != 200:
        raise github.GitHubFehler(f"Kein Zugriff auf Secrets ({k.status_code}). Token braucht „Secrets: write“.")
    schluessel = public.PublicKey(k.json()["key"].encode(), encoding.Base64Encoder())
    verschluesselt = base64.b64encode(public.SealedBox(schluessel).encrypt(wert.encode())).decode()
    r = github.anfrage("PUT", f"/repos/{repo}/actions/secrets/{name}",
                       json={"encrypted_value": verschluesselt, "key_id": k.json()["key_id"]})
    if r.status_code not in (201, 204):
        raise github.GitHubFehler(f"Secret {name} nicht gesetzt ({r.status_code})")


def einrichten(repo: str, bot_token: str, chat_id: str) -> list[str]:
    """Richtet alles ein. Gibt die erledigten Schritte zurück."""
    schritte = []
    info = github.anfrage("GET", f"/repos/{repo}")
    if info.status_code != 200:
        raise github.GitHubFehler(f"Repo {repo} nicht gefunden. Bitte zuerst privat anlegen.")
    if not info.json().get("private"):
        raise github.GitHubFehler(f"{repo} ist öffentlich. Der Eingang muss privat sein.")
    schritte.append("Repo gefunden (privat)")

    alt = github.anfrage("GET", f"/repos/{repo}/contents/{WORKFLOW_PFAD}")
    daten = {"message": "Telegram-Eingang (Instapro)",
             "content": base64.b64encode(workflow_text().encode()).decode()}
    if alt.status_code == 200:
        daten["sha"] = alt.json()["sha"]
    r = github.anfrage("PUT", f"/repos/{repo}/contents/{WORKFLOW_PFAD}", json=daten)
    if r.status_code not in (200, 201):
        raise github.GitHubFehler(f"Workflow nicht angelegt ({r.status_code}). Token braucht „Contents“ "
                                  "und „Workflows: write“.")
    schritte.append("Workflow angelegt")

    l = github.anfrage("POST", f"/repos/{repo}/labels", json={"name": "eingang", "color": "1d76db"})
    if l.status_code not in (201, 422):
        raise github.GitHubFehler(f"Label nicht angelegt ({l.status_code})")
    schritte.append("Label „eingang“ vorhanden")

    _secret(repo, "TELEGRAM_BOT_TOKEN", bot_token.strip())
    _secret(repo, "TELEGRAM_CHAT_ID", str(chat_id).strip())
    schritte.append("Secrets gesetzt")

    d = github.anfrage("POST", f"/repos/{repo}/actions/workflows/telegram-eingang.yml/dispatches",
                       json={"ref": info.json().get("default_branch") or "main"})
    schritte.append("Erster Lauf gestartet" if d.status_code == 204 else
                    f"Erster Lauf nicht gestartet ({d.status_code}); bei Bedarf unter Actions von Hand starten")
    return schritte
