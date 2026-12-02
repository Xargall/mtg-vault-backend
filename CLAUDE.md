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
- **Phase 4b offen:** Profil/`user_metadata`, Avatar, User-Secrets (Gemini-Key), Invite-Tabellen — brauchen noch eigene Endpoints + Hooks in `auth.service.ts`/`user-secrets.service.ts`.
- Phasen 5–7 offen, Reihenfolge in `docs/PLAN.md`.

## API (Phase 3) — Bearer = Supabase-Access-Token
- `GET /api/games/` (UUIDs per Migration 0002 identisch zu Supabase)
- Ressourcen `collection-cards`, `decks`, `deck-cards`, `wishlist`: normales CRUD, nur eigene Zeilen, `user` nie im Payload.
- **`PUT /api/<res>/<uuid>/`** = idempotenter Upsert (201 neu / 200 vorhanden); fremde UUID → 404; Dedup-Key-Konflikt anderer Zeile → 409; Validierungsfehler → 400.
- **`POST /api/<res>/bulk/`** = Liste mit `id` je Eintrag, upsert in einer Transaktion (alles oder nichts).
- `DELETE /api/collection-cards|wishlist/by-card/?game_id=<uuid>&card_id=…`
- Felder/Filter heißen **wie in Supabase/PostgREST** (`user_id`, `game_id`, `deck_id`, `card_id`; `user_id` read-only). Listen verlangen `?game_id=<uuid>` (400 sonst), optional `?card_id=`; `deck-cards` filtert `?deck_id=<id>[,<id>…]` und `?game_id=`. Pagination `limit/offset` (Default 1000, max 5000).
- `GET /me/`, `DELETE /me/` (löscht User samt Daten per Cascade). Gäste-Tokens → 401.

## Live-Befund Supabase (2026-12-02, read-only per Management-API geprüft)
- Tabellen/Spalten stimmen mit `core/models.py` überein. Datenmenge klein: 3.406 `collection_cards` (mtg 1.457 / yugioh 1.877 / pokemon 72), 24 Decks, 1.163 `deck_cards`, 0 Wunschlisten-Einträge.
- **1 echter User, Google-Login, kein Passwort-Hash** → Hash-Import (Phase 5) vorerst nicht nötig; nur beim Cutover relevant, falls Passwort-Accounts dazukommen.
- Vault: `gemini_api_key:<user_id>` (User-Secret, importieren) und `sync_scryfall_cards_bearer` (Infra für Sync-Job, **nicht** importieren). 1 Avatar (`<user_id>/avatar.jpeg`, ~0,5 MB).
- Kartenspiegel: `scryfall_cards` 178k Zeilen / 361 MB, `ygoprodeck_cards` 15k, `ygoprodeck_print_codes` 39k → für Phase 6 nicht über die Management-API kopieren, sondern per pg_dump/COPY oder direkt aus den Sync-Scripts (Scryfall-Bulk) befüllen.
- Tokens: Supabase signiert ES256, JWKS öffentlich (`/auth/v1/.well-known/jwks.json`).
