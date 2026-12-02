"""Recurring jobs + a simple scheduler (no Celery/cron needed: one process, state in the DB)."""
import logging
import os
import subprocess
import tarfile
import time
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.db import connection
from django.utils import timezone

from .models import JobRun, RefreshToken, User

log = logging.getLogger("scheduler")
BACKUP_DIR = Path(os.environ.get("BACKUP_DIR", settings.BASE_DIR / "backups"))
# Card mirrors can be rebuilt at any time via sync_cards_upstream -> not included in the backup (361 MB+)
BACKUP_SKIP_DATA = ["core_scryfallcard", "core_ygocard", "core_ygoprintcode"]


def cleanup_guests(max_age_hours: int | None = None) -> str:
    """Delete guest accounts with their data (counterpart to the hourly Supabase cron)."""
    hours = settings.GUEST_MAX_AGE_HOURS if max_age_hours is None else max_age_hours
    n = User.objects.filter(is_guest=True, created_at__lt=timezone.now() - timedelta(hours=hours)).delete()[0]
    return f"{n} objects (guest accounts + data) deleted"


def cleanup_tokens() -> str:
    """Remove expired refresh tokens; only 1 day after expiry so that reuse is still detected."""
    n = RefreshToken.objects.filter(expires_at__lt=timezone.now() - timedelta(days=1)).delete()[0]
    return f"{n} refresh tokens deleted"


def backup_db(keep: int | None = None) -> str:
    """pg_dump (custom format) into BACKUP_DIR; the last `keep` files are kept. Postgres only."""
    db = connection.settings_dict
    if "postgresql" not in db["ENGINE"]:
        raise RuntimeError("backup_db braucht Postgres")
    keep = settings.BACKUP_KEEP if keep is None else keep
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    target = BACKUP_DIR / f"mtgvault-{timezone.now():%Y%m%d-%H%M%S}.dump"
    cmd = ["pg_dump", "-Fc", "-h", db["HOST"] or "localhost", "-p", str(db["PORT"] or 5432), "-U", db["USER"],
           "-f", str(target), *[a for t in BACKUP_SKIP_DATA for a in ("--exclude-table-data", t)], db["NAME"]]
    res = subprocess.run(cmd, env={**os.environ, "PGPASSWORD": db["PASSWORD"]}, capture_output=True, text=True, timeout=3600)
    if res.returncode:
        target.unlink(missing_ok=True)
        raise RuntimeError(f"pg_dump failed: {res.stderr.strip()[:300]}")
    target.chmod(0o600)  # contains accounts and encrypted secrets
    media = _backup_media(keep)
    for old in sorted(BACKUP_DIR.glob("mtgvault-*.dump"))[:-keep]:
        old.unlink()
    return f"{target.name} ({target.stat().st_size // 1024} KiB), {media}"


def _backup_media(keep: int) -> str:
    """Avatars live in the media volume, not in the DB - back them up separately as tar.gz (same rotation)."""
    root = Path(settings.MEDIA_ROOT)
    files = [p for p in root.rglob("*") if p.is_file()] if root.exists() else []
    if not files:
        return "no media"
    target = BACKUP_DIR / f"mtgvault-media-{timezone.now():%Y%m%d-%H%M%S}.tar.gz"
    with tarfile.open(target, "w:gz") as tar:
        tar.add(root, arcname="media")
    target.chmod(0o600)
    for old in sorted(BACKUP_DIR.glob("mtgvault-media-*.tar.gz"))[:-keep]:
        old.unlink()
    return f"{target.name} ({len(files)} Dateien)"


def sync_mtg() -> str:
    from .upstream_sync import sync_scryfall
    return str(sync_scryfall())


def sync_ygo() -> str:
    from .upstream_sync import sync_ygoprodeck
    return str(sync_ygoprodeck())


def reconcile_report() -> str:
    """Report only (never --fix): after the cutover, syncing to Supabase would be the wrong direction."""
    from .supabase_sync import SourceError, SupabaseSource, run
    if not settings.SUPABASE_PAT:
        return "skipped (no SUPABASE_PAT)"
    try:
        results = run(SupabaseSource(settings.SUPABASE_URL, settings.SUPABASE_PAT), apply=False)
    except SourceError as e:
        raise RuntimeError(str(e))
    dirty = [r.name for r in results if not r.clean]
    if dirty:
        raise RuntimeError(f"Differences in: {', '.join(dirty)}")
    return "no differences"


def push_supabase() -> str:
    """Reverse mirroring (phase 14d): Django leads, Supabase stays up to date as the backup. Off while SUPABASE_PUSH=false."""
    from .supabase_push import push
    from .supabase_sync import SourceError, SupabaseSource
    if not (settings.SUPABASE_PUSH and settings.SUPABASE_PAT):
        return "skipped (SUPABASE_PUSH off or no access)"
    try:
        results = push(SupabaseSource(settings.SUPABASE_URL, settings.SUPABASE_PAT), apply=True, delete=settings.SUPABASE_PUSH_DELETE)
    except SourceError as e:
        raise RuntimeError(str(e))
    return "; ".join(f"{r.name}: +{len(r.missing)} ~{len(r.changed)} -{len(r.extra)}" for r in results)


H = 3600
# name -> (interval in s, function); card syncs are heavy and therefore only run daily
JOBS = {
    "cleanup_guests": (H, cleanup_guests),
    "cleanup_tokens": (6 * H, cleanup_tokens),
    "backup_db": (24 * H, backup_db),
    "sync_mtg": (24 * H, sync_mtg),
    "sync_ygo": (24 * H, sync_ygo),
    "reconcile": (24 * H, reconcile_report),
    "push_supabase": (H, push_supabase),
}


def enabled_jobs() -> list[str]:
    wanted = settings.SCHEDULER_JOBS
    return [n for n in JOBS if not wanted or n in wanted]


def run_job(name: str) -> bool:
    _, fn = JOBS[name]
    row, _ = JobRun.objects.get_or_create(name=name)
    row.last_started, row.running = timezone.now(), True
    row.save(update_fields=["last_started", "running"])
    try:
        row.message, row.ok = str(fn())[:2000], True
    except Exception as e:  # a broken job must never stop the scheduler
        log.exception("Job %s failed", name)
        row.message, row.ok = f"{type(e).__name__}: {e}"[:2000], False
    row.last_finished, row.running = timezone.now(), False
    row.save()
    return row.ok


def due(name: str, now=None) -> bool:
    now = now or timezone.now()
    row = JobRun.objects.filter(name=name).first()
    if not row or not row.last_finished:
        return True
    # failure: retry after at most 1 h instead of only on the next day
    interval = JOBS[name][0] if row.ok else min(JOBS[name][0], H)
    return now - row.last_finished >= timedelta(seconds=interval)


def tick() -> list[str]:
    """Run all due jobs once; returns the names that ran."""
    ran = []
    for name in enabled_jobs():
        if due(name):
            run_job(name)
            ran.append(name)
    return ran


def loop(poll_seconds: int = 60):
    # on startup, reset "running" rows left behind (crash in the middle of a job)
    JobRun.objects.filter(running=True).update(running=False, ok=False, message="abgebrochen (Neustart)")
    log.info("Scheduler aktiv: %s", ", ".join(enabled_jobs()))
    while True:
        tick()
        time.sleep(poll_seconds)
