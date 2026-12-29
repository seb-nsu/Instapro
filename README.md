# Instapro

Instapro läuft auf deinem Windows-PC und hat drei Teile:

1. **GitHub-Finder:** Sucht in Instagram-Posts und -Reels, TikToks und YouTube Shorts nach GitHub-Repos. Er liest die Beschreibung, Links, Kommentare, den Bio-Link, Text im Bild oder Video (OCR) und Gesprochenes (Whisper). Ganze Accounts wie `gittrend.io` liest er in Etappen komplett, danach nur noch neue Posts.
2. **Lokal-Finder:** Findet Accounts, Posts, Reels und Videos rund um einen Ort, zum Beispiel Heilbronn mit 10 bis 60 km Umkreis. Es gibt acht zuschaltbare Filter, eine Notiz und einen Status pro Account und eine Anzeige „seit dem letzten Mal neu“. Die Accounts kommen aus der Websuche und der Instagram-Kontosuche je Gemeinde; jedes Profil wird geprüft (Ort in Name oder Bio, Follower, Person oder Firma). Posts nach Ort oder Hashtag liefert Instaloader seit Ende 2026 nicht mehr. Standard ist deshalb [instagrapi](https://github.com/subzeroid/instagrapi) mit der Sitzung des Zweit-Accounts (wie die Android-App, mit Pausen und Obergrenze je Suche, kostenlos, Sperrrisiko trägt der Zweit-Account); alternativ mit einem Schlüssel von [HikerAPI](https://hikerapi.com) (bezahlt, etwa 1 $ pro 1000 Anfragen, Obergrenze je Suche einstellbar) holt der Lokal-Finder sie dort, ohne den Zweit-Account zu benutzen. `instapro test-lokal <Ort>` prüft mit zwei Anfragen, ob die Wege für deine Sitzung klappen.
3. **Merken:** Jeder geteilte Link wird mit seinem Inhalt gespeichert (Beschreibung, Text im Video, Gesprochenes, Webseitentext) und ist per Volltext durchsuchbar.

Auf dem Handy brauchst du nur Telegram. Du teilst Links an deinen eigenen Bot, der Bot antwortet nie. Alles andere passiert am PC. Links kannst du dort auch direkt einfügen, einzeln, viele auf einmal oder als Textdatei.

## Installation

1. Den Code nach `E:\Claude\Instapro` holen. Mit Git geht das über `git clone https://github.com/seb-nsu/Instapro E:\Claude\Instapro`. Ohne Git lädst du auf GitHub unter „Code → Download ZIP“ die Datei herunter und entpackst sie dort.
2. **`installieren.bat` doppelklicken.** Das Skript holt uv und ein eigenes Python 3.12 in den Ordner. Danach installiert es die Pakete und den Browser für die Anmeldung und lädt die Modelle für Texterkennung und Whisper. Es legt eine Desktop-Verknüpfung „Instapro“ an und richtet den automatischen Lauf ein. Adminrechte sind nicht nötig, beim ersten Mal dauert es etwa 10 bis 15 Minuten.
   - Die Spürnase ist privat. Ist Git mit deiner GitHub-Anmeldung eingerichtet, holt das Skript sie darüber. Sonst fragt es einmal nach einem GitHub-Token.
3. Über **Instapro** auf dem Desktop starten. Die Oberfläche öffnet sich im Browser unter `http://127.0.0.1:8517` und ist nur auf diesem PC erreichbar.

Zum Aktualisieren neuen Code holen (`git pull` oder neue ZIP) und `installieren.bat` noch einmal ausführen.

## Einrichtung (Reiter „Einstellungen“)

1. **Instagram:** Einzelne Beiträge liest Instapro ohne Konto, unsichtbar und stumm im Hintergrund (mit Microsoft Edge, höchstens 20 am Tag, mit Pausen). Dafür ist nichts einzurichten. Verlangt Instagram eine Anmeldung, pausiert Instapro 24 Stunden.

   Nur für ganze Accounts und den Lokal-Finder über Instagram braucht es den Weg „Mit dem Zweit-Account“. Achtung: Instagram kann das Konto dafür einschränken oder sperren. Dann den Namen des Zweit-Accounts eintragen.
   - Am einfachsten: In Firefox mit dem Zweit-Account bei Instagram angemeldet sein und „Aus Firefox übernehmen“ klicken. Instapro liest nur die Instagram-Cookies und prüft, dass es der eingetragene Account ist; ein anderer Account wird abgelehnt.
   - Sonst „Im Browserfenster anmelden“: Fragt Instagram dort nach einer Bestätigung auf einem anderen Gerät, danach im Fenster die Seite neu laden.

   Instapro speichert nur die Session, nie das Passwort. **Nie den Hauptaccount verwenden.**
2. **GitHub-Token:** Auf github.com unter Settings → Developer settings → Fine-grained tokens ein Token anlegen.
   - Repository access: `instatool-eingang` und `Projektlandkarte`, bei Bedarf auch `Spuernase`.
   - Rechte für `instatool-eingang`: Contents, Issues, Secrets, Workflows und Actions, jeweils Lesen und Schreiben.
   - Rechte für `Projektlandkarte` und `Spuernase`: Contents, Lesen.
   - Konto-Recht: Starring, Lesen und Schreiben.

   Das Token landet in der Windows-Anmeldeinformationsverwaltung.
3. **Telegram-Eingang:**
   - In Telegram bei `@BotFather` mit `/newbot` einen Bot anlegen und das Token kopieren.
   - Auf GitHub ein **privates** Repo `instatool-eingang` anlegen (leer, mit README).
   - Dem neuen Bot eine beliebige Nachricht schicken.
   - In Instapro das Bot-Token einfügen, „Chat-ID suchen“, deinen Chat wählen und „Eingang einrichten“ klicken.

   Instapro legt dann im Eingangs-Repo den Workflow an und speichert Bot-Token und Chat-ID verschlüsselt als Secrets. Das Bot-Token liegt zusätzlich in der Windows-Anmeldeinformationsverwaltung, damit holt der PC die Links selbst. Wer nur diesen Weg nutzt, klickt stattdessen „Nur Ausweichweg auf dem PC speichern“; das Eingangs-Repo braucht es dann nicht.

4. **Auswertung mit Claude (optional):** Standard ist „Claude Code auf diesem PC“: Instapro ruft das installierte und angemeldete Claude Code (`claude -p`) auf, ohne Werkzeuge, ohne MCP und ohne Verlauf. Das läuft über dein Claude-Abo und zählt gegen dessen Nutzungsgrenzen. Ausweichweg ist die Anthropic-API mit Schlüssel von console.anthropic.com (extra bezahlt, je Beitrag grob 1 bis 5 Cent). „Höchstens je Lauf“ begrenzt beides. Ohne Claude zeigt Instapro nur die schnellen Funde (Repos, Links, Dateinamen wie `AGENTS.md`, Kommentar-Köder).

## So läuft es

```
Handy: Link teilen → Telegram-Bot
PC (Windows-Aufgabe „Instapro Eingang“, alle 3 h): Links direkt vom Bot holen
PC (bei Anmeldung, täglich 12 Uhr, solange die Oberfläche offen ist): Links holen → abarbeiten
Ersatz: GitHub Action im privaten Repo instatool-eingang, nur von Hand: Nachrichten → Issues → PC
```

- **Der PC muss innerhalb von 24 Stunden einmal laufen.** So lange hebt Telegram Nachrichten auf, danach sind sie weg. Bleibt er länger aus: In `instatool-eingang` unter Actions „Telegram-Eingang“ mindestens einmal am Tag von Hand starten (geht auch am Handy); die Links warten dann als Issues, bis der PC an ist.
- Bei der Windows-Anmeldung und täglich um 12 Uhr (nachgeholt, falls der PC aus war) arbeitet Instapro alles im Hintergrund ab. Ist die Oberfläche offen, übernimmt das ihr eigener Worker.
- **Direkt vom Bot:** Dafür muss das Bot-Token unter Einstellungen › Telegram auf dem PC gespeichert sein. Damit der Abruf auch klappt, wenn die Oberfläche zu ist, legt `eingang-aufgabe.ps1` einmalig eine Windows-Aufgabe an, die alle 3 Stunden nur den Eingang holt:

  ```
  powershell -ExecutionPolicy Bypass -File .\eingang-aufgabe.ps1              # anlegen
  powershell -ExecutionPolicy Bypass -File .\eingang-aufgabe.ps1 -Entfernen   # wieder löschen
  ```

  Prüfen: In der Windows-Aufgabenplanung steht „Instapro Eingang“ mit dem letzten Ergebnis `0x0`. In der Übersicht von Instapro steht, wann der Eingang zuletzt abgerufen wurde.
- **Die GitHub Action hat keinen Zeitplan mehr.** Sie liegt in einem privaten Repo und würde bei jedem Lauf Actions-Minuten kosten. Lief sie in den letzten 4 Stunden erfolgreich, liest der PC nur ihre Issues, sonst fragt er den Bot. Die Übersicht zeigt deshalb dauerhaft einen Hinweis zur Telegram-Action (nicht gestartet oder seit über 4 Stunden nicht gelaufen). Steht dahinter „Bis dahin holt der PC die Links direkt vom Bot“, ist alles in Ordnung.
- Beobachtete Accounts prüft Instapro einmal am Tag auf neue Posts.
- **Instagram fragt nur dein PC ab**, nie die Cloud. Zwischen den Anfragen liegen zufällige Pausen. Drosselt Instagram (429, „Please wait“), stoppt Instapro alle Instagram-Aufträge für 30 Minuten, bei Wiederholung länger. Andere Aufträge laufen weiter. Instapro versucht nicht, die Drosselung zu umgehen.

## Reiter

| Reiter | Inhalt |
|---|---|
| Übersicht | Zahlen, neueste Repos, Protokoll, „Eingang jetzt abrufen“ |
| Links einfügen | Links, `@namen` oder Textdatei einreihen, Warteschlange |
| Repos | Gefundene Repos mit Stand (neu, geprüft, übernommen, verworfen), Projekt, Stufe, Fundort, Abgleich mit der Projektlandkarte, Stern-Knopf, CSV; darunter „Nicht gefundene Namen“ mit ähnlichen Namen zur Auswahl |
| Gemerkt | Volltextsuche über alles Gelesene, Status, Notiz, Kopierknopf; je Beitrag „Nützlich“ (Skills, Prompts, Dokumente, Tools, Repos, Links) und die Ansicht „Nützliches gesammelt“ mit Markdown-Export |
| Lokal-Finder | Ort, Umkreis, Auswahl, Filter, letzte Suchen, Accounts mit Status und Notiz, CSV |
| Accounts | Beobachtete Accounts, Stand des Archivs |
| Einstellungen | Anmeldung, Token, Telegram-Assistent, Analyse-Modus, Pausen, Datenschutz |

**Stufen der Repo-Funde:**
- 1: sicherer Link
- 2: `github.com/…` als Text, Bio oder Kommentar
- 3: aus Bild- oder Tontext oder aus der Claude-Auswertung, bitte prüfen
- 4: `besitzer/repo` ohne Domain, nur behalten, wenn es das Repo gibt

**Nicht gefundene Namen:** Gibt es einen gelesenen Namen bei GitHub nicht, bleibt er trotzdem stehen. Instapro sucht ähnliche Namen und zeigt sie unter der Repo-Tabelle. Ersetzt wird erst, wenn du „Das ist es“ klickst.

**Repos nachtragen:** Repos, die nur in älteren Auswertungen stehen, trägst du einmal nach. In PowerShell im Instapro-Ordner:

```
.venv\Scripts\instapro.exe nachtrag                 # Vorschau, ändert nichts
.venv\Scripts\instapro.exe nachtrag --ausfuehren    # sichert die Datenbank und trägt ein
```

Neue Einträge bekommen den Stand „neu“, vorhandene bleiben, wie sie sind. Es wird kein Stern gesetzt. Bricht GitHub wegen zu vieler Anfragen ab, den Befehl später noch einmal starten. Mit `--auch-texte` kommen auch verlesene `github.com/…`-Namen aus Beschreibung, Bild- und Tontext dazu.

**Projektlandkarte:** Setzt du ein Repo auf „übernommen“, schreibt Instapro es nach `daten\landkarte_funde.json` (Format `{"quelle": "Instapro", "funde": [{"full_name", "beschreibung", "sprache", …}]}`). Die Datei wird bei jedem „übernommen“ und beim täglichen 12-Uhr-Lauf neu geschrieben und enthält alle übernommenen Repos. In die Landkarte kommt sie mit `.\aktualisieren.ps1 -Funde E:\Claude\Instapro\daten\landkarte_funde.json` im Landkarten-Ordner; der fertige Befehl steht unter Einstellungen → Projektlandkarte. Doppelte legt die Landkarte nicht an. Wahlweise setzt „übernommen“ zusätzlich einen GitHub-Stern. Für `extern.json` markierte Repos bekommen einen fertigen Befehl `landkarte.py --extern-neu …` zum Kopieren. Instapro schreibt nie selbst in die Landkarte.

**Lokal-Finder-Filter:** Zeitraum, Typ, höchstens N Posts pro Account, Reichweite, Stichworte und Ausschluss, Werbung, Entfernungsring, Person oder Unternehmen. Jeder Filter hat drei Stellungen:
- *aus*
- *vorher*: wirkt schon beim Suchen und spart Anfragen
- *nachher*: alles wird gespeichert, nur die Anzeige filtert

„Person oder Unternehmen“ braucht eine Profilabfrage pro Account und läuft deshalb zuletzt.

## Sicherheit und Datenschutz

- Alles Veränderliche liegt in `daten\`: Datenbank, Instagram-Session, Sicherungen und Einstellungen. Der Ordner steht in `.gitignore` und landet nie im öffentlichen Repo. Den Instapro-Ordner nicht in OneDrive legen. BitLocker für das Laufwerk wird empfohlen.
- GitHub-Token in der Windows-Anmeldeinformationsverwaltung, Bot-Token dort und als Secret im privaten Eingangs-Repo. Tokens und Cookies werden im Protokoll geschwärzt.
- Gefundene Repos, Skripte und Prompts werden **nie ausgeführt**, nur angezeigt.
- Die Claude-Auswertung schickt nur Titel, Beschreibung, Bild- und Tontext, Webtext und die Kommentare des Autors selbst an Claude, keine Namen anderer Kommentierender. Sie läuft nur auf Knopfdruck, außer „automatisch“ ist eingeschaltet.
- Der Bot nimmt nur Nachrichten aus deinem Chat an, alle anderen werden verworfen. Influencer-Daten gehen nie über Telegram, die Eingangs-Issues nennen beim Schließen nur Repo-Links.
- E-Mail-Adressen und Telefonnummern entfernt Instapro vor dem Speichern. Lokal-Daten ohne Status oder Notiz werden nach der eingestellten Frist gelöscht, dazu gibt es Löschknöpfe.
- Instapro sichert die Datenbank täglich nach `daten\sicherung\` und behält die letzten 7 Sicherungen.

## Ordner

```
instapro\          Programm (app.py Oberfläche, worker.py Warteschlange, module\ die drei Teile)
eingang-action\    Telegram → Issues, Ersatzweg (Vorlage; der Assistent legt sie im Eingangs-Repo an)
tests\             Prüfungen ohne Netz
daten\             deine Daten (nicht im Repo)
werkzeuge\         uv, Python, Browser, Modelle (nicht im Repo)
```

## Entwickeln

```
.venv\Scripts\python -m pip install pytest
.venv\Scripts\python -m pytest -q
```

Die CI (`.github/workflows/ci.yml`) führt dieselben Prüfungen unter Windows und Ubuntu aus und sucht mit Gitleaks in der ganzen Historie nach Geheimnissen. Dependabot schlägt einmal im Monat gebündelte Updates vor.
