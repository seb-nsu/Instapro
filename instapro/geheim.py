"""Geheimnisse (GitHub-Token) in der Windows-Anmeldeinformationsverwaltung über `keyring`.

Fällt auf die Umgebungsvariable GITHUB_TOKEN zurück. Tokens werden nie geloggt.
"""
from __future__ import annotations

import os
import re

DIENST = "instapro"


def hole(name: str) -> str:
    try:
        import keyring
        wert = keyring.get_password(DIENST, name)
        if wert:
            return wert
    except Exception:  # noqa: BLE001 - kein Schlüsselbund verfügbar
        pass
    return os.environ.get(name.upper(), "")


def setze(name: str, wert: str) -> None:
    import keyring
    if wert:
        keyring.set_password(DIENST, name, wert)
    else:
        try:
            keyring.delete_password(DIENST, name)
        except Exception:  # noqa: BLE001
            pass


_MUSTER = [
    re.compile(r"bot\d+:[A-Za-z0-9_-]{20,}"),                 # Telegram-Bot-Token in URLs
    re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),                # GitHub-Tokens
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"(sessionid|csrftoken)=[^;\s]+", re.I),       # Instagram-Cookies
]


def schwaerze(text: str) -> str:
    """Entfernt Tokens und Session-Cookies aus Text, bevor er ins Protokoll geht."""
    for m in _MUSTER:
        text = m.sub("***", text)
    return text
