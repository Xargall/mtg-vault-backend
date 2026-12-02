# MTG Vault Backend

Django-/DRF-Backend für die Angular-PWA **MTG Vault → TCG Collector**. Es hält Sammlung, Decks, Wunschliste,
Kartendaten-Spiegel (Scryfall, YGOPRODeck), eigene Anmeldung und die Proxy-Endpunkte für externe Dienste.
Ziel: auf einem eigenen Server (NAS) laufen und die Aufgaben von Supabase übernehmen; Supabase dient dann als Backup.

Die Anleitung gilt für **Windows, Linux und macOS** – es wird nur Docker benötigt.

## Voraussetzungen

- [Docker](https://docs.docker.com/get-docker/) mit Compose v2 (Docker Desktop unter Windows/macOS, Docker Engine unter Linux)
- Git
- Python ist auf dem Host **nicht** nötig, alles läuft im Container

Prüfen: `docker compose version`

## Schnellstart

Befehle funktionieren identisch in Bash, PowerShell und CMD.

```bash
git clone <repo-url> mtg-vault-backend
cd mtg-vault-backend
```

1. Konfiguration anlegen: `.env.example` nach `.env` kopieren
   - Linux/macOS: `cp .env.example .env`
   - Windows (PowerShell): `Copy-Item .env.example .env`
2. In `.env` mindestens setzen: `POSTGRES_PASSWORD`, `DJANGO_SECRET_KEY`, `FERNET_KEY`, `AUTH_SIGNING_KEY` (Erzeugung siehe unten).
3. Starten:

```bash
docker compose up -d --build
```

4. Prüfen: <http://localhost:8000/health/> liefert `ok`.

Die Datenbank-Migrationen laufen beim Start automatisch.

### Schlüssel erzeugen

Alles per Container, keine lokale Python-Installation nötig:

```bash
# FERNET_KEY (verschlüsselt gespeicherte Nutzer-Secrets, z. B. Gemini-Key)
docker compose run --rm web python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"

# AUTH_SIGNING_KEY (signiert die Zugriffstokens; wird als .env-Wert eingetragen)
docker compose run --rm -e AUTH_SIGNING_KEY=x web python manage.py generate_auth_key

# DJANGO_SECRET_KEY
docker compose run --rm web python -c "import secrets; print(secrets.token_urlsafe(50))"
```

Die `.env` enthält Geheimnisse: **nie committen** (steht in `.gitignore`), unter Linux/macOS mit `chmod 600 .env` schützen.
Verlorene `FERNET_KEY`/`AUTH_SIGNING_KEY` machen gespeicherte Secrets bzw. ausgegebene Tokens unbrauchbar – sichern.

## Konfiguration (`.env`)

| Variable | Pflicht | Bedeutung |
| --- | --- | --- |
| `POSTGRES_PASSWORD` | ja | Passwort der Datenbank |
| `DJANGO_SECRET_KEY` | ja | Django-Geheimnis |
| `DJANGO_DEBUG` | nein | `true` nur für Entwicklung, im Betrieb `false` |
| `DJANGO_ALLOWED_HOSTS` | ja im Betrieb | Kommagetrennte Hostnamen |
| `CORS_ALLOWED_ORIGINS` | ja | Erlaubte Frontend-Origins, z. B. `http://localhost:4200` |
| `FERNET_KEY` | ja | Schlüssel für verschlüsselte Nutzer-Secrets |
| `AUTH_SIGNING_KEY` | ja | Signierschlüssel (ES256) der eigenen Anmeldung |
| `GOOGLE_CLIENT_ID` | nein | Aktiviert „Mit Google anmelden“ |
| `ACCEPT_SUPABASE_TOKENS` | nein | `true` = Supabase-Tokens zusätzlich akzeptieren (Übergangszeit) |
| `SUPABASE_URL` | nein | Quelle für JWKS/Import während der Übergangszeit |
| `MOXFIELD_USER_AGENT` | nein | Von Moxfield gewährter User-Agent, **geheim** |
| `GEMINI_API_KEY` | nein | Geteilter Fallback-Key für die Kartenerkennung |
| `SCHEDULER_JOBS` | nein | Kommagetrennte Job-Namen; leer = alle (siehe „Scheduler“) |
| `NUM_PROXIES` | nein | Anzahl vorgeschalteter Proxys (Standard `0`; hinter einem Tunnel/Reverse Proxy `1`) – sonst zählen Rate-Limits die Proxy-IP |
| `BEHIND_TLS_PROXY` | nein | `true` hinter HTTPS-Proxy: sichere Cookies, HSTS, `X-Forwarded-Proto` |
| `CSRF_TRUSTED_ORIGINS` | nein | Nur mit Admin/Proxy nötig, z. B. `https://api.example.com` |
| `ENABLE_ADMIN` | nein | Django-Admin unter `/admin/` (Standard: nur bei `DJANGO_DEBUG=true`) |
| `BACKUP_PATH` | nein | Host-Ordner für Backups (Windows `C:\\backups`, Linux `/srv/mtg-backups`) statt Docker-Volume |
| `GUEST_MAX_AGE_HOURS` | nein | Lebensdauer von Gast-Konten, Standard `24` |
| `BACKUP_KEEP` | nein | Anzahl behaltener DB-Backups, Standard `7` |
| `WEB_PORT` | nein | Host-Port (Standard `8000`) |

Alle Daten liegen in benannten Docker-Volumes (`pgdata`, `media`, `backups`) – keine festen Hostpfade, dadurch auf jedem System gleich.

## Tests

```bash
docker compose run --rm web pytest -q
```

Nach Code-Änderungen das Image neu bauen (der Code ist nicht gemountet): `docker compose build web`.

## Wichtige Endpunkte

| Bereich | Pfad |
| --- | --- |
| Health | `GET /health/` |
| Anmeldung | `POST /auth/password/signup/`, `/auth/password/login/`, `/auth/google/`, `/auth/guest/`, `/auth/refresh/`, `/auth/logout/`, `GET /auth/jwks.json` |
| Profil | `/me/`, `/me/avatar/` (PUT/DELETE), `/me/secrets/<name>/` |
| Avatar (öffentlich) | `GET /avatars/<user-id>/` |
| Daten (nur eigene Zeilen) | `/api/collection-cards/`, `/api/decks/`, `/api/deck-cards/`, `/api/wishlist/` |
| Kartendaten | `/api/scryfall-cards/`, `/api/ygoprodeck-cards/`, `/api/rpc/...` |
| Proxies (angemeldet) | `/api/proxy/{edhrec,commanderspellbook,moxfield,ygoprodeck-decks,mtgo,gemini}/`, `/api/proxy/scryfall/<pfad>`, `/api/proxy/scryfall-bulk/<pfad>` |

Alle Endpunkte außer Health, Anmeldung und JWKS erfordern `Authorization: Bearer <Token>`.

## Verwaltungsbefehle

Aufruf immer als `docker compose run --rm web python manage.py <befehl>`:

| Befehl | Zweck |
| --- | --- |
| `import_from_supabase` | Nutzerdaten einmalig/idempotent aus Supabase übernehmen |
| `reconcile` | Abgleich Supabase ↔ Django, meldet Abweichungen |
| `push_to_supabase` | Umgekehrt: Django → Supabase (nur Nutzerdaten). Ohne `--apply` nur Plan; `--delete` löscht Zeilen, die nur in Supabase liegen (benötigt `-e SUPABASE_PAT=…` mit Schreibrechten) |
| `sync_cards` | Kartendaten-Spiegel aktualisieren (benötigt `-e SUPABASE_PAT=…`, nie committen) |
| `generate_auth_key` | Signierschlüssel erzeugen |
| `snapshot [--output datei] [--compare datei]` | Prüfsummen aller Nutzerdaten und Avatare erzeugen bzw. gegen einen früheren Stand vergleichen |
| `restore_backup --yes [--file …]` | Backup einspielen (überschreibt die Datenbank!) |
| `run_job <name>` | Einen Scheduler-Job sofort ausführen |
| `run_scheduler [--once]` | Scheduler starten (läuft in Compose als Dienst `scheduler`) |

## Scheduler

Der Compose-Dienst `scheduler` führt wiederkehrende Jobs aus; der Zustand (letzter Lauf, Erfolg, Meldung) steht in der Tabelle `JobRun`.
Fehlgeschlagene Jobs werden nach spätestens 1 Stunde erneut versucht. Ein Job-Fehler beendet den Scheduler nie.

| Job | Intervall | Zweck |
| --- | --- | --- |
| `cleanup_guests` | 1 h | Gast-Konten samt Daten löschen (älter als `GUEST_MAX_AGE_HOURS`) |
| `cleanup_tokens` | 6 h | Abgelaufene Refresh-Tokens entfernen |
| `backup_db` | 24 h | `pg_dump` nach Volume `backups` (ohne die neu aufbaubaren Karten-Tabellen) plus `mtgvault-media-*.tar.gz` mit den Avataren; behält je `BACKUP_KEEP` Dateien |
| `sync_mtg` | 24 h | Scryfall-Bulk (EN/DE) direkt von Scryfall übernehmen |
| `sync_ygo` | 24 h | YGOPRODeck-Karten und Druck-Codes (ca. 10 Minuten wegen ~1000 Set-Abfragen) |
| `reconcile` | 24 h | Nur Bericht gegen Supabase (nur mit `SUPABASE_PAT`, ändert nichts) |
| `push_supabase` | 1 h | Spiegelt Django nach Supabase; aus, solange `SUPABASE_PUSH=false` (erst sinnvoll, wenn Django führt) |

Status ansehen: `docker compose logs scheduler`. Einzelnen Job testen: `docker compose run --rm web python manage.py run_job backup_db`.

### Backup wiederherstellen

Backups liegen im Volume `backups` (`mtgvault-JJJJMMTT-HHMMSS.dump` für die Datenbank, `mtgvault-media-….tar.gz` für Avatare; nur für den Besitzer lesbar). Avatare zurückspielen: Archiv in das `media`-Volume nach `/app/media` entpacken. Sie enthalten Konten und
verschlüsselte Secrets, aber **nicht** die Karten-Tabellen – diese nach dem Restore neu laden (`run_job sync_mtg`, `run_job sync_ygo`).
Backups regelmäßig auch auf ein anderes Medium kopieren, ein Volume auf demselben Gerät ist kein Schutz gegen Geräteausfall.

## Umzug auf einen anderen Rechner / ein NAS

Getestet mit einem frischen Compose-Projekt (4.608 Datensätze und Avatare identisch). Ablauf, in allen Shells gleich:

1. **Alt:** `docker compose exec web python manage.py snapshot --output /backups/snapshot.json`, dann `docker compose exec scheduler python manage.py run_job backup_db`.
2. **Neu:** Repo klonen und die **identische `.env` mitnehmen** – `FERNET_KEY` (sonst sind gespeicherte Secrets unlesbar) und `AUTH_SIGNING_KEY` (sonst werden alle Tokens ungültig). Optional `BACKUP_PATH` auf einen Ordner setzen.
3. Die Dateien `mtgvault-*.dump`, `mtgvault-media-*.tar.gz` und `snapshot.json` in den Backup-Ordner bzw. das Volume `backups` des neuen Systems kopieren.
4. `docker compose up -d db`, dann `docker compose run --rm web python manage.py restore_backup --yes`.
5. Prüfen: `docker compose run --rm web python manage.py snapshot --compare /backups/snapshot.json` meldet „Identisch“.
6. `docker compose up -d`, danach Karten neu laden: `docker compose exec scheduler python manage.py run_job sync_mtg` und `… run_job sync_ygo` (die Karten-Tabellen sind nicht im Backup).

## Betrieb hinter einem Proxy

Für Caddy, Cloudflare Tunnel o. Ä.: `NUM_PROXIES=1`, `BEHIND_TLS_PROXY=true`, `DJANGO_ALLOWED_HOSTS` und `CORS_ALLOWED_ORIGINS` auf die echten Adressen setzen. Mit `DJANGO_DEBUG=false` startet das Backend nur mit einem starken `DJANGO_SECRET_KEY` (mind. 32 Zeichen). Die Container laufen ohne Root-Rechte und haben Healthchecks; die Datenbank ist nicht nach außen veröffentlicht.

## Windows-Hinweise

- Docker Desktop mit WSL2-Backend verwenden.
- Zeilenenden: Das Repo sollte mit `git config core.autocrlf input` geklont werden, sonst können Shell-Skripte im Container an CRLF scheitern.
- Beim Mounten von Verzeichnissen in PowerShell `${PWD}` statt `$PWD` verwenden.

## Projektstruktur

- `config/` – Django-Einstellungen und URL-Routing
- `core/` – Modelle, API, Anmeldung, Proxies, Kartensync, Tests
- `docs/PLAN.md` – Fahrplan (Phasen bis zum Umzug von Supabase auf dieses Backend)
- `CLAUDE.md` – Projekthinweise für KI-gestützte Entwicklung

## Betrieb auf einem NAS / Server

In Vorbereitung (Phase 13): HTTPS, Backups, Monitoring. Bis dahin gilt: `DJANGO_DEBUG=false`, starke Geheimnisse,
Port nicht ungeschützt ins Internet stellen.
