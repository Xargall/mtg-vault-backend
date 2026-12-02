# Django/DRF backend as a parallel backup to Supabase

## Context
Less dependence on Supabase. Decisions: **dual-write from Angular**, scope **including auth/invites/secrets/avatars**, **own repo** (`mtg-vault-backend`), first **local via Docker Compose**. Supabase stays the source of truth for now; Django is a shadow DB with the goal: **if Supabase goes down, I can still reach all my cards** (collection, decks, wishlist, incl. card names/images). Later Django becomes the **primary DB on the NAS** – the cutover itself is not part of this plan, but everything is prepared for it: env-driven, NAS-portable Compose setup (volumes for Postgres/media, no hard-coded local paths), models/PKs 1:1 to Supabase so the move is a data dump instead of a migration. Until the NAS exists, everything runs locally.

Current state (explored): Angular talks to Supabase through `SupabaseService.client` (`core/services/supabase.service.ts`). Affected services: `collection.service.ts`, `deck.service.ts`, `wishlist.service.ts`, `auth.service.ts` (password/Google/anonymous, avatar storage, `user_metadata`), `user-secrets.service.ts` (Vault RPCs). No realtime. Tables: `games, collection_cards, decks, deck_cards, wishlist, invite_codes, invite_redemptions, invited_users` + Vault + storage bucket `avatars`. Schema source: `supabase/schema.sql`. RLS (`auth.uid() = user_id`) has to be rebuilt in DRF via queryset filters.

## Phases

**0 – Scaffold** (`mtg-vault-backend/`): Django + DRF, `django-environ`, `psycopg`, `django-cors-headers`, pytest-django; `docker-compose.yml` (django + postgres 16), `.env.example`, health check endpoint.

**1 – Models** (1:1 to `schema.sql`, **same UUIDs as PKs** so the sync is idempotent):
- `User` (custom, PK = Supabase `auth.users.id`, `is_anonymous`, `provider`, `user_metadata` JSON, `password` = imported bcrypt hash)
- `Game`, `CollectionCard` (dedup constraint as `UniqueConstraint` with `Coalesce(set_code,'')` like migration 042, `quantity > 0` check), `Deck`, `DeckCard`, `WishlistItem`
- `InviteCode`, `InviteRedemption`, `InvitedUser`
- `UserSecret` (value encrypted with Fernet, key from env) – counterpart to Vault
- `Avatar` as a `FileField` (media volume)
- Card data is **not** stored in the DB (project convention: only `card_id` + `game_id`).

**2 – Auth (verification only)**: `SupabaseJWTAuthentication` (DRF) verifies the Supabase access token (JWKS or JWT secret from env), `get_or_create` of the user by `sub`. Angular keeps signing in through Supabase – no new credential in the frontend. Own login (SimpleJWT + Google OAuth) is a cutover topic; the prerequisite for it is created in phase 5 (hash import).

**3 – DRF API**: `ModelViewSet`s with `get_queryset().filter(user=request.user)` and a mandatory `game` filter (convention "always game_id"). Write endpoints are **idempotent by client ID** (`PUT /collection-cards/{uuid}/` = upsert), because the dual-write only sends after Supabase succeeded and passes along its row ID → retries are harmless. Additionally a bulk endpoint for `addCards`, delete by `(game, card_id)` and delete account (counterpart to `delete_unprivileged_account`). Own pagination instead of Supabase's 1000-row limit.

**4 – Angular dual-write**: small `BackupSyncService` (only when `environment.backupApiUrl` is set = feature flag). Pattern: Supabase call first → on success the mirror call, **fire-and-forget**, failed jobs go into a persistent retry queue (localStorage/IndexedDB, like the `pendingItems` pattern with sessionStorage) with backoff. Django errors must never block the UX. Hook into `collection.service.ts` (`upsertOne`, `updateEntry`, `deleteEntry`, undo paths), `deck.service.ts`, `wishlist.service.ts`, `auth.service.ts` (profile/avatar), `user-secrets.service.ts`. Anonymous demo guests are **not** mirrored (Supabase deletes them hourly via cron).

**5 – Backfill & reconcile** (needed because the dual-write only captures new data): management commands `import_from_supabase` (idempotent upserts by UUID; source: direct DB access or management API `database/query` – both work according to session notes) and `reconcile` (counts + checksums per user/table, report of the differences). Also imports:
  - **Passwords**: Supabase bcrypt hashes (`$2a$…`) → Django `BCryptPasswordHasher` format (`bcrypt$$2a$…`), Google accounts without a password.
  - **Secrets**: `vault.decrypted_secrets` → Fernet.
  - **Avatars**: download the storage objects.
  Afterwards regularly as drift correction (cron/Compose service).

**6 – Card mirrors (now mandatory, not optional)**: To "still reach all cards", Django needs names/images/prices, and the app reads them from `scryfall_cards`/`ygoprodeck_cards`/`ygoprodeck_print_codes` (Supabase tables + RPCs `scryfall_cards_by_name`, `scryfall_cards_localized`, `match_yugioh_*`). So: models + import (from Supabase or directly from the logic of the sync scripts `scripts/sync-*.mjs`) and DRF endpoints as counterparts to the RPCs (enable pg_trgm/fuzzystrmatch in the Compose Postgres).

**7 – Read failover in the Angular client (flag)**: When Supabase is unreachable (network error/5xx), the client reads collection/decks/wishlist/card data from the Django API (read-only, "offline/backup mode" notice, no writing to the backup as primary). Realistically only useful once Django is reachable from outside, i.e. with NAS + HTTPS/VPN; until then usable on the dev machine.

## Tests / verification
- Backend: pytest for models (dedup constraint incl. NULL `set_code`), ownership isolation between two users, JWT auth (valid/expired/foreign key), idempotent PUT, hash conversion (sign-in with an imported hash).
- `docker compose up` → `/health`, then `import_from_supabase` against prod (read-only) and `reconcile` = 0 differences.
- Angular: Vitest for `BackupSyncService` (queue, retry, flag off); manually in the browser: add/change/delete a card → visible in the Django admin; stop the Django container → app keeps working, the queue fills and drains after a restart.
- `tsc`/`ng build` stay green.

## Open risks
- **Dual-write drifts** when the queue is lost (tab closed) → phase 5 reconcile is mandatory, not a nice-to-have.
- **Plaintext secrets** (Gemini keys) additionally go to Django; only with a Fernet key from env, never in the repo. `*.env` files with service role/PAT are, per notes, located in the Angular source tree – they do not belong into the new repo.
- Password hash export needs DB access with `auth` schema rights (the service role is not enough via PostgREST).
- Edge function proxies (Moxfield, EDHREC, Gemini …) and the cron sync stay at Supabase for now.


---

# Part 2: Django becomes the primary system (Supabase = warm backup)

**Goal (decision 2026-12-02):** The backend runs standalone on the NAS and takes over ALL tasks of Supabase; Supabase stays as the backup. Phases 0–7 (backup + read failover) are the foundation.
**Decisions:** Angular talks to Django through an **own Django client** (no Supabase-compatible emulation). NAS reachability (Cloudflare Tunnel / port forwarding / VPN) is **open** and has to be decided before phase 13. There is only 1 real user → data migration is trivial, UUIDs stay identical (no re-mapping).

## What Supabase does today → what Django needs
| Supabase | Django |
|---|---|
| PostgREST writes (insert/update/upsert/delete, bulk, by-card) | complete write API (parts exist from phase 3) |
| Auth: Google, password, demo (anonymous), invites, JWT | own token issuer (ES256 + JWKS), Google ID token login, password, guest, refresh/logout |
| RPCs: `verify_invite_code`, `redeem_invite_for_current_user`, `delete_unprivileged_account`, `has_user_secret`, `set_user_secret` | endpoints (delete/secrets partly exist) |
| 7 edge functions: moxfield, edhrec, mtgo, scryfall, ygoprodeck-decks, commanderspellbook, gemini-ocr | proxy views (allowlists, caching, Gemini key from `UserSecret`) |
| Cron/GitHub Actions: Scryfall/YGOPRODeck sync, guest cleanup | scheduler container on the NAS, sync straight from the upstream sources |
| Storage `avatars` | serving from the media volume |

## Frontend architecture
Services access `supabase.client` directly today (`from`, `rpc`, `functions.invoke`, `auth`, `storage`). New: one **backend port** per domain (collection, decks, wishlist, card catalog/RPCs, auth, profile, secrets, proxies) with two implementations (`SupabaseBackend` = existing code moved, `DjangoBackend`). Switch `environment.primaryBackend` + failover direction. Refactor step by step (strangler), one commit per domain, tests run against both implementations (contract tests). The former `failoverFetch` goes away once Django is the primary client.

## Phases
- **8 Complete write API + RPCs** (invite endpoints, delete account, secrets, bulk, by-card); contract tests.
- **9 Auth** (critical path): own ES256 key + JWKS, `/auth/login`, `/auth/google` (Google ID token via Google Identity Services, verified server-side), `/auth/guest`, `/auth/refresh`, `/auth/logout` (refresh tokens hashed). **Transition period: Django accepts Supabase AND own tokens**, same user UUIDs → seamless switch.
- **10 Edge functions → Django** (7 proxies).
- **11 Scheduler**: card sync straight from Scryfall/YGOPRODeck (logic from `scripts/sync-*.mjs`), guest cleanup, `reconcile`, DB backup.
- **12 Avatars** from the media volume.
- **13 NAS operation**: Compose stack, HTTPS/reverse proxy, reachability (open), CORS, Postgres backups, monitoring, update process.
- **14 Cutover + reversal**: freeze, final `reconcile`, flip the flag; Django → Supabase as a mirror (outbox/periodic push with a write-capable Supabase credential), failover flips the direction (Supabase only steps in read-only).

## Risks / open points
- Auth is the long runner (Google flow, token rotation, guest login, security). Do not invent cryptography: proven libraries (PyJWT, google-auth).
- Cutover only once Django is reachable via HTTPS and backups have been verified as restorable.
- For the reverse mirror to Supabase the NAS needs a write credential (service role key) → secret only in the NAS `.env`, never in the repo.
- Edge functions with external dependencies (Moxfield header, Gemini) each need live verification.
