import bcrypt
import pytest
from django.core.management import call_command

from core.models import Avatar, CollectionCard, Deck, DeckCard, Game, User, UserSecret
from core.supabase_sync import SPECS, SourceError, run

pytestmark = pytest.mark.django_db

UID = "11111111-1111-1111-1111-111111111111"
GAME = "71074770-8c43-4e23-926e-e6a97f53670d"  # mtg, per Migration geseedet
GAMES = [{"id": "71074770-8c43-4e23-926e-e6a97f53670d", "slug": "mtg", "name": "Magic: The Gathering"},
         {"id": "0e75283e-739f-474c-96f3-510e776c6977", "slug": "pokemon", "name": "Pokémon"},
         {"id": "b51900fb-08bd-4896-b4f8-7b29fc8145ea", "slug": "yugioh", "name": "Yu-Gi-Oh!"}]
HASH = bcrypt.hashpw(b"geheim", bcrypt.gensalt(prefix=b"2a")).decode()


class FakeSource:
    def __init__(self, **tables):
        self.tables = {"users": [{"id": UID, "email": "a@example.com", "created_at": "2026-01-01T10:00:00.5+00:00",
                                  "provider": "google", "user_metadata": {"display_name": "A"}, "encrypted_password": ""}],
                       "secrets": [], "avatars": [], "games": GAMES, **tables}

    def fetch_users(self):
        return self.tables["users"]

    def fetch(self, spec):
        return self.tables.get(spec.table, [])

    def fetch_secrets(self):
        return self.tables["secrets"]

    def list_avatars(self):
        return self.tables["avatars"]

    def download_avatar(self, name):
        return b"jpegbytes"


def deck(id="d1", **kw):
    return {"id": "22222222-2222-2222-2222-22222222222" + id[-1], "user_id": UID, "game_id": GAME, "name": "Deck",
            "format": None, "is_precon": False, "release_date": "2022-03-04", "mtgjson_file_name": None,
            "all_cards_owned": False, "commander_card_id": None, "created_at": "2026-01-02T03:04:05.123456+00:00", **kw}


def card(n=1, **kw):
    return {"id": f"33333333-3333-3333-3333-33333333333{n}", "user_id": UID, "game_id": GAME, "card_id": f"c{n}", "quantity": 2,
            "foil": False, "finish": "nonfoil", "card_category": "normal", "condition": "NM", "language": "de",
            "oracle_id": None, "set_code": None, "created_at": "2026-01-02T03:04:05+00:00", **kw}


def source():
    d = deck()
    return FakeSource(decks=[d], deck_cards=[{"id": "44444444-4444-4444-4444-444444444441", "deck_id": d["id"], "card_id": "c1",
                                              "quantity": 1, "is_assigned": True}],
                      collection_cards=[card(1), card(2)])


def test_import_mirrors_everything_and_is_idempotent():
    results = run(source(), apply=True)
    assert Deck.objects.count() == 1 and DeckCard.objects.count() == 1 and CollectionCard.objects.count() == 2
    assert User.objects.get(id=UID).provider == "google" and not User.objects.get(id=UID).has_usable_password()
    assert all(r.clean for r in run(source())), "after the import there must be no difference"
    run(source(), apply=True)  # a second run changes nothing
    assert CollectionCard.objects.count() == 2
    assert {r.name for r in results} >= {t.table for t in SPECS}


def test_reconcile_detects_and_fixes_drift():
    run(source(), apply=True)
    CollectionCard.objects.filter(card_id="c1").update(quantity=9)  # changed
    CollectionCard.objects.filter(card_id="c2").delete()  # missing
    stray = CollectionCard.objects.create(user_id=UID, game_id=GAME, card_id="stray")  # extra
    res = {r.name: r for r in run(source())}["collection_cards"]
    assert len(res.changed) == 1 and len(res.missing) == 1 and res.extra == [stray.id]
    run(source(), apply=True)
    assert sorted(CollectionCard.objects.values_list("card_id", "quantity")) == [("c1", 2), ("c2", 2)]


def test_unmapped_supabase_column_is_reported_as_schema_drift():
    src = source()
    src.tables["collection_cards"][0]["new_column"] = 1
    assert {r.name: r for r in run(src)}["collection_cards"].unmapped == {"new_column"}


def test_refuses_to_wipe_django_from_an_empty_source():
    run(source(), apply=True)
    with pytest.raises(SourceError):
        run(FakeSource(games=[]), apply=True)
    assert CollectionCard.objects.count() == 2  # unchanged
    run(FakeSource(games=[]), apply=True, allow_empty=True)
    assert CollectionCard.objects.count() == 0


def test_apply_is_atomic():
    bad = source()
    bad.tables["collection_cards"][1]["quantity"] = 0  # violates the check constraint -> whole transaction rolled back
    with pytest.raises(Exception):
        run(bad, apply=True)
    assert not Deck.objects.exists() and not User.objects.exists()


def test_password_hash_import_and_local_admin_survives():
    src = source()
    src.tables["users"][0]["encrypted_password"] = HASH
    admin = User.objects.create_superuser("root@example.com", "x")
    run(src, apply=True)
    assert User.objects.get(id=UID).check_password("geheim") and User.objects.filter(pk=admin.pk).exists()


def test_only_user_secrets_imported_never_infra_ones():
    src = source()
    src.tables["secrets"] = [{"name": f"gemini_api_key:{UID}", "value": "AIza-secret"}]
    run(src, apply=True)
    assert UserSecret.objects.get().get_value() == "AIza-secret"
    stale = {r.name: r for r in run(src)}["user_secrets"]
    assert stale.clean
    src.tables["secrets"][0]["value"] = "rotated"
    changed = {r.name: r for r in run(src)}["user_secrets"]
    assert list(changed.changed.values()) == [{"value": ("(secret)", "(different)")}]  # the value does not show up in the report


def test_avatar_download(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    src = source()
    src.tables["avatars"] = [{"name": f"{UID}/avatar.jpeg", "size": 9}]
    run(src, apply=True)
    assert Avatar.objects.get().image.read() == b"jpegbytes"
    assert {r.name: r for r in run(src)}["avatars"].clean


def test_command_exit_code(monkeypatch):
    from django.core.management.base import CommandError

    monkeypatch.setattr("core.management.commands.reconcile.SupabaseSource", lambda *a: source())
    call_command("reconcile", fix=True)
    call_command("reconcile")  # clean -> no error
    CollectionCard.objects.all().delete()
    with pytest.raises(CommandError):
        call_command("reconcile")


def test_unreadable_vault_skips_secrets_without_touching_existing_ones():
    src = source()
    src.tables["secrets"] = [{"name": f"gemini_api_key:{UID}", "value": "AIza-secret"}]
    run(src, apply=True)

    def denied():
        raise SourceError('HTTP 400 {"message":"... 42501: permission denied for function _crypto_aead_det_decrypt"}')

    src.fetch_secrets = denied
    res = {r.name: r for r in run(src, apply=True)}["user_secrets"]
    assert res.skipped and res.clean
    assert UserSecret.objects.get().get_value() == "AIza-secret"  # not deleted


# ---- Phase 14d: Django -> Supabase
class RecordingSource(FakeSource):
    def __init__(self, **tables):
        super().__init__(**tables)
        self.sql = []

    def query(self, sql, write=False):
        self.sql.append((write, sql))
        return []


def test_push_plans_without_writing_and_apply_upserts_then_delete_only_on_request():
    from core.supabase_push import push
    u = User.objects.create(id=UID, email="a@example.com")
    D = lambda n: deck(f"d{n}")["id"]
    Deck.objects.create(id=D(1), user=u, game_id=GAME, name="Neu")
    Deck.objects.create(id=D(2), user=u, game_id=GAME, name="Changed")
    src = RecordingSource(decks=[deck("d2", name="Old"), deck("d9", name="Only in Supabase")])
    plan = {r.name: r for r in push(src)}["decks"]
    assert ([str(k) for k in plan.missing], [str(k) for k in plan.changed], [str(k) for k in plan.extra]) == ([D(1)], [D(2)], [D(9)]) and src.sql == []

    push(src, apply=True)
    assert [w for w, _ in src.sql] == [True] and "on conflict" in src.sql[0][1] and "Neu" in src.sql[0][1]
    assert not any(q.startswith("delete") for _, q in src.sql)  # never without delete=True

    src.sql.clear()
    push(src, apply=True, delete=True)
    assert src.sql[-1][1].startswith('delete from public."decks"') and D(9) in src.sql[-1][1]


def test_push_ignores_other_users_and_refuses_empty_django_side():
    from core.supabase_push import push
    User.objects.create(id=UID, email="a@example.com")
    src = RecordingSource(decks=[deck("d9")])
    push(src, apply=True)  # without delete: no error, nothing deleted
    assert not any(q.startswith("delete") for _, q in src.sql)
    with pytest.raises(SourceError):
        push(src, apply=True, delete=True)
    push(src, apply=True, delete=True, allow_empty=True)
    assert src.sql[-1][1].startswith("delete")
