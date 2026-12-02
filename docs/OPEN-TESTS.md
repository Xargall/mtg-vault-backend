# Open tests (to be worked through at the end, before/with phase 14)

Collected 2026-12-02. Tick items off when done; add new items here.

## Proxies (phase 10)
- [ ] Moxfield live (search + single deck): needs `MOXFIELD_USER_AGENT` in `.env`; also check that the UA appears in no response/log
- [x] Scryfall bulk download live (`/api/proxy/scryfall-bulk/...`): size, streaming, no Content-Disposition, Safari/iOS fetch — 2026-12-02 backend/curl: 81 MB streamed in ~1 s, no Content-Disposition, immutable cache header, 401 without login, traversal rejected; Safari/iOS fetch and the browser path are still open
- [ ] Gemini with a real image and a real key (user key from `UserSecret` and the shared fallback), all three games (mtg/yugioh/pokemon)
- [x] MTGO: check the event detail page live as soon as the listing page shows "challenge" events again (currently only leagues/last chance) — 2026-12-02: listing shows challenge events again, event detail returns 32 decks
- [ ] Moxfield rate limit (≤1 req/s) across several gunicorn workers (currently per process only)
- [ ] Gemini throttle (30/min) and image size limit under real load

## Auth (phase 9)
- [ ] Google sign-in in Django mode (Google Identity Services, `environment.googleClientId`, invite token flow) and in Supabase mode (unchanged)
- [ ] Google sign-in end to end (needs `GOOGLE_CLIENT_ID` + allowed origins in the Google Cloud project)
- [ ] Password reset / email confirmation (needs SMTP, does not exist yet)
- [ ] Browser test with the Angular Django client: sign-in (password/guest), background refresh, two tabs at once (refresh rotation), logout, invite code, delete account

## Data / sync (phases 5–8, 11)
- [ ] Live comparison of the write contracts against real data (phase 14)
- [ ] Watch the scheduler over several days: daily rhythm, retry after failure, restart in the middle of a job, memory use of the Scryfall sync (~570 MB measured)
- [ ] Actually restore a backup (`pg_restore` into a fresh DB, then check sign-in + data); also copy backups to another medium
- [ ] `reconcile` job with `SUPABASE_PAT` set in the scheduler container (currently skipped)
- [ ] Scryfall sync: provoke the abort behavior with an incomplete source (90 % delete guard) using real data
- [x] Check guest cleanup with real guest accounts incl. data (cascade) and token cleanup after expiry — 2026-12-02: 6 aged guests with cards/decks/refresh tokens removed by cascade, real user and 3,406 rows untouched; token cleanup removes only tokens expired >1 day
- [ ] Gemini key in the backup: only present after saving again, verify the restore
- [ ] Avatars in the browser through the real app: upload, display via `<img>` (CORS/origin, HTTPS), cache busting with `?v=`; restore the media archive; remove the test avatar `avatar.jpg` in the Supabase bucket (user)

## Frontend in Django mode (14b)
- [x] Through the UI (not just the demo seed): add card / change quantity / undo, delete a deck with and without returning cards (reduceQuantities), deck release, edit/delete wishlist, deck import and recommendations — 2026-12-02 browser, guest in Django mode: quantity autosave, deck delete with and without returning cards (cascade + reduceQuantities verified in the DB), wishlist priority/notes/remove/undo; still open: add-card dialog, deck release, deck import and recommendations
- [x] Large datasets: collection >1000 rows (paged reads), deck with >40 card IDs on delete/release (chunked requests) — 2026-12-02: collection with 1,577 MTG rows shows 1,737 cards in the UI = DB; the chunked >40 card IDs path was not hit (demo decks have ~21 distinct cards)
- [x] Two tabs signed in at the same time (refresh rotation), backend restart while the app is open — 2026-12-02: both tabs reloaded with a nearly expired session -> exactly one rotation, no chain revocation, both stay signed in; backend restart (3 s) with the session surviving; a restart while the app is open without reload was not covered

## Proxies in Django mode (14c)
- [ ] Gemini image recognition with a real key (scanner) and "test key" with a valid key; saving the key through the UI
- [ ] Moxfield, MTGO, Commander Spellbook, YGO deck browser from the dialogs
- [ ] Scryfall bulk download (`mtg-bulk-data`) via `/api/proxy/scryfall-bulk/` in Django mode; card search with word-boundary hits (`imatch`)
- [ ] Yu-Gi-Oh! search / set codes (RPCs `match_yugioh_*`) in Django mode

## Failover / cutover (phases 13–14)
- [ ] Read failover with a blocked Supabase under real conditions (NAS, HTTPS)
- [ ] Reverse Django → Supabase mirror with a write-capable credential (a long-lived one, not the 7-day PAT); flip the failover direction
- [ ] `ACCEPT_SUPABASE_TOKENS=false`: old tokens are rejected, own ones work
- [ ] Repeat the move rehearsal on the real target (NAS/other machine, different CPU architecture?); check the Windows/macOS Docker Desktop bind mount for `BACKUP_PATH` (uid 1000 permissions)
- [ ] Restore with a real, complete dataset of several users (so far 1 user + guest)
- [ ] Reachability from outside (tunnel/VPN/port forwarding, not decided yet), CORS, `NUM_PROXIES`
- [ ] Test row `99999999-9999-9999-9999-999999999999` (`card_id` `push-test-card`) in `public.wishlist` in Supabase is left on purpose from the reverse-mirror write test; remove it at the end

## README / platforms
- [ ] Run through the README quick start on a fresh Windows (Docker Desktop/WSL2) and macOS; run the key commands
- [ ] Fresh Linux start with only `.env.example` + README (no prior knowledge)

## Frontend (Angular)
- [ ] Cleanup: remove `http://localhost:4200/**` from the Supabase redirect list, stop `ng serve`/containers
