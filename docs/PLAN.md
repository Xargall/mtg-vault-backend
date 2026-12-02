# Django/DRF-Backend als paralleles Backup zu Supabase

## Context
Weniger Abhängigkeit von Supabase. Entscheidungen: **Dual-Write aus Angular**, Umfang **inkl. Auth/Invites/Secrets/Avatare**, **eigenes Repo** (`mtg-vault-backend`), erst **lokal per Docker Compose**. Supabase bleibt vorerst Source of Truth; Django ist Schatten-DB mit dem Ziel: **fällt Supabase aus, komme ich trotzdem an alle meine Karten** (Sammlung, Decks, Wunschliste, inkl. Kartennamen/Bilder). Später wird Django **primäre DB auf der NAS** – der Cutover selbst ist nicht Teil dieses Plans, aber alles wird dafür vorbereitet: Compose-Setup env-getrieben und NAS-portabel (Volumes für Postgres/Media, keine lokalen Pfade hartkodiert), Modelle/PKs 1:1 zu Supabase, damit der Umzug ein Daten-Dump statt Migration wird. Bis die NAS steht, läuft alles lokal.

Ist-Stand (erkundet): Angular spricht Supabase über `SupabaseService.client` (`core/services/supabase.service.ts`). Betroffene Services: `collection.service.ts`, `deck.service.ts`, `wishlist.service.ts`, `auth.service.ts` (Passwort/Google/Anonym, Avatar-Storage, `user_metadata`), `user-secrets.service.ts` (Vault-RPCs). Kein Realtime. Tabellen: `games, collection_cards, decks, deck_cards, wishlist, invite_codes, invite_redemptions, invited_users` + Vault + Storage-Bucket `avatars`. Schema-Quelle: `supabase/schema.sql`. RLS (`auth.uid() = user_id`) muss in DRF per Queryset-Filter nachgebaut werden.

## Phasen

**0 – Scaffold** (`mtg-vault-backend/`): Django + DRF, `django-environ`, `psycopg`, `django-cors-headers`, pytest-django; `docker-compose.yml` (django + postgres 16), `.env.example`, Healthcheck-Endpoint.

**1 – Modelle** (1:1 zu `schema.sql`, **gleiche UUIDs als PKs**, damit Sync idempotent ist):
- `User` (Custom, PK = Supabase-`auth.users.id`, `is_anonymous`, `provider`, `user_metadata` JSON, `password` = importierter bcrypt-Hash)
- `Game`, `CollectionCard` (Dedup-Constraint als `UniqueConstraint` mit `Coalesce(set_code,'')` wie Migration 042, `quantity > 0` Check), `Deck`, `DeckCard`, `WishlistItem`
- `InviteCode`, `InviteRedemption`, `InvitedUser`
- `UserSecret` (Wert mit Fernet verschlüsselt, Key aus Env) – Pendant zu Vault
- `Avatar` als `FileField` (Media-Volume)
- Kartendaten bleiben **nicht** in der DB (Projektkonvention: nur `card_id` + `game_id`).

**2 – Auth (nur Verifikation)**: `SupabaseJWTAuthentication` (DRF) prüft das Supabase-Access-Token (JWKS bzw. JWT-Secret aus Env), `get_or_create` des Users per `sub`. Angular loggt weiter über Supabase ein – kein neues Credential im Frontend. Eigener Login (SimpleJWT + Google-OAuth) ist Cutover-Thema; Voraussetzung dafür wird in Phase 5 mitgeschaffen (Hash-Import).

**3 – DRF-API**: `ModelViewSet`s mit `get_queryset().filter(user=request.user)` und Pflicht-`game`-Filter (Konvention „immer game_id“). Schreib-Endpoints sind **idempotent per Client-ID** (`PUT /collection-cards/{uuid}/` = upsert), weil Dual-Write erst nach Supabase-Erfolg sendet und dessen Row-ID mitgibt → Retries sind gefahrlos. Zusätzlich Bulk-Endpoint für `addCards`, Delete-by-`(game, card_id)` und Delete-Account (Pendant zu `delete_unprivileged_account`). Eigene Pagination statt Supabase-1000-Zeilen-Limit.

**4 – Angular Dual-Write**: kleiner `BackupSyncService` (nur wenn `environment.backupApiUrl` gesetzt = Feature-Flag). Muster: Supabase-Call zuerst → bei Erfolg Spiegel-Call, **fire-and-forget**, fehlgeschlagene Jobs in persistente Retry-Queue (localStorage/IndexedDB, wie `pendingItems`-Muster mit sessionStorage) mit Backoff. Django-Fehler dürfen die UX nie blockieren. In `collection.service.ts` (`upsertOne`, `updateEntry`, `deleteEntry`, Undo-Pfade), `deck.service.ts`, `wishlist.service.ts`, `auth.service.ts` (Profil/Avatar), `user-secrets.service.ts` einhängen. Anonyme Demo-Gäste werden **nicht** gespiegelt (Supabase löscht sie stündlich per cron).

**5 – Backfill & Reconcile** (nötig, da Dual-Write nur Neues erfasst): Management-Commands `import_from_supabase` (idempotente Upserts per UUID; Quelle: direkter DB-Zugriff bzw. Management-API-`database/query` – beides funktioniert laut Session-Notizen) und `reconcile` (Counts + Checksummen je User/Tabelle, Report der Abweichungen). Importiert auch:
  - **Passwörter**: Supabase-bcrypt-Hashes (`$2a$…`) → Django-`BCryptPasswordHasher`-Format (`bcrypt$$2a$…`), Google-Accounts ohne Passwort.
  - **Secrets**: `vault.decrypted_secrets` → Fernet.
  - **Avatare**: Storage-Objekte herunterladen.
  Danach regelmäßig als Drift-Korrektur (Cron/Compose-Service).

**6 – Karten-Mirrors (jetzt Pflicht, nicht optional)**: Für „trotzdem an alle Karten kommen“ braucht Django Namen/Bilder/Preise, und die App liest sie aus `scryfall_cards`/`ygoprodeck_cards`/`ygoprodeck_print_codes` (Supabase-Tabellen + RPCs `scryfall_cards_by_name`, `scryfall_cards_localized`, `match_yugioh_*`). Also: Modelle + Import (aus Supabase oder direkt aus den Sync-Scripts `scripts/sync-*.mjs`-Logik) und DRF-Endpoints als Gegenstück zu den RPCs (pg_trgm/fuzzystrmatch im Compose-Postgres aktivieren).

**7 – Read-Failover im Angular-Client (Flag)**: Wenn Supabase nicht erreichbar ist (Netzwerkfehler/5xx), liest der Client Sammlung/Decks/Wunschliste/Kartendaten aus der Django-API (nur lesen, „Offline-/Backup-Modus“-Hinweis, kein Schreiben ins Backup als Primär). Realistisch erst sinnvoll, wenn Django von unterwegs erreichbar ist, d. h. mit NAS + HTTPS/VPN; bis dahin nutzbar am Dev-Rechner.

## Tests / Verifikation
- Backend: pytest für Modelle (Dedup-Constraint inkl. NULL-`set_code`), Ownership-Isolation zwischen zwei Usern, JWT-Auth (gültig/abgelaufen/fremder Key), idempotentes PUT, Hash-Konvertierung (Login mit importiertem Hash).
- `docker compose up` → `/health`, dann `import_from_supabase` gegen Prod (read-only) und `reconcile` = 0 Abweichungen.
- Angular: Vitest für `BackupSyncService` (Queue, Retry, Flag aus); manuell im Browser: Karte hinzufügen/ändern/löschen → in Django-Admin sichtbar; Django-Container stoppen → App funktioniert, Queue füllt sich und leert sich nach Neustart.
- `tsc`/`ng build` bleiben grün.

## Offene Risiken
- **Dual-Write driftet** bei Queue-Verlust (Tab geschlossen) → Phase 5 Reconcile ist Pflicht, kein Nice-to-have.
- **Klartext-Secrets** (Gemini-Keys) gehen zusätzlich ans Django; nur mit Fernet-Key aus Env, nie im Repo. `*.env`-Dateien mit Service-Role/PAT liegen laut Notizen im Angular-Source-Tree – gehören nicht ins neue Repo.
- Passwort-Hash-Export braucht DB-Zugriff mit `auth`-Schema-Rechten (Service-Role reicht nicht über PostgREST).
- Edge-Function-Proxies (Moxfield, EDHREC, Gemini …) und Cron-Sync bleiben vorerst bei Supabase.


---

# Teil 2: Django wird Primärsystem (Supabase = warmes Backup)

**Ziel (Entscheidung 2026-12-02):** Das Backend läuft eigenständig auf der NAS und übernimmt ALLE Aufgaben von Supabase; Supabase bleibt als Backup. Die Phasen 0–7 (Backup + Read-Failover) sind die Grundlage.
**Entscheidungen:** Angular spricht Django über einen **eigenen Django-Client** (keine Supabase-kompatible Nachbildung). NAS-Erreichbarkeit (Cloudflare Tunnel / Portfreigabe / VPN) ist **offen** und muss vor Phase 13 entschieden werden. Es gibt nur 1 echten User → Datenmigration trivial, UUIDs bleiben identisch (kein Re-Mapping).

## Was Supabase heute tut → was Django braucht
| Supabase | Django |
|---|---|
| PostgREST Schreiben (insert/update/upsert/delete, Bulk, by-card) | vollständige Schreib-API (Teile aus Phase 3 vorhanden) |
| Auth: Google, Passwort, Demo (anonym), Invites, JWT | eigener Token-Aussteller (ES256 + JWKS), Google-ID-Token-Login, Passwort, Gast, Refresh/Logout |
| RPCs: `verify_invite_code`, `redeem_invite_for_current_user`, `delete_unprivileged_account`, `has_user_secret`, `set_user_secret` | Endpoints (delete/secrets teils vorhanden) |
| 7 Edge Functions: moxfield, edhrec, mtgo, scryfall, ygoprodeck-decks, commanderspellbook, gemini-ocr | Proxy-Views (Allowlists, Caching, Gemini-Key aus `UserSecret`) |
| Cron/GitHub-Actions: Scryfall-/YGOPRODeck-Sync, Gast-Cleanup | Scheduler-Container auf der NAS, Sync direkt von den Upstream-Quellen |
| Storage `avatars` | Auslieferung aus dem Media-Volume |

## Frontend-Architektur
Services greifen heute direkt auf `supabase.client` zu (`from`, `rpc`, `functions.invoke`, `auth`, `storage`). Neu: ein **Backend-Port** pro Domäne (Collection, Decks, Wishlist, Kartenkatalog/RPCs, Auth, Profil, Secrets, Proxies) mit zwei Implementierungen (`SupabaseBackend` = bestehender Code verschoben, `DjangoBackend`). Umschalter `environment.primaryBackend` + Failover-Richtung. Umbau schrittweise (Strangler), je Domäne ein Commit, Tests laufen gegen beide Implementierungen (Vertragstests). Der bisherige `failoverFetch` entfällt, sobald Django der primäre Client ist.

## Phasen
- **8 Schreib-API + RPCs vollständig** (Invite-Endpoints, Account löschen, Secrets, Bulk, by-card); Vertragstests.
- **9 Auth** (kritischer Pfad): eigener ES256-Schlüssel + JWKS, `/auth/login`, `/auth/google` (Google-ID-Token via Google Identity Services, serverseitig geprüft), `/auth/guest`, `/auth/refresh`, `/auth/logout` (Refresh-Tokens gehasht). **Übergangszeit: Django akzeptiert Supabase- UND eigene Tokens**, gleiche User-UUIDs → nahtloser Wechsel.
- **10 Edge Functions → Django** (7 Proxies).
- **11 Scheduler**: Karten-Sync direkt von Scryfall/YGOPRODeck (Logik aus `scripts/sync-*.mjs`), Gast-Cleanup, `reconcile`, DB-Backup.
- **12 Avatare** aus dem Media-Volume.
- **13 NAS-Betrieb**: Compose-Stack, HTTPS/Reverse-Proxy, Erreichbarkeit (offen), CORS, Postgres-Backups, Monitoring, Update-Prozess.
- **14 Cutover + Umkehr**: Einfrieren, finaler `reconcile`, Flag umlegen; Django → Supabase als Spiegel (Outbox/periodischer Push mit schreibfähigem Supabase-Zugang), Failover dreht die Richtung (Supabase springt nur lesend ein).

## Risiken / offene Punkte
- Auth ist der Langläufer (Google-Flow, Token-Rotation, Gast-Login, Sicherheit). Nicht selbst Kryptografie erfinden: bewährte Bibliotheken (PyJWT, google-auth).
- Cutover erst, wenn Django mit HTTPS erreichbar ist und Backups verifiziert wiederhergestellt wurden.
- Für den Rückwärts-Spiegel nach Supabase braucht die NAS ein Schreib-Credential (Service-Role-Key) → Secret nur in der NAS-`.env`, nie im Repo.
- Edge Functions mit externen Abhängigkeiten (Moxfield-Header, Gemini) brauchen jeweils Live-Verifikation.
