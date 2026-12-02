import json
from datetime import timedelta
from unittest.mock import patch

import pytest
import requests
from django.utils import timezone

from core import jobs, upstream_sync as up
from core.models import JobRun, RefreshToken, ScryfallCard, User, YgoCard, YgoPrintCode

pytestmark = pytest.mark.django_db


def old(**kw):
    return timezone.now() - timedelta(**kw)


def test_cleanup_guests_only_removes_old_guests():
    old_guest = User.objects.create(is_guest=True, created_at=old(hours=30))
    new_guest = User.objects.create(is_guest=True)
    real = User.objects.create_user("a@example.com")
    User.objects.filter(pk=real.pk).update(created_at=old(days=900))
    jobs.cleanup_guests()
    assert set(User.objects.values_list("pk", flat=True)) == {new_guest.pk, real.pk}
    assert not User.objects.filter(pk=old_guest.pk).exists()


def test_cleanup_tokens_keeps_recently_expired_for_reuse_detection():
    u = User.objects.create_user("a@example.com")
    mk = lambda h, exp: RefreshToken.objects.create(user=u, family=u.pk, token_hash=h, expires_at=exp)
    mk("a" * 64, old(days=3)), mk("b" * 64, old(hours=2)), mk("c" * 64, timezone.now() + timedelta(days=1))
    jobs.cleanup_tokens()
    assert sorted(RefreshToken.objects.values_list("token_hash", flat=True)) == ["b" * 64, "c" * 64]


def test_job_run_records_success_and_failure_and_never_raises():
    with patch.dict(jobs.JOBS, {"x": (60, lambda: "fein")}):
        assert jobs.run_job("x") is True
        assert JobRun.objects.get(name="x").message == "fein" and not JobRun.objects.get(name="x").running
    with patch.dict(jobs.JOBS, {"x": (60, lambda: 1 / 0)}):
        assert jobs.run_job("x") is False
        row = JobRun.objects.get(name="x")
        assert not row.ok and "ZeroDivisionError" in row.message


def test_due_logic_interval_and_failed_retry_after_one_hour():
    with patch.dict(jobs.JOBS, {"x": (24 * 3600, lambda: "")}, clear=True):
        assert jobs.due("x")  # nie gelaufen
        JobRun.objects.create(name="x", last_finished=old(hours=2), ok=True)
        assert not jobs.due("x")
        JobRun.objects.filter(name="x").update(ok=False)
        assert jobs.due("x")  # Fehlschlag: nach 1 h erneut
        JobRun.objects.filter(name="x").update(ok=True, last_finished=old(hours=25))
        assert jobs.due("x")


def test_tick_runs_only_due_and_enabled_jobs(settings):
    calls = []
    table = {"a": (3600, lambda: calls.append("a") or ""), "b": (3600, lambda: calls.append("b") or "")}
    with patch.dict(jobs.JOBS, table, clear=True):
        settings.SCHEDULER_JOBS = ["a"]
        assert jobs.tick() == ["a"] and jobs.tick() == []
        assert calls == ["a"]


def test_loop_resets_stale_running_rows_then_ticks(settings):
    JobRun.objects.create(name="x", running=True)
    with patch.object(jobs, "tick", side_effect=KeyboardInterrupt), pytest.raises(KeyboardInterrupt):
        jobs.loop()
    row = JobRun.objects.get(name="x")
    assert not row.running and not row.ok


# ---------------------------------------------------------------- Scryfall
def card(**kw):
    base = {"id": "11111111-1111-1111-1111-111111111111", "oracle_id": "22222222-2222-2222-2222-222222222222", "name": "Sol Ring",
            "lang": "en", "set": "c21", "set_name": "Commander 2021", "collector_number": "263", "rarity": "uncommon", "cmc": 1.0,
            "type_line": "Artifact", "mana_cost": "{1}", "prices": {"eur": "1.50", "usd": None},
            "image_uris": {"normal": "n", "small": "s"}, "released_at": "2021-04-23", "color_identity": [], "keywords": []}
    return {**base, **kw}


def lines(*cards):
    return [json.dumps(c) + ("," if i < len(cards) - 1 else "") for i, c in enumerate(cards)]


def test_scryfall_maps_faces_languages_and_skips_unusable_rows():
    dfc = card(id="33333333-3333-3333-3333-333333333333", name="Delver // Insectile", oracle_id=None, image_uris=None, mana_cost=None,
               card_faces=[{"oracle_id": "44444444-4444-4444-4444-444444444444", "image_uris": {"normal": "f"}, "mana_cost": "{R}", "power": "2"}])
    fr = card(id="55555555-5555-5555-5555-555555555555", lang="fr")
    noid = card(id="66666666-6666-6666-6666-666666666666", oracle_id=None)
    result = up.sync_scryfall(["[", *lines(card(), dfc, fr, noid), "]", "", "kaputt{"])
    assert result["upserted"] == 2 and ScryfallCard.objects.count() == 2
    sol = ScryfallCard.objects.get(name="Sol Ring")
    assert str(sol.price_eur) == "1.5000" and sol.price_usd is None and sol.image_url == "n"
    face = ScryfallCard.objects.get(pk="33333333-3333-3333-3333-333333333333")
    assert face.image_url == "f" and face.mana_cost == "{R}" and face.power == "2"
    assert str(face.oracle_id) == "44444444-4444-4444-4444-444444444444"


def test_scryfall_deletes_stale_rows_only_after_a_plausible_run():
    for i in range(10):
        ScryfallCard.objects.create(id=f"00000000-0000-0000-0000-00000000000{i}", oracle_id="22222222-2222-2222-2222-222222222222",
                                    name="alt", set_code="x", set_name="x", collector_number=str(i), rarity="c", type_line="t",
                                    synced_at=old(days=2))
    r = up.sync_scryfall(lines(card()))  # 1 neu vs. 10 alt: Quelle wirkt unvollständig
    assert r["deleted"] == 0 and r["delete_skipped"] == 10 and ScryfallCard.objects.count() == 11
    with pytest.raises(up.SyncError):
        up.sync_scryfall([])  # leere Quelle: Fehler, nichts gelöscht
    assert ScryfallCard.objects.count() == 11
    ScryfallCard.objects.all().delete()
    many = [card(id=f"88888888-8888-8888-8888-88888888888{i}", collector_number=str(i)) for i in range(10)]
    up.sync_scryfall(lines(*many))
    ScryfallCard.objects.create(id="77777777-7777-7777-7777-777777777777", oracle_id="22222222-2222-2222-2222-222222222222",
                                name="weg", set_code="x", set_name="x", collector_number="1", rarity="c", type_line="t", synced_at=old(days=2))
    assert up.sync_scryfall(lines(*many))["deleted"] == 1  # 10 von 11 bestätigt (>= 90 %): plausibel


# ---------------------------------------------------------------- YGOPRODeck
class R:
    def __init__(self, data, status=200):
        self._d, self.status_code, self.ok = data, status, status < 400

    def json(self):
        return self._d


def ygo(cid, name="Dark Magician", sets=()):
    return {"id": cid, "name": name, "type": "Normal Monster", "atk": 2500, "def": 2100, "attribute": "DARK",
            "card_images": [{"image_url": "i", "image_url_small": "s"}], "card_prices": [{"cardmarket_price": "0.00", "tcgplayer_price": "1.25"}],
            "card_sets": [{"set_code": c, "set_name": "S", "set_rarity": "Rare"} for c in sets]}


def fake_get(by_set, fail_set=None):
    def get(url, params=None, **kw):
        if "cardsets" in url:
            return R([{"set_name": n} for n in by_set])
        if params.get("misc"):
            return R({"data": [ygo(1, sets=["LOB-EN005"])]})
        name = params["cardset"]
        if name == fail_set:
            raise requests.ConnectionError()
        return R({"data": by_set[name]}) if by_set[name] else R({"error": "x"}, 400)
    return get


def test_ygo_sync_collects_full_print_codes_and_cards_missing_from_dump():
    by_set = {"HAC1": [ygo(1, sets=["LOB-EN005", "HAC1-EN002"]), ygo(46986421, sets=["DUDE-EN001"])], "Leer": []}
    with patch("core.upstream_sync.requests.get", fake_get(by_set)):
        r = up.sync_ygoprodeck(delay=0)
    assert r["cards"] == 2 and r["print_codes"] == 3 and r["sets_failed"] == 0
    assert YgoPrintCode.objects.get(set_code="DUDE-EN001").card_id == 46986421  # FK-sicher
    c = YgoCard.objects.get(pk=1)
    assert c.defense == 2100 and c.price_eur is None and str(c.price_usd) == "1.2500"  # 0.00 zählt als kein Preis


def test_ygo_failed_set_blocks_cleanup_but_keeps_upserts(monkeypatch):
    YgoCard.objects.create(id=999, name="weg", card_type="t", synced_at=old(days=2))
    by_set = {"A": [ygo(1, sets=["A-EN001"])], "B": [ygo(2, sets=["B-EN001"])]}
    monkeypatch.setattr("core.upstream_sync.time.sleep", lambda s: None)
    with patch("core.upstream_sync.requests.get", fake_get(by_set, fail_set="B")):
        r = up.sync_ygoprodeck(delay=0)
    assert r["sets_failed"] == 1 and r["deleted"] == 0 and YgoCard.objects.filter(pk=999).exists()
    with patch("core.upstream_sync.requests.get", fake_get(by_set)):
        r = up.sync_ygoprodeck(delay=0)
    assert r["deleted"] >= 1 and not YgoCard.objects.filter(pk=999).exists()


def test_backup_db_refuses_non_postgres(settings):
    from django.db import connection
    if "postgresql" in connection.settings_dict["ENGINE"]:
        pytest.skip("läuft hier gegen Postgres")
    with pytest.raises(RuntimeError):
        jobs.backup_db()


def test_media_backup_archives_avatars_and_rotates(settings, tmp_path):
    media, out = tmp_path / "media", tmp_path / "out"
    (media / "avatars").mkdir(parents=True)
    (media / "avatars" / "a.jpg").write_bytes(b"x")
    out.mkdir()
    settings.MEDIA_ROOT = media
    with patch.object(jobs, "BACKUP_DIR", out):
        assert "1 Dateien" in jobs._backup_media(keep=1)
        (out / "mtgvault-media-19990101-000000.tar.gz").write_bytes(b"old")
        jobs._backup_media(keep=1)
        names = sorted(p.name for p in out.iterdir())
        assert len(names) == 1 and "1999" not in names[0]
        import tarfile
        assert "media/avatars/a.jpg" in tarfile.open(out / names[0]).getnames()
        settings.MEDIA_ROOT = tmp_path / "leer"
        assert jobs._backup_media(keep=1) == "keine Medien"
