# Offene Tests (am Ende abarbeiten, vor/mit Phase 14)

Gesammelt 2026-12-02. Abhaken, wenn erledigt; neue Punkte hier ergänzen.

## Proxies (Phase 10)
- [ ] Moxfield live (Suche + Einzeldeck): braucht `MOXFIELD_USER_AGENT` in `.env`; zusätzlich prüfen, dass der UA in keiner Antwort/keinem Log auftaucht
- [ ] Scryfall-Bulk-Download live (`/api/proxy/scryfall-bulk/...`): Größe, Streaming, kein Content-Disposition, Safari/iOS-fetch
- [ ] Gemini mit echtem Bild und echtem Key (Nutzer-Key aus `UserSecret` und geteilter Fallback), alle drei Spiele (mtg/yugioh/pokemon)
- [ ] MTGO: Event-Detailseite live prüfen, sobald die Listing-Seite wieder "challenge"-Events zeigt (aktuell nur Leagues/Last-Chance)
- [ ] Moxfield-Rate-Limit (≤1 Req/s) über mehrere Gunicorn-Worker hinweg (gilt aktuell nur pro Prozess)
- [ ] Gemini-Throttle (30/min) und Bildgrößenlimit unter realer Last

## Auth (Phase 9)
- [ ] Google-Login im Django-Modus (Google Identity Services, `environment.googleClientId`, Einladungs-Token-Fluss) und im Supabase-Modus (unverändert)
- [ ] Google-Login end-to-end (braucht `GOOGLE_CLIENT_ID` + erlaubte Origins im Google-Cloud-Projekt)
- [ ] Passwort-Reset / E-Mail-Bestätigung (braucht SMTP, existiert noch nicht)
- [ ] Browser-Test mit dem Angular-Django-Client: Login (Passwort/Gast), Refresh im Hintergrund, zwei Tabs gleichzeitig (Refresh-Rotation), Logout, Einladungscode, Konto löschen

## Daten / Sync (Phasen 5–8, 11)
- [ ] Live-Abgleich der Schreib-Verträge gegen echte Daten (Phase 14)
- [ ] Scheduler über mehrere Tage beobachten: täglicher Rhythmus, Retry nach Fehlschlag, Neustart mitten im Job, Speicherbedarf des Scryfall-Syncs (~570 MB gemessen)
- [ ] Backup wirklich zurückspielen (`pg_restore` in frische DB, danach Login + Daten prüfen); Backups zusätzlich auf anderes Medium kopieren
- [ ] `reconcile`-Job mit gesetztem `SUPABASE_PAT` im Scheduler-Container (aktuell übersprungen)
- [ ] Scryfall-Sync: Abbruchverhalten bei unvollständiger Quelle (Löschschutz 90 %) mit echten Daten provozieren
- [ ] Gast-Cleanup mit echten Gast-Konten samt Daten (Kaskade) und Token-Cleanup nach Ablauf prüfen
- [ ] Gemini-Key im Backup: erst nach erneutem Speichern vorhanden, Wiederherstellung prüfen
- [ ] Avatare im Browser über die echte App: Upload, Anzeige per `<img>` (CORS/Origin, HTTPS), Cache-Busting mit `?v=`; Restore des Media-Archivs; Test-Avatar `avatar.jpg` im Supabase-Bucket entfernen (Nutzer)

## Frontend im Django-Modus (14b)
- [ ] Über die Oberfläche (nicht nur Demo-Seed): Karte hinzufügen/Menge ändern/Undo, Deck löschen mit und ohne Karten zurückgeben (reduceQuantities), Deck-Freigabe, Wunschliste bearbeiten/löschen, Deck-Import und Empfehlungen
- [ ] Große Bestände: Sammlung >1000 Zeilen (Seitenweise Abfrage), Deck mit >40 Karten-IDs beim Löschen/Freigeben (Teilanfragen)
- [ ] Zwei Tabs gleichzeitig angemeldet (Refresh-Rotation), Neustart des Backends bei offener App

## Proxys im Django-Modus (14c)
- [ ] Gemini-Bilderkennung mit echtem Key (Scanner) und „Key testen" mit gültigem Key; Key speichern über die UI
- [ ] Moxfield, MTGO, Commander Spellbook, YGO-Deck-Browser aus den Dialogen heraus
- [ ] Scryfall-Bulk-Download (`mtg-bulk-data`) über `/api/proxy/scryfall-bulk/` im Django-Modus; Kartensuche mit Wortgrenzen-Treffern (`imatch`)
- [ ] Yu-Gi-Oh!-Suche/Set-Kürzel (RPCs `match_yugioh_*`) im Django-Modus

## Failover / Cutover (Phase 13–14)
- [ ] Read-Failover mit blockiertem Supabase unter echten Bedingungen (NAS, HTTPS)
- [ ] Umkehrung Django → Supabase-Spiegel mit schreibfähigem Credential; Richtungswechsel des Failovers
- [ ] `ACCEPT_SUPABASE_TOKENS=false`: alte Tokens werden abgelehnt, eigene funktionieren
- [ ] Umzugs-Probelauf auf dem echten Ziel (NAS/anderer Rechner, andere CPU-Architektur?) wiederholen; Windows/macOS-Docker-Desktop-Bind-Mount für `BACKUP_PATH` prüfen (Rechte uid 1000)
- [ ] Restore mit echtem, vollständigem Datenbestand mehrerer Nutzer (bisher 1 Nutzer + Gast)
- [ ] Erreichbarkeit von unterwegs (Tunnel/VPN/Portfreigabe, noch nicht entschieden), CORS, `NUM_PROXIES`

## README / Plattformen
- [ ] Schnellstart aus der README auf frischem Windows (Docker Desktop/WSL2) und macOS durchspielen; Schlüssel-Befehle ausführen
- [ ] Frischer Linux-Start nur mit `.env.example` + README (kein Vorwissen)

## Frontend (Angular)
- [ ] Volle `ng build`/Testlauf nach dem Django-Client-Umbau; `failoverFetch` wird dadurch ersetzt
- [ ] Aufräumen: `http://localhost:4200/**` aus der Supabase-Redirect-Liste entfernen, `ng serve`/Container stoppen
