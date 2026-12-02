import subprocess
import sys

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from core import snapshot
from core.models import Deck, Game, User

pytestmark = pytest.mark.django_db


def test_snapshot_detects_changes_and_ignores_card_mirrors(tmp_path):
    u = User.objects.create_user("a@example.com")
    game = Game.objects.first()
    before = snapshot.take()
    assert snapshot.diff(before, snapshot.take()) == []
    Deck.objects.create(user=u, game=game, name="D")
    problems = snapshot.diff(before, snapshot.take())
    assert any(p.startswith("tables/Deck") for p in problems)
    assert "ScryfallCard" in before["info"] and "ScryfallCard" not in before["tables"]


def test_snapshot_compare_command_exit_codes(tmp_path, capsys):
    f = tmp_path / "s.json"
    call_command("snapshot")
    f.write_text(capsys.readouterr().out)
    call_command("snapshot", compare=str(f))  # identisch: kein Fehler
    User.objects.create_user("b@example.com")
    with pytest.raises(CommandError, match="Abweichungen"):
        call_command("snapshot", compare=str(f))


def test_restore_requires_explicit_confirmation_and_a_dump(tmp_path):
    from unittest.mock import patch
    dump = tmp_path / "mtgvault-20260101-000000.dump"
    dump.write_bytes(b"x")
    with patch("core.management.commands.restore_backup.BACKUP_DIR", tmp_path):
        with pytest.raises(CommandError, match="--yes"):
            call_command("restore_backup")  # ohne Bestätigung nie überschreiben
        with pytest.raises(CommandError, match="Kein Dump"):
            call_command("restore_backup", file=str(tmp_path / "fehlt.dump"), yes=True)


def test_weak_secret_key_is_refused_outside_debug():
    code = "import config.settings"
    env = {"PATH": "/usr/bin:/bin", "FERNET_KEY": "x", "AUTH_SIGNING_KEY": "x", "SUPABASE_URL": "https://a.b", "DJANGO_DEBUG": "false"}
    for key in ("change-me", "kurz", ""):
        r = subprocess.run([sys.executable, "-c", code], env={**env, "DJANGO_SECRET_KEY": key}, capture_output=True, text=True,
                           cwd=str(__import__("pathlib").Path(__file__).resolve().parent.parent))
        assert r.returncode != 0 and "DJANGO_SECRET_KEY" in r.stderr


def test_restore_tolerates_only_the_known_harmless_set_error(tmp_path):
    from unittest.mock import patch
    (tmp_path / "mtgvault-20260101-000000.dump").write_bytes(b"x")

    def fake(stderr):
        return type("R", (), {"returncode": 1, "stderr": stderr})()

    harmless = 'pg_restore: error: could not execute query: ERROR:  unrecognized configuration parameter "transaction_timeout"\npg_restore: warning: errors ignored on restore: 1'
    real = "pg_restore: error: could not execute query: ERROR:  relation \"x\" already exists"
    with patch("core.management.commands.restore_backup.BACKUP_DIR", tmp_path), \
         patch("core.management.commands.restore_backup.call_command") as migrate:
        with patch("core.management.commands.restore_backup.subprocess.run", return_value=fake(harmless)):
            call_command("restore_backup", yes=True)
            assert migrate.called
        with patch("core.management.commands.restore_backup.subprocess.run", return_value=fake(real)):
            with pytest.raises(CommandError, match="pg_restore fehlgeschlagen"):
                call_command("restore_backup", yes=True)
