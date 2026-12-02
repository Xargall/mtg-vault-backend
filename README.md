# MTG Vault Backend

Django/DRF backend for the Angular PWA **MTG Vault → TCG Collector**. It holds the collection, decks, wishlist,
the card data mirrors (Scryfall, YGOPRODeck), its own sign-in and the proxy endpoints for external services.
Goal: run on a server of your own (NAS) and take over the tasks of Supabase; Supabase then serves as the backup.

These instructions apply to **Windows, Linux and macOS** – only Docker is required.

## Requirements

- [Docker](https://docs.docker.com/get-docker/) with Compose v2 (Docker Desktop on Windows/macOS, Docker Engine on Linux)
- Git
- Python is **not** needed on the host, everything runs in the container

Check: `docker compose version`

## Quick start

The commands work identically in Bash, PowerShell and CMD.

```bash
git clone <repo-url> mtg-vault-backend
cd mtg-vault-backend
```

1. Create the configuration: copy `.env.example` to `.env`
   - Linux/macOS: `cp .env.example .env`
   - Windows (PowerShell): `Copy-Item .env.example .env`
2. Set at least these in `.env`: `POSTGRES_PASSWORD`, `DJANGO_SECRET_KEY`, `FERNET_KEY`, `AUTH_SIGNING_KEY` (see below for how to generate them).
3. Start:

```bash
docker compose up -d --build
```

4. Check: <http://localhost:8000/health/> returns `ok`.

Database migrations run automatically on startup.

### Generating keys

Everything runs in a container, no local Python installation needed:

```bash
# FERNET_KEY (encrypts stored user secrets, e.g. the Gemini key)
docker compose run --rm web python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"

# AUTH_SIGNING_KEY (signs the access tokens; goes into .env as a value)
docker compose run --rm -e AUTH_SIGNING_KEY=x web python manage.py generate_auth_key

# DJANGO_SECRET_KEY
docker compose run --rm web python -c "import secrets; print(secrets.token_urlsafe(50))"
```

`.env` contains secrets: **never commit it** (it is in `.gitignore`) and protect it with `chmod 600 .env` on Linux/macOS.
A lost `FERNET_KEY`/`AUTH_SIGNING_KEY` makes stored secrets or issued tokens unusable – back them up.

## Configuration (`.env`)

| Variable | Required | Meaning |
| --- | --- | --- |
| `POSTGRES_PASSWORD` | yes | Database password |
| `DJANGO_SECRET_KEY` | yes | Django secret |
| `DJANGO_DEBUG` | no | `true` for development only, `false` in production |
| `DJANGO_ALLOWED_HOSTS` | yes in production | Comma-separated host names |
| `CORS_ALLOWED_ORIGINS` | yes | Allowed frontend origins, e.g. `http://localhost:4200` |
| `FERNET_KEY` | yes | Key for encrypted user secrets |
| `AUTH_SIGNING_KEY` | yes | Signing key (ES256) of the own sign-in |
| `GOOGLE_CLIENT_ID` | no | Enables "Sign in with Google" |
| `ACCEPT_SUPABASE_TOKENS` | no | `true` = additionally accept Supabase tokens (transition period) |
| `SUPABASE_URL` | no | Source for JWKS/import during the transition period |
| `MOXFIELD_USER_AGENT` | no | User agent granted by Moxfield, **secret** |
| `GEMINI_API_KEY` | no | Shared fallback key for card recognition |
| `SCHEDULER_JOBS` | no | Comma-separated job names; empty = all (see "Scheduler") |
| `NUM_PROXIES` | no | Number of upstream proxies (default `0`; `1` behind a tunnel/reverse proxy) – otherwise rate limits count the proxy IP |
| `BEHIND_TLS_PROXY` | no | `true` behind an HTTPS proxy: secure cookies, HSTS, `X-Forwarded-Proto` |
| `CSRF_TRUSTED_ORIGINS` | no | Only needed with admin/proxy, e.g. `https://api.example.com` |
| `ENABLE_ADMIN` | no | Django admin at `/admin/` (default: only with `DJANGO_DEBUG=true`) |
| `BACKUP_PATH` | no | Host folder for backups (Windows `C:\\backups`, Linux `/srv/mtg-backups`) instead of a Docker volume |
| `GUEST_MAX_AGE_HOURS` | no | Lifetime of guest accounts, default `24` |
| `BACKUP_KEEP` | no | Number of DB backups to keep, default `7` |
| `WEB_PORT` | no | Host port (default `8000`) |
| `SUPABASE_PAT` | no | Supabase access token for import/sync/mirroring; pass it only when needed, never commit it |
| `SUPABASE_PUSH` | no | `true` = job `push_supabase` mirrors Django to Supabase (default `false`) |
| `SUPABASE_PUSH_DELETE` | no | `true` = the push job also deletes rows in Supabase that were deleted in Django |

All data lives in named Docker volumes (`pgdata`, `media`, `backups`) – no fixed host paths, so it behaves the same on every system.

## Tests

```bash
docker compose run --rm web pytest -q
```

After code changes rebuild the image (the code is not mounted): `docker compose build web`.

## Key endpoints

| Area | Path |
| --- | --- |
| Health | `GET /health/` |
| Sign-in | `POST /auth/password/signup/`, `/auth/password/login/`, `/auth/google/`, `/auth/guest/`, `/auth/refresh/`, `/auth/logout/`, `GET /auth/jwks.json` |
| Profile | `/me/`, `/me/avatar/` (PUT/DELETE), `/me/secrets/<name>/` |
| Avatar (public) | `GET /avatars/<user-id>/` |
| Data (own rows only) | `/api/collection-cards/`, `/api/decks/`, `/api/deck-cards/`, `/api/wishlist/` |
| Card data | `/api/scryfall-cards/`, `/api/ygoprodeck-cards/`, `/api/rpc/...` |
| Proxies (signed in) | `/api/proxy/{edhrec,commanderspellbook,moxfield,ygoprodeck-decks,mtgo,gemini}/`, `/api/proxy/scryfall/<path>`, `/api/proxy/scryfall-bulk/<path>` |

All endpoints except health, sign-in and JWKS require `Authorization: Bearer <token>`.

## Management commands

Always run as `docker compose run --rm web python manage.py <command>`:

| Command | Purpose |
| --- | --- |
| `import_from_supabase` | Import user data from Supabase once / idempotently |
| `reconcile` | Compare Supabase ↔ Django, reports differences |
| `push_to_supabase` | The other way round: Django → Supabase (user data only). Without `--apply` it only prints a plan; `--delete` removes rows that exist only in Supabase (needs `-e SUPABASE_PAT=…` with write permission) |
| `sync_cards` | Refresh the card data mirror (needs `-e SUPABASE_PAT=…`, never commit it) |
| `generate_auth_key` | Generate the signing key |
| `snapshot [--output file] [--compare file]` | Create checksums of all user data and avatars, or compare against an earlier state |
| `restore_backup --yes [--file …]` | Restore a backup (overwrites the database!) |
| `run_job <name>` | Run one scheduler job immediately |
| `run_scheduler [--once]` | Start the scheduler (runs in Compose as the `scheduler` service) |

## Scheduler

The Compose service `scheduler` runs recurring jobs; the state (last run, success, message) is kept in the `JobRun` table.
Failed jobs are retried after at most 1 hour. A job error never stops the scheduler.

| Job | Interval | Purpose |
| --- | --- | --- |
| `cleanup_guests` | 1 h | Delete guest accounts with their data (older than `GUEST_MAX_AGE_HOURS`) |
| `cleanup_tokens` | 6 h | Remove expired refresh tokens |
| `backup_db` | 24 h | `pg_dump` to the `backups` volume (without the rebuildable card tables) plus `mtgvault-media-*.tar.gz` with the avatars; keeps `BACKUP_KEEP` files of each |
| `sync_mtg` | 24 h | Import the Scryfall bulk data (EN/DE) directly from Scryfall |
| `sync_ygo` | 24 h | YGOPRODeck cards and print codes (about 10 minutes because of ~1000 set requests) |
| `reconcile` | 24 h | Report only against Supabase (only with `SUPABASE_PAT`, changes nothing) |
| `push_supabase` | 1 h | Mirrors Django to Supabase; off while `SUPABASE_PUSH=false` (only useful once Django leads) |

View the status: `docker compose logs scheduler`. Test a single job: `docker compose run --rm web python manage.py run_job backup_db`.

### Restoring a backup

Backups are in the `backups` volume (`mtgvault-YYYYMMDD-HHMMSS.dump` for the database, `mtgvault-media-….tar.gz` for avatars; readable by the owner only). To restore avatars, extract the archive into the `media` volume at `/app/media`. They contain accounts and
encrypted secrets, but **not** the card tables – reload those after the restore (`run_job sync_mtg`, `run_job sync_ygo`).
Copy backups to another medium regularly; a volume on the same device does not protect against a device failure.

## Moving to another machine / a NAS

Tested with a fresh Compose project (4,608 records and avatars identical). Procedure, the same in all shells:

1. **Old system:** `docker compose exec web python manage.py snapshot --output /backups/snapshot.json`, then `docker compose exec scheduler python manage.py run_job backup_db`.
2. **New system:** clone the repo and take the **identical `.env`** with you – `FERNET_KEY` (otherwise stored secrets are unreadable) and `AUTH_SIGNING_KEY` (otherwise all tokens become invalid). Optionally set `BACKUP_PATH` to a folder.
3. Copy the files `mtgvault-*.dump`, `mtgvault-media-*.tar.gz` and `snapshot.json` into the backup folder or the `backups` volume of the new system.
4. `docker compose up -d db`, then `docker compose run --rm web python manage.py restore_backup --yes`.
5. Verify: `docker compose run --rm web python manage.py snapshot --compare /backups/snapshot.json` reports "Identical".
6. `docker compose up -d`, then reload the cards: `docker compose exec scheduler python manage.py run_job sync_mtg` and `… run_job sync_ygo` (the card tables are not part of the backup).

## Running behind a proxy

For Caddy, Cloudflare Tunnel and the like: set `NUM_PROXIES=1`, `BEHIND_TLS_PROXY=true`, and `DJANGO_ALLOWED_HOSTS` and `CORS_ALLOWED_ORIGINS` to the real addresses. With `DJANGO_DEBUG=false` the backend only starts with a strong `DJANGO_SECRET_KEY` (at least 32 characters). The containers run without root privileges and have health checks; the database is not published to the outside.

## Windows notes

- Use Docker Desktop with the WSL2 backend.
- Line endings: clone the repo with `git config core.autocrlf input`, otherwise shell scripts in the container can fail on CRLF.
- When mounting directories in PowerShell use `${PWD}` instead of `$PWD`.

## Project structure

- `config/` – Django settings and URL routing
- `core/` – models, API, sign-in, proxies, card sync, tests
- `docs/PLAN.md` – roadmap (phases up to moving from Supabase to this backend)
- `docs/OPEN-TESTS.md` – collected tests that are still open
- `CLAUDE.md` – project notes for AI-assisted development

## Running on a NAS / server

In preparation (phase 13): HTTPS, backups, monitoring. Until then: `DJANGO_DEBUG=false`, strong secrets,
do not expose the port to the internet unprotected.
