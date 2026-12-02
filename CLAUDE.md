# mtg-vault-backend — CLAUDE.md

Django + DRF Backend für **MTG Vault / TCG Collector** (Angular-PWA im Schwesterprojekt `~/Dokumente/Projects/FrontEnd/MTG-Vault`).
Dieses Repo ist eigenständig arbeitbar; der volle Plan steht in `docs/PLAN.md` (Phasen 0–7), Entscheidungen unten.

## Ziel
- **Jetzt:** paralleles **Backup** zu Supabase. Fällt Supabase aus, komme ich trotzdem an alle Karten (Sammlung, Decks, Wunschliste, Kartendaten). Supabase bleibt Source of Truth.
- **Später:** Django wird **primäre DB auf der NAS** (Cutover nicht Teil des aktuellen Plans, aber vorbereitet).

## Entscheidungen
- Sync per **Dual-Write aus Angular** (Supabase zuerst, dann fire-and-forget + Retry-Queue an Django). Dazu Backfill-/Reconcile-Commands gegen Drift.
- Umfang: User-Daten **inkl. Auth/Invites/Secrets/Avatare** + Karten-Mirrors (scryfall_cards, ygoprodeck_*).
- **Gleiche UUIDs wie Supabase als PKs** (Sync idempotent, NAS-Umzug = Dump). Schreib-Endpoints = idempotenter PUT per Client-ID.
- Auth vorerst nur **Verifikation von Supabase-JWTs**; eigener Login erst beim Cutover. Supabase-bcrypt-Hashes werden als `bcrypt$$2a$…` importiert.
- Secrets (Gemini-Key) Fernet-verschlüsselt, Key aus Env. Anonyme Demo-Gäste werden nicht gespiegelt.
- RLS (`auth.uid() = user_id`) wird per Queryset-Filter `user=request.user` nachgebaut; Queries immer mit `game` filtern.
- Kartendaten gehören nicht in die User-Tabellen: dort nur `card_id` + `game` (Text-IDs, keine FKs auf Karten).

## Quelle der Wahrheit fürs Schema
`~/Dokumente/Projects/FrontEnd/MTG-Vault/supabase/schema.sql` (konsolidierter Stand). Bei Schema-Änderungen dort hier nachziehen.

## Arbeiten
- Alles läuft in Docker: `cp .env.example .env`, `docker compose up -d`, Health: `curl localhost:8000/health/`.
- Tests (gegen Postgres): `docker compose run --rm web python -m pytest -q`
- Migrationen: `docker compose run --rm --user $(id -u) -v $PWD:/app web python manage.py makemigrations`
- Kein Secret/`.env` committen.

## Status
- Phase 0 (Scaffold) ✓
- Phase 1 (Modelle, Migration 0001, 5 Tests auf Postgres) ✓
- Phase 2 (JWT-Auth ES256 via JWKS, /me/) ✓
- Phase 3 (DRF-API, 21 Tests) ✓
- Phase 4a (Angular-Dual-Write für collection_cards/decks/deck_cards/wishlist) ✓ — Frontend: `core/services/backup-sync.service.ts`, Flag `environment.backupApiUrl`. Echte Supabase-Zeilen (4.593) laufen 1:1 durch die Bulk-Endpoints (verifiziert, rückgängig gemachte Test-Transaktion).
- Phase 4b (Profil/Avatar/Gemini-Key im Dual-Write, 38 Backend- + 49 Frontend-Tests) ✓ — Endpoints unten. **Invites bewusst ohne Client-Endpoint** (schreibt Supabase serverseitig per RPC; ein Schreib-Endpoint für Invite-Codes wäre ein Sicherheitsloch) → nur über `reconcile`.
- Phase 5 (Backfill/Reconcile) ✓ — `core/supabase_sync.py`, Commands `import_from_supabase` / `reconcile` (33 Tests). Echter Lauf 2026-12-02: 1 User, 24 Decks, 1.163 Deck-Karten, 3.406 Sammlungszeilen, Invites, Avatar → danach 0 Abweichungen.
- Phase 6 (Karten-Mirrors) ✓ — Modelle `ScryfallCard`/`YgoCard`/`YgoPrintCode` (Migration 0004 aktiviert pg_trgm + fuzzystrmatch), `core/card_sync.py` + Command `sync_cards` (nur lesend per Management-API, Keyset-Paging, Upsert + Stale löschen, bricht bei leerer Quelle/Schema-Drift ab; ~3,5 min). Echter Lauf 2026-12-02: 178.145 / 14.960 / 38.803 Zeilen, md5-Hashes der Spalten identisch zu Supabase. Lese-API (PostgREST-Spaltennamen, nur Login): `GET /api/scryfall-cards|ygoprodeck-cards|ygoprodeck-print-codes/` mit Filtern `feld`, `feld__in` (wiederholt), `__istartswith`, `__icontains`, `__isnull`, `ordering`; RPC-Gegenstücke `POST /api/rpc/scryfall-cards-by-name|scryfall-cards-localized/`, `GET /api/rpc/match-yugioh-print-code|match-yugioh-set-prefix|match-yugioh-print-code-in-set/`. `by_name` gegen Supabases Funktion verglichen = identisch. 46 Tests. Aufruf: `docker compose run --rm -e SUPABASE_PAT=<sbp_…> web python manage.py sync_cards`. Noch offen: periodischer Lauf (Scryfall ändert sich täglich).
- Phase 7 (Read-Failover) ✓ — Backend: gemeinsame Filter `core/filters.py` für ALLE Lese-Endpoints (`feld`, `__in` wiederholt, `__istartswith/__icontains/__iexact`, `__isnull`, `ordering=a,-b`); `game_id` ist bei Listen nicht mehr Pflicht (der Client liest eine Abfrage ohne Spiel). Frontend (`backup-failover.ts`, Repo MTG-Vault): `createClient(..., {global:{fetch: failoverFetch()}})` übersetzt bei Supabase-Ausfall (Netzwerkfehler, 10-s-Timeout, 5xx) lesende PostgREST-GETs und die 5 Karten-RPCs auf diese API; nur mit Nutzer-Token, nie Schreibzugriffe, nie Auth; 30-s-Breaker; Toast + Signal `backupReadMode`. Nicht übersetzbar (gt/lt/or/not.ilike/Embedding) → ursprünglicher Supabase-Fehler. Live im Browser getestet (Supabase-Reads blockiert → Decks-Seite komplett aus Django). Voraussetzung im Ernstfall: Django von dort erreichbar (NAS + HTTPS/VPN) und `CORS_ALLOWED_ORIGINS` passend.
- Phasen 6–7 offen, Reihenfolge in `docs/PLAN.md`.

## Backfill / Reconcile bedienen
```
docker compose run --rm -e SUPABASE_PAT=<sbp_…> web python manage.py reconcile          # nur lesen, Exit 1 bei Abweichung
docker compose run --rm -e SUPABASE_PAT=<sbp_…> web python manage.py reconcile --fix    # = import_from_supabase
```
- Liest Supabase **nur** über die Management-API mit `read_only`; schreibt nie nach Supabase. Token nur per `-e` übergeben, nie in `.env`/Repo.
- `--fix` spiegelt **exakt**: upsert + Extras in Django löschen, in einer Transaktion (Fehler → nichts geändert). Schutz: leere Quelle bei gefülltem Django bricht ab (`--allow-empty` hebt das auf).
- Meldet **Schema-Drift** (Supabase-Spalte ohne Django-Feld) — dann Modell + Migration ergänzen.
- Gäste (anonyme User) und deren Daten werden nie gespiegelt; lokale Django-Admins werden nie als „extra“ gelöscht.
- **Secrets (Gemini-Key) werden NICHT importiert:** der lesende PAT darf Vault nicht entschlüsseln (`42501 permission denied for function _crypto_aead_det_decrypt`) — das wird bewusst nicht umgangen, der Teil wird als „übersprungen“ gemeldet und bestehende Django-Secrets bleiben unberührt. Weg dorthin: Phase 4b (Dual-Write beim Speichern des Keys) oder späterer Import mit direktem DB-Zugang.
- Noch offen: regelmäßiger Reconcile-Lauf (Cron/Compose-Service) — braucht dauerhaft einen Token; erst sinnvoll, wenn klar ist, welcher.

## API (Phase 3) — Bearer = Supabase-Access-Token
- `GET /api/games/` (UUIDs per Migration 0002 identisch zu Supabase)
- Ressourcen `collection-cards`, `decks`, `deck-cards`, `wishlist`: normales CRUD, nur eigene Zeilen, `user` nie im Payload.
- **`PUT /api/<res>/<uuid>/`** = idempotenter Upsert (201 neu / 200 vorhanden); fremde UUID → 404; Dedup-Key-Konflikt anderer Zeile → 409; Validierungsfehler → 400.
- **`POST /api/<res>/bulk/`** = Liste mit `id` je Eintrag, upsert in einer Transaktion (alles oder nichts).
- `DELETE /api/collection-cards|wishlist/by-card/?game_id=<uuid>&card_id=…`
- Felder/Filter heißen **wie in Supabase/PostgREST** (`user_id`, `game_id`, `deck_id`, `card_id`; `user_id` read-only). Listen verlangen `?game_id=<uuid>` (400 sonst), optional `?card_id=`; `deck-cards` filtert `?deck_id=<id>[,<id>…]` und `?game_id=`. Pagination `limit/offset` (Default 1000, max 5000).
- `GET /me/`, `DELETE /me/` (löscht User samt Daten per Cascade). Gäste-Tokens → 401.
- `PATCH /me/` `{user_metadata: {...}}` — ändert **nur** user_metadata (max 16 KB), sonst nichts (kein email/is_staff).
- `PUT /me/avatar/` multipart `file` (nur `image/*`, max 5 MB) — genau eine Datei pro User unter `avatars/<uid>/avatar.<ext>`.
- `GET|PUT /me/secrets/<name>/` — Allowlist `gemini_api_key`; GET liefert nur `{exists}`, nie den Wert; Fernet-verschlüsselt.
- **Grenzen:** Der Gemini-Key wird vom Client nur im Speicher (3 Versuche) gespiegelt, nie in der persistenten Queue (Vault ist nicht zurücklesbar, Klartext darf nicht in localStorage). Schlägt es fehl, fehlt der Key im Backup, bis er erneut gespeichert wird. Änderungen am Profil durch Google-Login selbst (Name/Foto) kommen erst beim nächsten Profil-Update oder per `reconcile --fix`.

## Live-Befund Supabase (2026-12-02, read-only per Management-API geprüft)
- Tabellen/Spalten stimmen mit `core/models.py` überein. Datenmenge klein: 3.406 `collection_cards` (mtg 1.457 / yugioh 1.877 / pokemon 72), 24 Decks, 1.163 `deck_cards`, 0 Wunschlisten-Einträge.
- **1 echter User, Google-Login, kein Passwort-Hash** → Hash-Import (Phase 5) vorerst nicht nötig; nur beim Cutover relevant, falls Passwort-Accounts dazukommen.
- Vault: `gemini_api_key:<user_id>` (User-Secret, importieren) und `sync_scryfall_cards_bearer` (Infra für Sync-Job, **nicht** importieren). 1 Avatar (`<user_id>/avatar.jpeg`, ~0,5 MB).
- Kartenspiegel: `scryfall_cards` 178k Zeilen / 361 MB, `ygoprodeck_cards` 15k, `ygoprodeck_print_codes` 39k → hat sich als über die Management-API machbar erwiesen (Keyset-Paging, ~3,5 min).
- Tokens: Supabase signiert ES256, JWKS öffentlich (`/auth/v1/.well-known/jwks.json`).


- Phase 8 (Schreib-API + RPCs) ✓ — neu: `POST /api/collection-cards/add/` (atomar: gleicher Stapel → Menge erhöhen + oracle_id nachtragen, sonst anlegen; Antwort `{row, merged, previous_quantity}`; Race getestet mit 8 Threads), `POST /api/wishlist/upsert/` (natürlicher Schlüssel, nicht gesendete Felder bleiben, `add_quantity` erhöht), `DELETE /api/<res>/where/?<filter>` (Filter Pflicht, nur eigene Zeilen), `PATCH /me/` mit `user_metadata_merge` (Supabase-`updateUser`-Semantik, null löscht Schlüssel; `user_metadata` bleibt der exakte Ersatz für den Spiegel), `GET /me/` mit `is_invited`, `POST /api/invites/verify/` (ohne Login, 10/min pro IP, 15 min gültiger Token) und `POST /api/invites/redeem/`. 58 Tests. Hinter einem Reverse-Proxy `NUM_PROXIES` setzen, sonst zählt die Proxy-IP. Nicht gegen Supabase selbst vergleichbar getestet (würde Produktionsdaten schreiben) – Verträge stützen sich auf die Supabase-SQL-Funktionen/Service-Logik.

- Phase 9 (Eigene Auth) ✓ — `core/tokens.py` (ES256-Schlüssel aus `AUTH_SIGNING_KEY`=base64(PEM), `manage.py generate_auth_key`; Access-Token 1 h mit Supabase-kompatiblen Claims; Refresh-Token zufällig, nur als SHA-256 gespeichert, Rotation bei jeder Nutzung, Wiederverwendung widerruft die ganze Kette), `core/auth_views.py`: `POST /auth/password/signup|login|change/`, `/auth/google/` (Google-ID-Token via google-auth, Audience `GOOGLE_CLIENT_ID`, nur verifizierte E-Mail, Verknüpfung erst per `google_sub`, dann per E-Mail), `/auth/guest/`, `/auth/refresh/`, `/auth/logout/`, `GET /auth/jwks.json`. Neue Konten (Passwort UND Google) brauchen serverseitig einen gültigen Invite-Token (`invite_required` 403, Konto wird zurückgerollt); bereits eingeladene Konten (z. B. importierte) melden sich ohne an. Throttles: auth 20/min, Gast 20/h pro IP. `SupabaseJWTAuthentication` akzeptiert eigene Tokens (kid) UND Supabase-Tokens; `ACCEPT_SUPABASE_TOKENS=false` nach dem Cutover. Eigene Gast-Tokens sind erlaubt (Supabase-Gast-Tokens bleiben abgelehnt, weil nicht gespiegelt). 76 Tests. Live: Gast-Login, Refresh, Reuse-Erkennung geprüft. Offen für Phase 13/14: `GOOGLE_CLIENT_ID` + erlaubte Origins im Google-Cloud-Projekt, Passwort-Reset/E-Mail-Bestätigung (braucht SMTP; bisher nicht vorhanden), Gast-Cleanup-Job (Phase 11), Refresh-Token-Aufräumjob.

- Phase 10 (Proxies) ✓ — `core/proxies.py` (+ `core/gemini_prompts.py`, Prompts wörtlich aus der Edge Function): edhrec, commanderspellbook, moxfield, ygoprodeck-decks, mtgo, gemini unter `POST /api/proxy/<name>/`, scryfall `GET /api/proxy/scryfall/<pfad>` und `scryfall-bulk/<pfad>` (gestreamt, ohne Content-Disposition). Gleiche Allowlists/Validierung/15-s-Timeouts/deutsche Fehlertexte wie die Functions, nur mit Login. Moxfield-UA aus `MOXFIELD_USER_AGENT` (.env, geheim), <=1 Req/s pro Prozess. Gemini: Key des Nutzers (`UserSecret gemini_api_key`) vor `GEMINI_API_KEY`, Key im Header statt URL, Throttle 30/min, Bildgröße begrenzt. 87 Tests; live geprüft: EDHREC, YGOPRODeck, Commander Spellbook, Scryfall, Gemini-Keytest ok. Offen: Moxfield live (UA fehlt in .env), Scryfall-Bulk-Download live, MTGO liefert aktuell keine Challenge-Events (Quellseite listet nur Leagues - Verhalten wie die Function). Gunicorn: 3 Worker x 4 Threads.
- Phase 11 (Scheduler) ✓ — `core/jobs.py` + Compose-Dienst `scheduler` (`manage.py run_scheduler`, Zustand in Modell `JobRun`, Migration 0006): cleanup_guests (1 h, `GUEST_MAX_AGE_HOURS`=24), cleanup_tokens (6 h, erst 1 Tag nach Ablauf wegen Reuse-Erkennung), backup_db (24 h, pg_dump -Fc nach Volume `backups`, `BACKUP_KEEP`=7, Karten-Tabellen ausgenommen, 0600), sync_mtg/sync_ygo (24 h, `core/upstream_sync.py`: direkt Scryfall all_cards-Bulk (nur en/de) bzw. YGOPRODeck misc=yes + je Set `cardset=`; löscht nur nach plausiblem/vollständigem Lauf), reconcile (nur Bericht, nur mit SUPABASE_PAT). Fehlgeschlagene Jobs: Retry nach <=1 h. `manage.py run_job <name>` für Einzelläufe. Dockerfile enthält postgresql-client. 97 Tests. Live: Scryfall-Sync 177.908 Karten (237 veraltete entfernt), Backup + Cleanup liefen, pg_restore -l liest den Dump.
- Phase 12 (Avatare) ✓ — Dateien liegen im Media-Volume (`Avatar.image`, Pfad `avatars/<uid>/avatar.<ext>`). Neu: `GET /avatars/<uuid>/` öffentlich (wie der Supabase-Bucket, <img> kann keinen Bearer senden; nosniff, CSP sandbox, Cache 1 Tag; kennt auch Alt-Endung `.jpeg` aus dem Spiegel), `DELETE /me/avatar/`, PUT prüft den echten Bildtyp per Magic Bytes (JPEG/PNG/WebP/GIF; SVG/HTML abgelehnt, Endung/Content-Type vom Client egal) und liefert `{size, path}`; post_delete-Signal löscht die Datei bei Avatar-/Konto-Löschung (vorher blieb sie verwaist); backup_db sichert Avatare zusätzlich als tar.gz (Scheduler mountet media read-only). 100 Tests; live: Upload, öffentlicher Abruf, SVG-Ablehnung, Konto-Löschung räumt Datei, Backup enthält Medien. Offen für Phase 14: `user_metadata.avatar_url` muss auf die Django-URL zeigen (Client-Umbau), Dateien aus dem Supabase-Bucket einmalig übernehmen (Dual-Write hat bisher nur den echten Nutzer).
- Phase 13a (Portabilität, Entscheidung 2026-12-02: erst alles lokal auf dem PC bauen, Zugang von außen/NAS erst in 13b; Domain liegt bei Hetzner, für Cloudflare Tunnel müsste nur der Nameserver umgestellt werden) ✓ — Settings: `DJANGO_SECRET_KEY` Pflicht/>=32 Zeichen bei DEBUG=false, `NUM_PROXIES` (Default 0), `BEHIND_TLS_PROXY` (sichere Cookies/HSTS/Proxy-Header), `ENABLE_ADMIN` (Default nur bei DEBUG), XFrameOptions. Container: Nicht-Root (uid 1000), Healthchecks, restart-Regeln, `BACKUP_PATH` (Host-Ordner oder Volume), `BACKUP_DIR=/backups` im Image. Neue Befehle `snapshot` (Prüfsummen aller Nutzerdaten+Avatare, --output/--compare) und `restore_backup --yes` (pg_restore + Medien, toleriert nur die harmlose `transaction_timeout`-Meldung von pg_dump 17 -> PG16). **Umzugs-Probelauf live bestanden:** frisches Compose-Projekt, Restore, `snapshot --compare` = identisch (4608 Datensätze/12 Tabellen + Avatar), Gast-Token aus dem Original gilt im neuen System (gleiche .env). Der Probelauf fand einen echten Fehler (Web-Container kannte /backups nicht). 105 Tests. Lokale .env: jetzt DEBUG=false mit starkem Secret.
- Phase 14 Teilstand (Frontend-Repo, Branch dev): **14a ✓** Anmelde-Port `AuthPort` (`src/app/core/backend/`: `auth.port.ts`, `supabase-auth.ts` = altes Verhalten, `django-auth.ts` + `django-api.ts` = eigene Sitzung gegen dieses Backend, `index.ts` mit `ActiveAuth` und `isDjangoBackend()`), Schalter `environment.backend` ('supabase' Standard | 'django'). DjangoApi: Tokens in localStorage, Erneuerung 1 min vor Ablauf, bei 401 echte Erneuerung, tab-sicher (Web Lock + storage-Event, weil rotierende Refresh-Tokens bei Doppelverwendung die Kette widerrufen), Single-Flight. Backend lieferte dafür `created_at`/`app_metadata` in Session und /me/. Google-Login im Django-Modus per Google Identity Services (ID-Token), braucht `environment.googleClientId` - ungetestet. Im Django-Modus ist der Dual-Write (BackupSyncService) aus. 72 Frontend-Tests. Offen: 14b Daten-Ports (Sammlung/Wunschliste/Decks), 14c Kartendaten + Proxies + Secrets, 14d Umkehr-Spiegel Django->Supabase + Failover-Richtung, 14e Umschalten + Aufräumen. Bis 14b/14c fertig ist, taugt `backend: 'django'` nur für die Anmeldung.
- **README.md ist Pflicht und plattformneutral (Windows/Linux/macOS, nur Docker)** — bei neuen Env-Variablen, Befehlen oder Endpunkten mitpflegen (Nutzerwunsch 2026-12-02).

## Ziel Teil 2 (Entscheidung 2026-12-02): Django wird Primärsystem
Das Backend soll auf der NAS eigenständig alle Supabase-Aufgaben übernehmen; Supabase wird warmes Backup. Angular bekommt einen eigenen Django-Client hinter Backend-Ports (kein Supabase-kompatibler Nachbau). NAS-Erreichbarkeit noch offen. Phasen 8–14 und Details: `docs/PLAN.md` ("Teil 2").
