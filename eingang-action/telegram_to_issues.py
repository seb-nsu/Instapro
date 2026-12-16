"""Telegram → GitHub-Issues. Läuft als GitHub Action im privaten Repo `instatool-eingang`, alle 3 Stunden.

Nur Standardbibliothek. Der Bot antwortet nie. Nur Nachrichten aus der eigenen Chat-ID werden
übernommen; alles andere wird verworfen. Erst werden die Issues angelegt, dann die Nachrichten bei
Telegram bestätigt (offset), damit bei einem Fehler nichts verloren geht. Doppelte verhindert die
Markierung `tg:<update_id>` im Issue-Text.

Umgebung: TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, GITHUB_TOKEN, GITHUB_REPOSITORY
"""
import json
import os
import re
import sys
import urllib.error
import urllib.request

URL_RE = re.compile(r"https?://[^\s<>\"']+")


def anfrage(url, daten=None, kopf=None, methode=None):
    req = urllib.request.Request(url, data=json.dumps(daten).encode() if daten is not None else None,
                                 headers={"Content-Type": "application/json", **(kopf or {})}, method=methode)
    with urllib.request.urlopen(req, timeout=30) as r:
        inhalt = r.read()
        return json.loads(inhalt) if inhalt else {}


def links_aus(nachricht):
    text = nachricht.get("text") or nachricht.get("caption") or ""
    funde = URL_RE.findall(text)
    for e in (nachricht.get("entities") or []) + (nachricht.get("caption_entities") or []):
        if e.get("type") == "text_link" and e.get("url"):
            funde.append(e["url"])
    return text, list(dict.fromkeys(u.rstrip(".,;:!?)") for u in funde))


def main():
    bot = os.environ["TELEGRAM_BOT_TOKEN"]
    chat = str(os.environ["TELEGRAM_CHAT_ID"]).strip()
    gh_kopf = {"Authorization": "Bearer " + os.environ["GITHUB_TOKEN"], "Accept": "application/vnd.github+json",
               "User-Agent": "instapro-eingang"}
    repo = os.environ["GITHUB_REPOSITORY"]
    tg = f"https://api.telegram.org/bot{bot}"

    updates = anfrage(f"{tg}/getUpdates?timeout=0&allowed_updates=%5B%22message%22%2C%22channel_post%22%5D")
    liste = updates.get("result") or []
    if not liste:
        print("Keine neuen Nachrichten.")
        return 0

    vorhandene = set()
    for issue in anfrage(f"https://api.github.com/repos/{repo}/issues?state=all&labels=eingang&per_page=100",
                         kopf=gh_kopf):
        vorhandene.update(re.findall(r"tg:(\d+)", issue.get("body") or ""))

    angelegt = verworfen = 0
    for u in liste:
        n = u.get("message") or u.get("channel_post") or {}
        if str((n.get("chat") or {}).get("id")) != chat:
            verworfen += 1
            continue
        text, urls = links_aus(n)
        if not urls or str(u["update_id"]) in vorhandene:
            continue
        titel = urls[0][:200]
        koerper = "\n".join(urls) + "\n\n" + text[:3000] + f"\n\n<!-- tg:{u['update_id']} -->"
        anfrage(f"https://api.github.com/repos/{repo}/issues", {"title": titel, "body": koerper,
                                                                "labels": ["eingang"]}, gh_kopf)
        angelegt += 1

    # Erst jetzt bestätigen: Telegram löscht damit alles bis einschließlich der letzten update_id
    anfrage(f"{tg}/getUpdates?timeout=0&offset={liste[-1]['update_id'] + 1}")
    print(f"{angelegt} Links übernommen, {verworfen} fremde Nachrichten verworfen.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except urllib.error.HTTPError as e:              # Token nie ausgeben
        print(f"HTTP-Fehler {e.code} bei {e.url.split('/bot')[0]}", file=sys.stderr)
        sys.exit(1)
