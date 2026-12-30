"""Oberfläche (Streamlit, nur auf diesem PC unter http://127.0.0.1:8517)."""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

from instapro import db, einstellungen, export, geheim, links, pacing, worker  # noqa: E402
from instapro.module import auswerten, lokal, merken, vorschlaege  # noqa: E402
from instapro.quellen import ig_browser  # noqa: E402
from instapro.module.speicher import FUNDORT_NAMEN, REPO_STATUS  # noqa: E402

st.set_page_config(page_title="Instapro", page_icon="🔎", layout="wide")

INHALT_STATUS = ["neu", "gelesen", "wichtig", "erledigt"]
ACCOUNT_STATUS = ["neu", "interessant", "kontaktiert", "uninteressant"]
STUFEN = {1: "1 sicher (Link)", 2: "2 wahrscheinlich", 3: "3 prüfen", 4: "4 unsicher"}


@st.cache_resource
def hintergrund() -> worker.Worker:
    w = worker.Worker()
    w.start()
    return w


W = hintergrund()
cfg = einstellungen.lade()


def speichern(neu: dict) -> None:
    einstellungen.speichere(neu)
    st.toast("Gespeichert")


def tabelle_schluessel(name: str, zeilen: list[str]) -> str:
    """Neuer Schlüssel, sobald andere Zeilen zu sehen sind.

    Streamlit merkt sich Änderungen in einer Tabelle nach Zeilennummer. Mit festem Schlüssel rutschen sie nach einem
    Filterwechsel oder neuen Funden auf ein anderes Repo, und „übernommen“ setzt den Stern beim falschen.
    """
    return f"{name}_{hashlib.sha1(chr(10).join(zeilen).encode()).hexdigest()[:12]}"


def zeit(iso: str | None) -> str:
    if not iso:
        return "–"
    try:
        return pd.Timestamp(iso).tz_convert("Europe/Berlin").strftime("%d.%m. %H:%M")
    except Exception:  # noqa: BLE001
        return iso


# ------------------------------------------------------------- Kopfzeile ----

with st.sidebar:
    st.title("🔎 Instapro")
    # Die Knöpfe stehen über allem, was kommt und geht. Sonst verschiebt eine neue Statuszeile sie beim
    # Aktualisieren, und der nächste Klick an derselben Stelle trifft „Anhalten“.
    if st.button("🔄 Aktualisieren"):
        st.rerun()
    if W.pause.is_set():
        if st.button("▶ Fortsetzen"):
            W.pause.clear()
            worker.anhalten(False)
            st.rerun()
    elif st.button("⏸ Anhalten"):
        W.pause_grund = ""
        W.pause.set()
        worker.anhalten(True)          # greift sofort, auch mitten in einer laufenden Suche
        st.rerun()
    name = cfg["instagram"]["account"]
    session_da = bool(name) and (einstellungen.DATEN / "session" / f"{name}.json").exists()
    ohne_konto = ig_browser.aktiv()
    st.markdown("**Instagram:** ohne Konto, im Hintergrund" if ohne_konto else
                f"**Instagram:** {'@' + name if session_da else 'nicht angemeldet'}")
    if ohne_konto:
        st.caption(f"Heute gelesen: {ig_browser.heute()} von {cfg['instagram']['browser_max_pro_tag']} Beiträgen")
        if ig_bis := ig_browser.gesperrt_bis():
            st.info(f"Instagram-Beiträge machen weiter ab {zeit(ig_bis.isoformat())}.")
    bis = pacing.gesperrt_bis()
    if bis:
        st.warning(f"Instagram pausiert bis {zeit(bis.isoformat())} (Drosselung). Andere Aufträge laufen weiter.")
    s = worker.status()["auftraege"]
    st.markdown(f"**Warteschlange:** {s.get('wartend', 0)} wartend · {s.get('laeuft', 0)} läuft · "
                f"{s.get('fehler', 0)} Fehler")
    if not ohne_konto and not session_da and s.get("wartend", 0):
        st.info("Instagram-Links warten, bis du unter Einstellungen angemeldet bist.")
    if W.aktuell:
        st.caption(f"Arbeitet an: {W.aktuell['eingabe'][:60]}")
    if W.pause.is_set():
        st.error(f"Von selbst angehalten: {W.pause_grund}" if W.pause_grund else
                 "Angehalten. Laufende Suchen machen beim Fortsetzen an derselben Stelle weiter.")

reiter = st.tabs(["Übersicht", "Links einfügen", "Repos", "Gemerkt", "Lokal-Finder", "Accounts", "Einstellungen"])

# ------------------------------------------------------------- Übersicht ----

with reiter[0]:
    c = st.columns(5)
    c[0].metric("Repos neu", db.eins("SELECT COUNT(*) n FROM repos WHERE status='neu' AND existiert=1")["n"])
    c[1].metric("Repos gesamt", db.eins("SELECT COUNT(*) n FROM repos WHERE existiert=1")["n"])
    c[2].metric("Gemerkt", db.eins("SELECT COUNT(*) n FROM inhalte")["n"])
    c[3].metric("Lokale Accounts", db.eins("SELECT COUNT(*) n FROM lokal_accounts")["n"])
    c[4].metric("Aufträge offen", s.get("wartend", 0) + s.get("laeuft", 0))
    st.caption(f"Eingang zuletzt abgerufen: {zeit(db.meta_hole('eingang_zuletzt'))} · "
               f"Beobachtete Accounts zuletzt: {zeit(db.meta_hole('beobachtet_zuletzt'))}")
    from instapro import telegram_direkt as _tgd
    _az = _tgd.letzter_zustand()
    if _az and not _az.get("ok"):
        st.warning(_az["meldung"] + (" Macht nichts: „Eingang jetzt abrufen“ holt die Links direkt vom Bot."
                                     if _tgd.aktiv() else
                                     " Damit nichts verloren geht, unter Einstellungen › Telegram den "
                                     "Ausweichweg einrichten (Telegram hebt Nachrichten nur 24 Stunden auf)."))
        if _az.get("abrechnung"):
            st.link_button("GitHub-Abrechnung öffnen", _tgd.BILLING_URL)
    if (cfg["eingang"]["repo"] or _tgd.aktiv()) and st.button("Eingang jetzt abrufen"):
        try:
            with st.spinner("Hole Links aus dem Eingang …"):
                n_neu = worker.eingang_abholen()
            st.success(f"{n_neu} neue Links")
        except Exception as e:  # noqa: BLE001
            st.error(str(e))
    if cfg["eingang"]["repo"] or _tgd.aktiv():
        st.caption("Instapro holt geteilte Links nur mit diesem Knopf. Telegram hebt sie 24 Stunden auf, "
                   "danach sind sie weg.")
    st.subheader("Neueste Repos")
    neueste = db.abfrage("SELECT anzeige, url, beschreibung, sterne, erstmals FROM repos WHERE existiert=1 "
                         "ORDER BY erstmals DESC LIMIT 10")
    if neueste:
        st.dataframe(pd.DataFrame(neueste), hide_index=True, width="stretch",
                     column_config={"url": st.column_config.LinkColumn("Link")})
    else:
        st.info("Noch keine Repos. Füge unter „Links einfügen“ Links ein oder teile sie am Handy mit deinem Bot.")
    with st.expander("Protokoll"):
        protokoll = db.abfrage("SELECT zeit, stufe, text FROM protokoll ORDER BY id DESC LIMIT 200")
        if protokoll:
            st.dataframe(pd.DataFrame(protokoll), hide_index=True, width="stretch")
        else:
            st.caption("Noch keine Einträge.")

# --------------------------------------------------------- Links einfügen ----

with reiter[1]:
    st.write("Post-, Reel-, Video- oder Account-Links (Instagram, TikTok, YouTube), GitHub-Links oder beliebige "
             "Webseiten. Ein Link pro Zeile oder einfach ganzer Text; `@name` steht für einen Instagram-Account.")
    text = st.text_area("Links", height=160, placeholder="https://www.instagram.com/gittrend.io/\n"
                                                         "https://www.instagram.com/reel/…")
    datei = st.file_uploader("oder Textdatei", type=["txt", "csv", "md"])
    beobachten = st.checkbox("Accounts merken (neue Posts später im Reiter „Accounts“ per Knopf prüfen)", value=True)
    if st.button("Einreihen", type="primary"):
        inhalt = text + "\n" + (datei.read().decode("utf-8", "replace") if datei else "")
        n = worker.links_einreihen(inhalt)
        if not beobachten:
            for u in links.eingaben_aus_text(inhalt):
                z = links.erkenne(u)
                if z and z.art == "account":
                    db.ausfuehren("INSERT OR IGNORE INTO beobachtet (plattform, name, aktiv) VALUES (?, ?, 0)",
                                  (z.plattform, z.kennung))
        if n:
            st.success(f"{n} Aufträge angelegt")
        elif links.eingaben_aus_text(inhalt):
            st.info("Nichts Neues: Diese Links stehen schon in der Warteschlange.")
        else:
            st.warning("Kein Link und kein @name gefunden. Links brauchen https:// am Anfang.")

    st.subheader("Warteschlange")
    auftr = db.abfrage("SELECT id, art, eingabe, quelle, status, versuche, fehler, ergebnis, aktualisiert "
                       "FROM auftraege ORDER BY CASE status WHEN 'laeuft' THEN 0 WHEN 'wartend' THEN 1 "
                       "WHEN 'fehler' THEN 2 ELSE 3 END, aktualisiert DESC LIMIT 300")
    if auftr:
        df = pd.DataFrame(auftr)
        df["aktualisiert"] = df["aktualisiert"].map(zeit)
        st.dataframe(df, hide_index=True, width="stretch",
                     column_config={"eingabe": st.column_config.LinkColumn("Eingabe")})
    else:
        st.caption("Die Warteschlange ist leer.")
    k = st.columns(3)
    if k[0].button("Fehlgeschlagene erneut versuchen"):
        db.ausfuehren("UPDATE auftraege SET status='wartend', versuche=0 WHERE status='fehler'")
        st.rerun()
    if k[1].button("Erledigte ausblenden"):
        db.ausfuehren("DELETE FROM auftraege WHERE status='fertig' AND issue_nr IS NULL")
        st.rerun()
    if (n_unv := worker.unvollstaendige()) and st.button(
            f"{n_unv} ohne Anmeldung gelesene Beiträge nachholen",
            help="Von diesen Beiträgen kennt Instapro nur die Beschreibung. Beim Nachholen liest es auch Bilder, "
                 "Video, Ton und Kommentare, mit den üblichen Pausen."):
        worker.unvollstaendige_nachholen()
        st.rerun()
    loesch = k[2].number_input("Auftrag Nr. löschen", min_value=0, step=1, value=0)
    if loesch and k[2].button("Löschen"):
        db.ausfuehren("DELETE FROM auftraege WHERE id = ? AND status != 'laeuft'", (int(loesch),))
        st.rerun()

# ------------------------------------------------------------------ Repos ----

with reiter[2]:
    from instapro import landkarte
    f = st.columns([2, 2, 2, 2, 2])
    such = f[0].text_input("Suche", key="repo_such")
    stati = f[1].multiselect("Stand", list(REPO_STATUS), default=["neu", "geprueft"],
                             format_func=REPO_STATUS.get)
    max_stufe = f[2].select_slider("Höchstens Stufe", options=[1, 2, 3, 4], value=3, format_func=STUFEN.get)
    account = f[3].text_input("Nur von Account")
    projekte = sorted({p.strip() for r in db.abfrage("SELECT DISTINCT projekt FROM repos WHERE projekt IS NOT NULL")
                       for p in r["projekt"].split(",") if p.strip()}, key=str.lower)
    OHNE = "(ohne Projekt)"
    nur_projekt = f[4].multiselect("Projekt", [OHNE, *projekte], placeholder="alle")
    zeilen = db.abfrage(
        "SELECT r.*, MIN(f.stufe) AS stufe, GROUP_CONCAT(DISTINCT f.fundort) AS fundorte, "
        "GROUP_CONCAT(DISTINCT f.autor) AS accounts, COUNT(DISTINCT f.inhalt_url) AS beitraege "
        "FROM repos r JOIN fundstellen f ON f.repo = r.full_name WHERE r.existiert IS NOT 0 "
        "GROUP BY r.full_name ORDER BY r.erstmals DESC")
    with st.spinner("Gleiche mit der Projektlandkarte ab …"):
        bestand = landkarte.bestand() if zeilen else {}
    if zeilen and landkarte.fehler():
        st.caption(f"Die Spalte „landkarte“ ist gerade leer, der Abgleich ging nicht: {landkarte.fehler()}")
    for m in st.session_state.pop("repo_meldungen", []):
        st.warning(m)
    gefiltert = []
    for r in zeilen:
        if stati and r["status"] not in stati or r["stufe"] > max_stufe:
            continue
        if account and account.lower().lstrip("@") not in (r["accounts"] or "").lower():
            continue
        if such and such.lower() not in f"{r['full_name']} {r['beschreibung']} {r['topics']}".lower():
            continue
        if nur_projekt and not {p.strip() for p in (r["projekt"] or OHNE).split(",")} & set(nur_projekt):
            continue
        gefiltert.append({
            "wählen": False, "repo": r["url"] or f"https://github.com/{r['full_name']}",
            "stand": r["status"], "projekt": r["projekt"] or "",
            "beschreibung": r["beschreibung"], "sterne": r["sterne"], "sprache": r["sprache"],
            "lizenz": r["lizenz"], "push": (r["letzter_push"] or "")[:10],
            "stufe": STUFEN.get(r["stufe"]), "fundorte": ", ".join(FUNDORT_NAMEN.get(x, x)
                                                                   for x in (r["fundorte"] or "").split(",")),
            "accounts": r["accounts"], "landkarte": bestand.get(r["full_name"], ""),
            "extern": bool(r["fuer_extern"]), "_name": r["full_name"],
            "archiviert": "ja" if r["archiviert"] else "",
        })
    st.caption(f"{len(gefiltert)} von {len(zeilen)} Repos. Stufe 3 und 4 bitte prüfen (aus Bild-/Tontext). "
               "„übernommen“ schreibt das Repo in daten\\landkarte_funde.json; die Projektlandkarte übernimmt die Datei "
               "mit aktualisieren.ps1 -Funde (Befehl unter Einstellungen → Projektlandkarte).")
    if not zeilen:
        st.info("Noch keine Repos. Sie erscheinen hier, sobald ein Beitrag gelesen oder ausgewertet ist.")
    elif not gefiltert:
        st.info("Kein Repo passt zu den Filtern. Stand, Stufe, Suche, Account oder Projekt oben lockern.")
    if gefiltert:
        df = pd.DataFrame(gefiltert)
        bearbeitet = st.data_editor(
            df.drop(columns=["_name"]), hide_index=True, width="stretch",
            key=tabelle_schluessel("repos", [g["_name"] for g in gefiltert]),
            disabled=[c for c in df.columns if c not in {"wählen", "stand", "projekt", "extern"}],
            column_config={
                "repo": st.column_config.LinkColumn("Repo", display_text=r"https://github\.com/(.*)"),
                "stand": st.column_config.SelectboxColumn("Stand", options=list(REPO_STATUS), required=True,
                                                          format_func=lambda x: REPO_STATUS.get(x, x)),
                "projekt": st.column_config.TextColumn("Projekt", help="Wofür? Mehrere mit Komma trennen."),
                "extern": st.column_config.CheckboxColumn("für extern.json"),
                "sterne": st.column_config.NumberColumn("★"),
            })
        k = st.columns(4)
        if k[0].button("Änderungen speichern", type="primary"):
            meldungen = []
            for (_, alt), (_, neu_) in zip(df.iterrows(), bearbeitet.iterrows()):
                if alt["projekt"] != (neu_["projekt"] or ""):
                    db.ausfuehren("UPDATE repos SET projekt=? WHERE full_name=?",
                                  ((neu_["projekt"] or "").strip() or None, alt["_name"]))
                if alt["stand"] != neu_["stand"]:
                    if neu_["stand"] == "uebernommen":
                        if m := merken.uebernehmen(alt["_name"]):
                            meldungen.append(m)
                    else:
                        db.ausfuehren("UPDATE repos SET status=? WHERE full_name=?", (neu_["stand"], alt["_name"]))
                if alt["extern"] != neu_["extern"]:
                    db.ausfuehren("UPDATE repos SET fuer_extern=? WHERE full_name=?",
                                  (int(neu_["extern"]), alt["_name"]))
            export.landkarte_datei()
            st.session_state["repo_meldungen"] = meldungen
            st.rerun()
        gewaehlt = [df.iloc[i]["_name"] for i, v in enumerate(bearbeitet["wählen"]) if v]
        if k[1].button(f"⭐ Stern setzen ({len(gewaehlt)})", disabled=not gewaehlt):
            from instapro.quellen import github
            balken = st.progress(0.0)
            for nr, n in enumerate(gewaehlt):
                balken.progress(nr / len(gewaehlt), text=f"{nr + 1}/{len(gewaehlt)} {n}")
                try:
                    github.stern(n)
                except Exception as e:  # noqa: BLE001
                    st.error(f"{nr} von {len(gewaehlt)} Sternen gesetzt, dann bei {n} abgebrochen: {e}")
                    break
            else:
                st.success(f"{len(gewaehlt)} Sterne gesetzt")
            balken.empty()
        if k[2].button(f"Als geprüft markieren ({len(gewaehlt)})", disabled=not gewaehlt):
            for n in gewaehlt:
                db.ausfuehren("UPDATE repos SET status='geprueft' WHERE full_name=? AND status='neu'", (n,))
            st.rerun()
        k[3].download_button("CSV", export.csv_text([{k2: v for k2, v in g.items() if not k2.startswith("_")}
                                                     for g in gefiltert]), "repos.csv", "text/csv")
        detail = st.selectbox("Fundstellen zu", [""] + [g["_name"] for g in gefiltert])
        if detail:
            fs = db.abfrage("SELECT inhalt_url, plattform, autor, fundort, stufe, zeit_s, textauszug FROM fundstellen "
                            "WHERE repo = ? ORDER BY stufe", (detail,))
            for x in fs:
                x["fundort"] = FUNDORT_NAMEN.get(x["fundort"], x["fundort"])
                x["zeit_s"] = f"{x['zeit_s']:.0f} s" if x["zeit_s"] is not None else ""
            st.dataframe(pd.DataFrame(fs), hide_index=True, width="stretch",
                         column_config={"inhalt_url": st.column_config.LinkColumn("Beitrag")})
    unbekannt = vorschlaege.liste()
    if unbekannt:
        with st.expander(f"Nicht gefundene Namen ({len(unbekannt)})"):
            st.caption("Diese Namen gibt es bei GitHub nicht: verlesen, gelöscht oder privat. Instapro sucht ähnliche "
                       "Namen, ersetzt aber nichts von selbst. Bitte am Beitrag prüfen.")
            ungesucht = sum(1 for u in unbekannt if u["vorschlaege"] is None)
            if ungesucht and st.button(f"Ähnliche Namen jetzt suchen ({min(ungesucht, 20)})"):
                balken = st.progress(0.0)
                n = vorschlaege.suchen(20, lambda k, g, x: balken.progress(k / g, text=f"{k + 1}/{g} {x}"))
                balken.empty()
                if n:
                    st.rerun()
                st.error("Die GitHub-Suche antwortet gerade nicht. Später noch einmal versuchen.")
            for u in unbekannt[:50]:
                c = st.columns([3, 4, 1, 1], vertical_alignment="center")
                c[0].markdown(f"**{u['full_name']}**  \n[{FUNDORT_NAMEN.get(u['fundort'], u['fundort'])}]({u['inhalt_url']})")
                moeglich = {v["full_name"]: v for v in u["vorschlaege"] or []}
                if moeglich:
                    wahl = c[1].selectbox(
                        "Vielleicht gemeint", list(moeglich), key=f"vw_{u['full_name']}", label_visibility="collapsed",
                        format_func=lambda x, m=moeglich: f"{x} · ★ {m[x]['sterne']} · {m[x]['beschreibung'][:60]}")
                    if c[2].button("Das ist es", key=f"va_{u['full_name']}"):
                        try:
                            vorschlaege.annehmen(u["full_name"], wahl)
                            st.rerun()
                        except Exception as e:  # noqa: BLE001
                            st.error(f"Nicht übernommen: {e}")
                else:
                    c[1].caption("noch nicht gesucht" if u["vorschlaege"] is None else "nichts Ähnliches gefunden")
                if c[3].button("Verwerfen", key=f"vx_{u['full_name']}"):
                    db.ausfuehren("UPDATE repos SET status='verworfen' WHERE full_name=?", (u["full_name"],))
                    st.rerun()
            if len(unbekannt) > 50:
                st.caption(f"{len(unbekannt) - 50} weitere erscheinen, sobald die oberen erledigt sind.")
    with st.expander("Für extern.json markiert"):
        befehle = export.extern_befehle()
        st.code(befehle or "(nichts markiert)", language="powershell")

# ---------------------------------------------------------------- Gemerkt ----

with reiter[3]:
    T = auswerten.nur_text                 # Text aus Beiträgen nie als Markdown mit Bildern oder Links deuten

    def _nuetzliches(i: dict) -> None:
        """Was in einem Inhalt nützlich ist: Claude-Auswertung, sonst die Regel-Funde."""
        ki = auswerten.gespeichert(i["id"])
        if ki:
            alt = ki["_stand"] < i["aktualisiert"]
            st.markdown(f"**Nützlich ({ki['wert']}):** {T(ki['zusammenfassung'])}" + (" *(Inhalt seitdem ergänzt)*" if alt else ""))
            for e in ki.get("nuetzlich", []):
                st.markdown(f"- **{T(e['name'])}** · {auswerten.ARTEN.get(e['art'], e['art'])}"
                            f"{'' if e['frei'] else ' · nicht frei'}  \n"
                            f"  Was: {T(e['zweck'])}  \n  Wozu: {T(e['nutzen'])}  \n"
                            f"  Einbinden: {T(e['einbinden'])}  \n  Wo: {T(e['wo'])}")
            if ki.get("koeder"):
                st.caption(f"Köder: {T(ki['koeder'])}")
            if ki.get("merken"):
                st.info(T(ki["merken"]))
        else:
            r = auswerten.regeln(i)
            teile = []
            if r["arten"]:
                teile.append("erwähnt " + ", ".join(auswerten.ARTEN[a] for a in r["arten"]))
            if r["repos"]:
                teile.append("Repos: " + ", ".join(r["repos"]))
            if r["dateien"]:
                teile.append("Dateien: " + ", ".join(r["dateien"]))
            if r["links"]:
                teile.append("Links: " + ", ".join(r["links"]))
            if r["koeder"]:
                teile.append(f"Köder: Kommentar „{r['koeder']['wort']}“"
                             + (" (Link laut Autor in der Bio)" if r["koeder"]["link_in_bio"] else ""))
            st.markdown("**Schnell gefunden:** " + ("; ".join(teile) if teile else "nichts"))
        if st.button("Mit Claude auswerten" if not ki else "Neu auswerten", key=f"aw{i['id']}"):
            with st.spinner("Claude liest den Beitrag …"):
                try:
                    auswerten.auswerten(i)
                    st.rerun()
                except auswerten.AuswertungsFehler as e:
                    st.error(str(e))

    ansicht = st.radio("Ansicht", ["Beiträge", "Nützliches gesammelt"], horizontal=True, label_visibility="collapsed")
    n_offen = len(auswerten.offen())
    c = st.columns([3, 2])
    if n_offen:
        c[0].caption(f"{n_offen} Inhalte noch nicht (oder nicht aktuell) mit Claude ausgewertet")
        if c[1].button(f"Alle {n_offen} mit Claude auswerten", disabled=not auswerten.ki_bereit(),
                       help=None if auswerten.ki_bereit() else "Claude Code oder Schlüssel unter Einstellungen einrichten"):
            balken = st.progress(0.0)
            n, fehler = auswerten.offene_auswerten(
                fortschritt=lambda k, g, i: balken.progress(k / max(g, 1), text=f"{k + 1}/{g} {i['url']}"))
            balken.empty()
            st.success(f"{n} ausgewertet")
            for fe in fehler:
                st.error(fe)

    if ansicht == "Nützliches gesammelt":
        samm = auswerten.sammlung()
        arten = st.multiselect("Arten", list(auswerten.ARTEN), default=list(auswerten.ARTEN),
                               format_func=auswerten.ARTEN.get)
        such = st.text_input("Filtern", key="samm_q").lower()
        gesamt = len(samm)
        samm = [e for e in samm if e["art"] in arten
                and (not such or such in json.dumps(e, ensure_ascii=False).lower())]
        st.caption(f"{len(samm)} Einträge aus allen gemerkten Inhalten. Ohne Claude-Auswertung stehen nur "
                   "Repos, Links und Dateinamen hier.")
        if not samm:
            st.info("Kein Eintrag passt zum Filter." if gesamt else "Noch nichts gesammelt.")
        st.download_button("Als Markdown speichern", auswerten.als_markdown(samm), "nuetzliches.md",
                           mime="text/markdown")
        for art, titel in auswerten.ARTEN.items():
            gruppe = [e for e in samm if e["art"] == art]
            if not gruppe:
                continue
            st.subheader(titel)
            for e in gruppe:
                with st.expander(f"{T(e['name'])}  ·  {len(e['quellen'])} Quelle(n)"
                                 f"{'' if e.get('frei', True) else ' · nicht frei'}"):
                    for f, t in (("zweck", "Was"), ("nutzen", "Wozu"), ("einbinden", "Einbinden"), ("wo", "Wo")):
                        if e.get(f):
                            st.markdown(f"**{t}:** {T(e[f])}")
                    st.markdown("Quellen: " + ", ".join(f"[{q['autor'] or 'Beitrag'}]({q['url']})"
                                                        for q in e["quellen"]))
    else:
        f = st.columns([3, 1, 1])
        q = f[0].text_input("Volltextsuche (Beschreibung, Text im Video, Gesprochenes, Webseiten, Notizen)")
        st_filter = f[1].selectbox("Status", ["alle"] + INHALT_STATUS)
        pf = f[2].selectbox("Plattform", ["alle", "instagram", "tiktok", "youtube", "github", "web"])
        treffer = merken.suche(q, status=None if st_filter == "alle" else st_filter,
                               plattform=None if pf == "alle" else pf)
        if not treffer:
            st.info("Nichts gefunden. Suchwort oder Filter ändern." if q or st_filter != "alle" or pf != "alle" else
                    "Noch nichts gemerkt. Jeder gelesene Link landet hier.")
        SEITE = 30                              # jeder Beitrag kostet Rechenzeit; 200 auf einmal machten jeden Klick zäh
        seite = 0
        if len(treffer) > SEITE:
            seiten = (len(treffer) - 1) // SEITE + 1
            seite = st.number_input(f"Seite (von {seiten})", 1, seiten, 1, key=f"seite_{q}_{st_filter}_{pf}") - 1
        st.caption(f"{len(treffer)} Treffer" + (" (die ersten 200, bitte enger suchen)" if len(treffer) >= 200 else ""))
        for i in treffer[seite * SEITE:(seite + 1) * SEITE]:
            titel = T(i["titel"] or (i["caption"] or "")[:80] or i["url"])
            with st.expander(f"{'⭐ ' if i['status'] == 'wichtig' else ''}{titel}  ·  {i['plattform']} · "
                             f"{i['autor'] or ''} · {zeit(i['erstellt'])}"):
                st.markdown(f"[{i['url']}]({i['url']})")
                if i.get("treffer"):
                    st.caption(T(i["treffer"]))
                _nuetzliches(i)
                c = st.columns([1, 3, 1])
                neu_status = c[0].selectbox("Status", INHALT_STATUS, key=f"st{i['id']}",
                                            index=INHALT_STATUS.index(i["status"]) if i["status"] in INHALT_STATUS else 0)
                notiz = c[1].text_area("Notiz", i["notiz"] or "", key=f"no{i['id']}", height=68)
                if c[2].button("Speichern", key=f"sp{i['id']}"):
                    merken.setze(i["id"], status=neu_status, notiz=notiz)
                    st.rerun()
                if c[2].button("Löschen", key=f"lo{i['id']}"):
                    db.ausfuehren("DELETE FROM inhalte WHERE id = ?", (i["id"],))
                    st.rerun()
                st.code(merken.volltext(i)[:20000], language=None, wrap_lines=True)

# ----------------------------------------------------------- Lokal-Finder ----

with reiter[4]:
    with st.form("lokal"):
        c = st.columns([3, 1, 3])
        ort = c[0].text_input("Ort", value=db.meta_hole("lokal_letzter_ort", "Heilbronn"))
        radius = c[1].selectbox("Umkreis (km)", [10, 20, 30, 40, 50, 60], index=1)
        auswahl = c[2].multiselect("Suchen nach", ["reels", "videos", "posts", "accounts"],
                                   default=["reels", "videos", "posts", "accounts"])
        st.caption("Jeder Filter: **aus**, **vorher** (wirkt schon beim Suchen, spart Anfragen) oder "
                   "**nachher** (alles wird gespeichert, nur die Anzeige filtert).")
        par = lokal.standard_parameter()
        fl = par["filter"]
        spalten = st.columns(4)
        for n, (schl, info) in enumerate(lokal.FILTER.items()):
            with spalten[n % 4]:
                fl[schl]["modus"] = st.radio(info["titel"], ["aus", "vorher", "nachher"], horizontal=True,
                                             key=f"fm_{schl}")
                if schl == "zeitraum":
                    fl[schl]["tage"] = st.selectbox("Tage", [7, 30, 90], index=1, key="f_tage")
                elif schl == "typ":
                    fl[schl]["typen"] = st.multiselect("Typen", ["reel", "video", "bild", "karussell"],
                                                       default=["reel", "video", "bild", "karussell"], key="f_typ")
                elif schl == "max_pro_account":
                    fl[schl]["n"] = st.number_input("N", 1, 50, 3, key="f_n")
                elif schl == "reichweite":
                    fl[schl]["min_likes"] = st.number_input("mind. Likes", 0, 100000, 0, key="f_l")
                    fl[schl]["min_aufrufe"] = st.number_input("mind. Aufrufe (Videos)", 0, 10000000, 0, key="f_a")
                elif schl == "stichworte":
                    fl[schl]["enthaelt"] = st.text_input("muss enthalten (Komma)", key="f_m").split(",")
                    fl[schl]["ohne"] = st.text_input("darf nicht enthalten (Komma)", key="f_o").split(",")
                elif schl == "werbung":
                    fl[schl]["zeigen"] = st.radio("Werbung zeigen", ["ohne", "nur"], horizontal=True, key="f_w", label_visibility="collapsed",
                                                  format_func={"ohne": "ohne Werbung", "nur": "nur Werbung"}.get)
                elif schl == "ring":
                    fl[schl]["von_km"], fl[schl]["bis_km"] = st.slider("km", 0, 60, (0, 60), key="f_r")
                elif schl == "person":
                    fl[schl]["art"] = st.radio("Art", ["person", "unternehmen"], horizontal=True, key="f_p", label_visibility="collapsed",
                                               format_func=str.capitalize)
                    st.caption("wirkt auf die geprüften Profile")
        from instapro.quellen import hiker as _hk
        _lc = einstellungen.lade()["lokal"]
        _q = lokal.quelle_waehlen(_lc)
        st.caption(f"Quelle: **instagrapi** mit dem Zweit-Account (höchstens {_lc['ig_max_anfragen']} Anfragen, "
                   "mit Pausen; eine Suche dauert deshalb eine Weile)" if _q is not None and _q is not _hk else
                   f"Quelle: **HikerAPI** (bezahlt, höchstens {_lc['hiker_max_anfragen']} Anfragen pro Suche)"
                   if _q is _hk else "Quelle: **Websuche und Kontosuche**. Für Posts nach Ort in den Einstellungen "
                   "instagrapi (Anmeldung nötig) oder HikerAPI wählen.")
        if st.form_submit_button("Suche starten", type="primary"):
            par.update(ort=ort, radius_km=radius, auswahl=auswahl or ["accounts"])
            try:
                from instapro import geo as _geo
                _o = _geo.ort_finden(ort)
                lid = worker.lokal_starten(par)
                db.meta_setze("lokal_letzter_ort", ort)
                db.meta_setze("lokal_lauf_anzeige", str(lid))
                st.success(f"Suche {lid} für **{_o['name']}**"
                           f"{' (' + _o['region'] + ')' if _o and _o.get('region') else ''} eingereiht. "
                           "Ergebnisse erscheinen unten nach und nach. Falscher Ort? Genauer eingeben, z. B. "
                           "„Heilbronn, Baden-Württemberg“.")
            except Exception as e:  # noqa: BLE001
                st.error(str(e))

    laeufe = db.abfrage("SELECT * FROM lokal_laeufe ORDER BY id DESC LIMIT 30")
    if laeufe:
        namen = {l["id"]: f"#{l['id']} {l['ort']} {l['radius_km']} km · {zeit(l['erstellt'])}"
                         f"{'' if l['fertig'] else ' (läuft)'}" for l in laeufe}
        vorwahl = int(db.meta_hole("lokal_lauf_anzeige", str(laeufe[0]["id"])) or laeufe[0]["id"])
        ids = list(namen)
        lid = st.selectbox("Letzte Suchen", ids, index=ids.index(vorwahl) if vorwahl in ids else 0,
                           format_func=namen.get)
        lauf = next(l for l in laeufe if l["id"] == lid)
        if not lauf["fertig"] and st.button("⏹ Diese Suche abbrechen", help="Gefundenes bleibt gespeichert."):
            worker.lokal_abbrechen(lid)
            st.rerun()
        par = json.loads(lauf["parameter"])
        alle_zeigen = st.toggle("Auch Ausgefilterte zeigen", value=False)
        nur_ortsbezug = st.toggle("Nur Accounts mit Ort aus dem Umkreis in Name oder Bio", value=True)
        posts = db.abfrage("SELECT p.* FROM lokal_treffer t JOIN lokal_posts p ON p.shortcode = t.shortcode "
                           "WHERE t.lauf_id = ? ORDER BY p.entfernung_km, p.datum DESC", (lid,))
        treffer = db.abfrage("SELECT t.*, a.follower, a.business, a.kategorie, a.bio, a.status, a.notiz, "
                             "a.zuerst_gesehen, a.profil_url, a.profil_geladen FROM lokal_konto_treffer t "
                             "JOIN lokal_accounts a ON a.username = t.username WHERE t.lauf_id = ? "
                             "ORDER BY t.ortsbezug IS NULL, t.km, a.follower DESC", (lid,))
        konten = {t["username"]: t for t in treffer}
        sicht = [p for p in posts if alle_zeigen or lokal.sichtbar(p, par, konten.get(p["username"]))]
        konten_sicht = [t for t in treffer if alle_zeigen or (
            (t["ortsbezug"] or not nur_ortsbezug) and not lokal.konto_verletzt(t, par["filter"], "nachher")
            and not lokal.konto_verletzt(t, par["filter"], "vorher"))]
        gemeinden = json.loads(lauf["gemeinden"])
        st.caption(f"{len(gemeinden)} Gemeinden · {len(treffer)} Accounts gefunden, "
                   f"{sum(1 for t in treffer if t['ortsbezug'])} mit Ortsbezug, {len(konten_sicht)} angezeigt · "
                   f"{len(posts)} Posts · 🆕 = seit dem letzten Mal neu")
        if "accounts" in par["auswahl"]:
            st.subheader("Accounts")
            akk = [{
                "neu": "🆕" if (t["zuerst_gesehen"] or "") >= lauf["erstellt"] else "",
                "account": t["profil_url"] or f"https://www.instagram.com/{t['username']}/",
                "ortsbezug": t["ortsbezug"] or "", "gemeinde": t["gemeinde"], "km": round(t["km"] or 0, 1),
                "follower": t["follower"],
                "art": "" if t["business"] is None else ("Unternehmen" if t["business"] else "Person"),
                "kategorie": t["kategorie"] or "", "privat": "ja" if t["privat"] else "",
                "gefunden über": (t["quelle"] or "").replace("kontosuche", "Instagram-Suche").replace("web", "Websuche"),
                "bio": (t["bio"] or "")[:160], "status": t["status"] or "neu", "notiz": t["notiz"] or "",
                "_name": t["username"]} for t in konten_sicht]
            if akk:
                df = pd.DataFrame(akk)
                bearb = st.data_editor(
                    df.drop(columns=["_name"]), hide_index=True, width="stretch",
                    key=tabelle_schluessel(f"akk{lid}", [a["_name"] for a in akk]),
                    disabled=[c for c in df.columns if c not in {"status", "notiz"}],
                    column_config={"account": st.column_config.LinkColumn("Account",
                                                                          display_text=r"instagram\.com/([^/]+)"),
                                   "status": st.column_config.SelectboxColumn("Status", options=ACCOUNT_STATUS)})
                k = st.columns(3)
                if k[0].button("Status und Notizen speichern"):
                    for (_, alt), (_, neu_) in zip(df.iterrows(), bearb.iterrows()):
                        if alt["status"] != neu_["status"] or alt["notiz"] != neu_["notiz"]:
                            lokal.setze_account(alt["_name"], status=neu_["status"], notiz=neu_["notiz"] or None)
                    st.rerun()
                k[1].download_button("Accounts als CSV", export.csv_text(
                    [{k2: v for k2, v in r.items() if not k2.startswith("_")} for r in akk]),
                    f"accounts-{lauf['ort']}.csv", "text/csv")
            elif treffer:
                st.info("Alle gefundenen Accounts sind ausgeblendet. Schalte oben „Nur Accounts mit Ort …“ aus.")
        typen = [a for a in par["auswahl"] if a in lokal.AUSWAHL]
        if typen:
            st.subheader("Posts, Reels und Videos")
            df = pd.DataFrame([{
                "neu": "🆕" if p["lauf_id"] == lid else "", "beitrag": p["url"], "typ": p["typ"],
                "account": p["username"], "datum": (p["datum"] or "")[:10], "likes": p["likes"],
                "aufrufe": p["aufrufe"], "km": p["entfernung_km"], "bezug": p["entfernung_bezug"],
                "gemeinde": p["gemeinde"], "ort": p["ort_name"], "werbung": "ja" if p["werbung"] else "",
                "gefiltert": p["gefiltert"] or "", "text": (p["caption"] or "")[:200]} for p in sicht])
            if not df.empty:
                st.dataframe(df, hide_index=True, width="stretch",
                             column_config={"beitrag": st.column_config.LinkColumn("Beitrag")})
                st.download_button("Posts als CSV", export.csv_text(df.to_dict("records")),
                                   f"posts-{lauf['ort']}.csv", "text/csv")

# --------------------------------------------------------------- Accounts ----

with reiter[5]:
    st.write("Beobachtete Accounts prüft Instapro nur, wenn du „Alle aktiven jetzt prüfen“ klickst. Beim ersten Mal "
             "liest Instapro das ganze Archiv, in Etappen (Einstellung „Posts pro Lauf“), und macht beim nächsten Mal dort weiter.")
    b = db.abfrage("SELECT * FROM beobachtet ORDER BY plattform, name")
    if b:
        df = pd.DataFrame([{"aktiv": bool(x["aktiv"]), "plattform": x["plattform"], "name": x["name"],
                            "archiv": "vollständig" if x["archiv_fertig"] else "in Arbeit",
                            "zuletzt": zeit(x["zuletzt_gelaufen"]), "_id": x["id"]} for x in b])
        bearb = st.data_editor(df.drop(columns=["_id"]), hide_index=True, width="stretch",
                               disabled=["plattform", "name", "archiv", "zuletzt"], key="beob")
        if st.button("Speichern", key="beob_sp"):
            for (_, alt), (_, neu_) in zip(df.iterrows(), bearb.iterrows()):
                if alt["aktiv"] != neu_["aktiv"]:
                    db.ausfuehren("UPDATE beobachtet SET aktiv=? WHERE id=?", (int(neu_["aktiv"]), int(alt["_id"])))
            st.rerun()
        if st.button("Alle aktiven jetzt prüfen"):
            st.success(f"{worker.beobachtete_einreihen()} Aufträge angelegt")
    else:
        st.info("Noch keine. Account-Links unter „Links einfügen“ eintragen.")

# ----------------------------------------------------------- Einstellungen ----

with reiter[6]:
    neu_cfg = json.loads(json.dumps(cfg))
    st.subheader("Instagram: Beiträge lesen")
    wege = {"browser": "Ohne Konto im Hintergrund (nur einzelne Beiträge)",
            "konto": "Mit dem Zweit-Account (auch ganze Accounts, Sperrrisiko)"}
    neu_cfg["instagram"]["weg"] = st.radio("Weg", list(wege), index=list(wege).index(cfg["instagram"]["weg"]),
                                           format_func=wege.get, label_visibility="collapsed")
    st.caption("Ohne Konto öffnet Instapro jeden Link unsichtbar und stumm im Browser und liest Beschreibung, Bilder, "
               "Video und Ton. Verlangt Instagram eine Anmeldung, pausiert es 24 Stunden. Ganze Accounts und "
               "Lokal-Suchen über Instagram bleiben dabei liegen.")
    neu_cfg["instagram"]["browser_max_pro_tag"] = st.number_input(
        "Ohne Konto höchstens so viele Beiträge am Tag", 1, 50, int(cfg["instagram"]["browser_max_pro_tag"]))

    st.subheader("1. Instagram (Zweit-Account)")
    st.write("Anmeldung im Browserfenster. Instapro speichert nur die Session, nie das Passwort. "
             "Bitte nie den Hauptaccount verwenden.")
    st.write("Am einfachsten: In Firefox mit dem Zweit-Account bei Instagram anmelden und hier „Aus Firefox "
             "übernehmen“ klicken. Instapro prüft, dass es der eingetragene Account ist.")
    c = st.columns([2, 1, 1, 1, 1])
    ig = c[0].text_input("Benutzername des Zweit-Accounts", cfg["instagram"]["account"])
    if c[1].button("Aus Firefox übernehmen", type="primary"):
        from instapro.login import aus_firefox
        with st.spinner("Lese Anmeldung aus Firefox …"):
            try:
                st.success(f"Angemeldet als @{aus_firefox(ig)}")
                W.pause.clear()
            except Exception as e:  # noqa: BLE001
                st.error(str(e))
    if c[2].button("Im Browserfenster anmelden"):
        from instapro.login import anmelden
        with st.spinner("Browserfenster ist offen. Bitte dort anmelden (höchstens 10 Minuten). Fragt Instagram "
                        "nach einer Bestätigung, danach im Fenster die Seite neu laden …"):
            try:
                st.success(f"Angemeldet als @{anmelden(ig)}")
                W.pause.clear()
            except Exception as e:  # noqa: BLE001
                st.error(str(e))
    if c[3].button("Abmelden"):
        from instapro.quellen import instagram as ig_q
        ig_q.abmelden(cfg["instagram"]["account"])
        st.rerun()
    if pacing.gesperrt_bis() and c[4].button("Pause aufheben"):
        pacing.entsperre()
        st.rerun()

    st.subheader("2. GitHub")
    st.write("Fein-granulares Token (github.com → Settings → Developer settings → Fine-grained tokens). "
             "Repository-Zugriff: `instatool-eingang` (Contents, Issues, Secrets, Workflows, Actions: "
             "Lesen und Schreiben) und `Projektlandkarte` (Contents: Lesen). Konto-Rechte: Starring (Lesen und "
             "Schreiben). Wird in der Windows-Anmeldeinformationsverwaltung gespeichert.")
    c = st.columns([3, 1])
    tok = c[0].text_input("GitHub-Token", type="password",
                          placeholder="gespeichert" if geheim.hole("github_token") else "github_pat_…")
    if c[1].button("Speichern und prüfen"):
        from instapro.quellen import github
        if tok:
            geheim.setze("github_token", tok.strip())
        try:
            st.success(f"Token gehört zu {github.token_pruefen()}")
        except Exception as e:  # noqa: BLE001
            st.error(str(e))

    st.subheader("Lokal-Finder: Quelle")
    quellen = {"instagrapi": "instagrapi mit dem Zweit-Account (kostenlos, mit Pausen, Sperrrisiko für den Zweit-Account)",
               "hikerapi": "HikerAPI (bezahlt, Zweit-Account bleibt unberührt)",
               "web": "Nur Websuche und Kontosuche (keine Posts nach Ort)"}
    neu_cfg["lokal"]["quelle"] = st.radio("Quelle für Orte und Hashtags", list(quellen),
                                          index=list(quellen).index(cfg["lokal"].get("quelle", "instagrapi")),
                                          format_func=quellen.get)
    neu_cfg["lokal"]["ig_max_anfragen"] = st.number_input(
        "Höchstens so viele Instagram-Anfragen pro Suche (instagrapi)", 20, 2000,
        int(cfg["lokal"]["ig_max_anfragen"]), step=10)

    st.subheader("HikerAPI für den Lokal-Finder (optional, bezahlt)")
    st.write("Instagram gibt Posts nach Ort oder Hashtag nicht mehr an normale Anmeldungen heraus. Mit einem "
             "Schlüssel von hikerapi.com holt der Lokal-Finder sie dort (etwa 0,60 bis 1 $ pro 1000 Anfragen, "
             "Guthaben vorab aufladen). Dein Zweit-Account wird dabei nicht benutzt. Es gehen nur Gemeinden, "
             "Koordinaten, Orts-IDs und Benutzernamen an den Dienst. Ohne Schlüssel sucht der Lokal-Finder über "
             "Websuche und Kontosuche.")
    from instapro.quellen import hiker
    c = st.columns([3, 1, 1])
    hk = c[0].text_input("HikerAPI-Schlüssel", type="password",
                         placeholder="gespeichert" if hiker.aktiv() else "Access Key von hikerapi.com")
    if c[1].button("Schlüssel speichern"):
        geheim.setze(hiker.SCHLUESSEL, hk.strip())
        st.success("Gespeichert." if hk.strip() else "Schlüssel entfernt.")
    c[2].metric("Anfragen bisher", hiker.anfragen_gesamt())
    neu_cfg["lokal"]["hiker_max_anfragen"] = st.number_input(
        "Höchstens so viele HikerAPI-Anfragen pro Suche", 20, 5000, int(cfg["lokal"]["hiker_max_anfragen"]), step=50)

    st.subheader("3. Telegram-Eingang (Handy → PC)")
    st.write("Einmalig: In Telegram bei @BotFather `/newbot` anlegen, Token kopieren. Auf GitHub ein **privates** "
             "Repo `instatool-eingang` anlegen. Dann dem neuen Bot eine beliebige Nachricht schicken und hier "
             "einrichten. Das Bot-Token wird verschlüsselt als Secret im Eingangs-Repo gespeichert und "
             "zusätzlich in der Windows-Anmeldeinformationsverwaltung: Läuft die Action nicht (z. B. wegen "
             "GitHub-Abrechnung), holt „Eingang jetzt abrufen“ die Links direkt vom Bot. Der Bot antwortet nie.")
    neu_cfg["eingang"]["repo"] = st.text_input("Eingangs-Repo", cfg["eingang"]["repo"] or "seb-nsu/instatool-eingang")
    c = st.columns([3, 1])
    from instapro import telegram_direkt
    bot = c[0].text_input("Bot-Token", type="password",
                          placeholder="auf dem PC gespeichert" if geheim.hole(telegram_direkt.BOT) else "123456:ABC…")
    if c[1].button("Chat-ID suchen") and bot:
        from instapro import eingang_einrichten
        try:
            st.session_state["chats"] = eingang_einrichten.chat_id_finden(bot)
            if not st.session_state["chats"]:
                st.warning("Keine Nachricht gefunden. Schick dem Bot erst eine Nachricht.")
        except Exception as e:  # noqa: BLE001
            st.error(str(e))
    chats = st.session_state.get("chats", [])
    chat = st.selectbox("Dein Chat", chats, format_func=lambda x: f"{x['name']} ({x['id']})") if chats else None
    if chat and bot and st.button("Eingang einrichten", type="primary"):
        from instapro import eingang_einrichten
        speichern(neu_cfg)
        try:
            for schritt in eingang_einrichten.einrichten(neu_cfg["eingang"]["repo"], bot, str(chat["id"])):
                st.write("✓ " + schritt)
            geheim.setze(telegram_direkt.BOT, bot.strip())          # für den Ausweichweg
            neu_cfg["eingang"]["chat_id"] = str(chat["id"])
            speichern(neu_cfg)
            st.write("✓ Ausweichweg auf dem PC gespeichert")
        except Exception as e:  # noqa: BLE001
            st.error(str(e))
    if chat and bot and st.button("Nur Ausweichweg auf dem PC speichern"):
        geheim.setze(telegram_direkt.BOT, bot.strip())
        neu_cfg["eingang"]["chat_id"] = str(chat["id"])
        speichern(neu_cfg)
        st.success("Gespeichert. „Eingang jetzt abrufen“ in der Übersicht holt die Links direkt vom Bot.")
    if telegram_direkt.aktiv():
        st.caption(f"Ausweichweg bereit (Chat {cfg['eingang']['chat_id']}). Zuletzt direkt abgerufen: "
                   f"{zeit(db.meta_hole('telegram_direkt_zuletzt'))}")
    if neu_cfg["eingang"]["repo"] and geheim.hole("github_token") and st.button("Zustand der Action prüfen"):
        try:
            z = telegram_direkt.action_pruefen(neu_cfg["eingang"]["repo"])
            (st.success("Die Action läuft.") if z["ok"] else st.warning(z["meldung"]))
        except Exception as e:  # noqa: BLE001
            st.error(str(e))

    st.subheader("GitHub-Finder")
    g = neu_cfg["github_finder"]
    c = st.columns(3)
    g["modus"] = c[0].radio("Analyse", ["schnell", "standard", "vollstaendig"],
                            index=["schnell", "standard", "vollstaendig"].index(g["modus"]),
                            format_func={"schnell": "schnell (nur Text)", "standard": "standard (+ Bild, Video, Ton)",
                                         "vollstaendig": "vollständig (+ Webseiten)"}.get)
    g["max_posts_pro_lauf"] = c[1].number_input("Posts pro Lauf und Account", 5, 1000, int(g["max_posts_pro_lauf"]))
    g["kommentare"] = c[1].number_input("Kommentare pro Post", 0, 50, int(g["kommentare"]))
    g["ocr"] = c[2].toggle("Text in Bild und Video (OCR)", g["ocr"])
    g["audio"] = c[2].toggle("Gesprochenes (Whisper)", g["audio"])
    g["whisper_modell"] = c[2].selectbox("Whisper-Modell", ["base", "small", "medium"],
                                         index=["base", "small", "medium"].index(g["whisper_modell"]))
    g["frame_abstand_s"] = c[0].slider("Bild aus dem Video alle … Sekunden", 0.5, 5.0, float(g["frame_abstand_s"]))
    g["max_video_mb"] = c[1].number_input("Höchstens MB pro Video", 10, 2000, int(g["max_video_mb"]))

    st.subheader("Auswertung gemerkter Inhalte (Claude)")
    st.write("Claude liest gemerkte Beiträge und sammelt Skills, Prompts, Dokumente, Tools, Repos und Links mit "
             "Zweck, Nutzen und Einbindung. Gesendet werden nur Beschreibung, Bild- und Tontext und die Kommentare "
             "des Autors selbst.")
    aw = neu_cfg["auswertung"]
    aw["weg"] = st.radio("Weg", ["claude_code", "api"], index=0 if aw["weg"] == "claude_code" else 1, horizontal=True,
                         format_func={"claude_code": "Claude Code auf diesem PC (über dein Claude-Abo)",
                                      "api": "Anthropic-API (Schlüssel, extra bezahlt, je Beitrag grob 1 bis 5 Cent)"}.get)
    c = st.columns([2, 1, 1, 1])
    if aw["weg"] == "claude_code":
        _cc = auswerten.claude_programm()
        if _cc:
            c[0].success(f"Claude Code gefunden: {_cc}")
        else:
            c[0].warning("Claude Code nicht gefunden. Es muss installiert und angemeldet sein (Befehl „claude“).")
        c[0].caption("Zählt gegen die Nutzungsgrenzen deines Abos.")
    else:
        ak = c[0].text_input("Anthropic-Schlüssel", type="password",
                             placeholder="gespeichert" if geheim.hole(auswerten.SCHLUESSEL) else "sk-ant-…")
        if c[0].button("Schlüssel speichern", key="ak_sp") and ak.strip():
            geheim.setze(auswerten.SCHLUESSEL, ak.strip())
            st.success("Gespeichert")
    aw["modell"] = c[1].selectbox("Modell", auswerten.MODELLE,
                                  index=auswerten.MODELLE.index(aw["modell"]) if aw["modell"] in auswerten.MODELLE else 0)
    aw["max_pro_lauf"] = c[2].number_input("Höchstens je Lauf", 1, 500, int(aw["max_pro_lauf"]))
    aw["automatisch"] = c[3].toggle("Neue Inhalte automatisch auswerten", aw["automatisch"])

    st.subheader("Pausen und Lokal-Finder")
    c = st.columns(4)
    pz = cfg["pausen"]
    neu_cfg["pausen"]["min"] = c[0].number_input("Pause min (s)", pacing.PAUSE_MIN_S, 600.0,
                                                 max(float(pz["min"]), pacing.PAUSE_MIN_S))
    neu_cfg["pausen"]["max"] = c[1].number_input("Pause max (s)", pacing.PAUSE_MAX_S, 1200.0,
                                                 max(float(pz["max"]), pacing.PAUSE_MAX_S))
    neu_cfg["pausen"]["nach_drosselung_min"] = c[2].number_input(
        "Pause nach Drosselung (min)", pacing.SPERRE_MIN_MIN, 2880,
        max(int(pz["nach_drosselung_min"]), pacing.SPERRE_MIN_MIN))
    neu_cfg["pausen"]["max_pro_tag"] = c[3].number_input(
        "Instagram-Anfragen pro Tag", 10, 1000, int(pz["max_pro_tag"]),
        help=f"Heute schon: {pacing.anfragen_heute()}. Gilt für alle Module mit dem Zweit-Account.")
    neu_cfg["pausen"]["nach_anmeldung_min"] = c[0].number_input(
        "Ruhezeit nach neuer Anmeldung (min)", 0, 2880, int(pz["nach_anmeldung_min"]))
    c = st.columns(4)
    lk = neu_cfg["lokal"]
    lk["gemeindearten"] = c[3].multiselect("Gemeinden", ["city", "town", "village"], lk["gemeindearten"],
                                           format_func={"city": "Städte", "town": "Kleinstädte",
                                                        "village": "Dörfer (viele Anfragen)"}.get)
    lk["max_posts_pro_ort"] = c[0].number_input("Posts pro Instagram-Ort", 5, 200, int(lk["max_posts_pro_ort"]))
    lk["max_posts_pro_hashtag"] = c[1].number_input("Posts pro Hashtag", 5, 200, int(lk["max_posts_pro_hashtag"]))
    lk["max_orte_pro_gemeinde"] = c[2].number_input("Instagram-Orte pro Gemeinde", 0, 10,
                                                    int(lk["max_orte_pro_gemeinde"]))

    st.subheader("Projektlandkarte")
    lm = neu_cfg["landkarte"]
    lm["pfad"] = st.text_input("Lokaler Ordner der Projektlandkarte (optional, sonst über GitHub)", lm["pfad"])
    st.write("Übernommene Repos stehen in der Exportdatei. In die Landkarte übernehmen (PowerShell):")
    st.code(export.landkarte_befehl(), language="powershell")
    if st.button("Exportdatei jetzt schreiben"):
        st.success(f"Geschrieben: {export.landkarte_datei()}")
    lm["stern_bei_uebernehmen"] = st.toggle("„übernommen“ setzt zusätzlich einen GitHub-Stern",
                                            lm["stern_bei_uebernehmen"])
    lm["direkt_geteilte_sternen"] = st.toggle("Direkt geteilte GitHub-Links gleich übernehmen",
                                              lm["direkt_geteilte_sternen"])
    if st.button("Abgleich mit der Landkarte neu laden"):
        from instapro import landkarte
        with st.spinner("Lese die Projektlandkarte …"):
            anzahl = len(landkarte.bestand(neu_laden=True))
        if landkarte.fehler():
            st.error(f"Abgleich nicht möglich: {landkarte.fehler()}")
        else:
            st.success(f"{anzahl} Repos in der Landkarte bekannt")

    st.subheader("Datenschutz")
    neu_cfg["datenschutz"]["loeschen_nach_tagen"] = st.number_input(
        "Lokal-Finder-Daten ohne Status/Notiz löschen nach … Tagen", 7, 3650,
        int(cfg["datenschutz"]["loeschen_nach_tagen"]))
    c = st.columns(3)
    sicher = c[0].checkbox("Ja, wirklich löschen")
    if c[1].button("Alle Lokal-Finder-Daten löschen", disabled=not sicher):
        lokal.alles_loeschen()
        st.success("Gelöscht")
    if c[2].button("Alle gemerkten Inhalte löschen", disabled=not sicher):
        db.ausfuehren("DELETE FROM inhalte")
        st.success("Gelöscht")

    if st.button("Einstellungen speichern", type="primary"):
        speichern(neu_cfg)
        st.rerun()
    st.caption(f"Daten: {einstellungen.DATEN} (Datenbank, Session, Sicherungen; nicht im Git-Repo)")
