import uuid

import pytest
from rest_framework.test import APIClient

from core.models import CollectionCard, Deck, Game, User, WishlistItem

pytestmark = pytest.mark.django_db


@pytest.fixture
def game():
    return Game.objects.get(slug="mtg")  # per Migration 0002 geseedet


def client_for(user):
    c = APIClient()
    c.force_authenticate(user)
    return c


@pytest.fixture
def me():
    return User.objects.create_user("me@example.com")


@pytest.fixture
def other():
    return User.objects.create_user("other@example.com")


@pytest.fixture
def api(me):
    return client_for(me)


def card(game, **kw):
    return {"game_id": str(game.id), "card_id": "abc", **kw}


def test_games_seeded_with_supabase_ids(api):
    ids = {g["slug"]: g["id"] for g in api.get("/api/games/").json()}
    assert ids["mtg"] == "71074770-8c43-4e23-926e-e6a97f53670d" and len(ids) == 3


def test_put_is_idempotent_upsert(api, game, me):
    pk = str(uuid.uuid4())
    assert api.put(f"/api/collection-cards/{pk}/", card(game, quantity=1), format="json").status_code == 201
    r = api.put(f"/api/collection-cards/{pk}/", card(game, quantity=3), format="json")
    assert r.status_code == 200 and r.json()["quantity"] == 3
    assert CollectionCard.objects.filter(user=me).count() == 1


def test_foreign_id_is_404_and_untouched(api, game, other):
    row = CollectionCard.objects.create(user=other, game=game, card_id="abc", quantity=5)
    assert api.put(f"/api/collection-cards/{row.id}/", card(game, quantity=1), format="json").status_code == 404
    assert api.delete(f"/api/collection-cards/{row.id}/").status_code == 404
    row.refresh_from_db()
    assert row.quantity == 5


def test_list_is_scoped_to_owner(api, game, me, other):
    CollectionCard.objects.create(user=me, game=game, card_id="mine")
    CollectionCard.objects.create(user=other, game=game, card_id="theirs")
    assert [c["card_id"] for c in api.get("/api/collection-cards/").json()["results"]] == ["mine"]  # game_id optional
    r = api.get(f"/api/collection-cards/?game_id={game.id}").json()
    assert [c["card_id"] for c in r["results"]] == ["mine"] and r["results"][0]["user_id"] == str(me.id) and "user" not in r["results"][0]


def test_dedup_conflict_is_409(api, game, me):
    CollectionCard.objects.create(user=me, game=game, card_id="abc")
    r = api.put(f"/api/collection-cards/{uuid.uuid4()}/", card(game), format="json")
    assert r.status_code == 409


def test_bulk_upsert_idempotent_and_atomic(api, game, me):
    items = [{"id": str(uuid.uuid4()), **card(game, card_id=f"c{i}")} for i in range(2)]
    assert api.post("/api/collection-cards/bulk/", items, format="json").status_code == 200
    assert api.post("/api/collection-cards/bulk/", items, format="json").status_code == 200
    assert CollectionCard.objects.filter(user=me).count() == 2
    bad = [{"id": str(uuid.uuid4()), **card(game, card_id="new")}, {"id": str(uuid.uuid4()), **card(game, quantity=0)}]
    assert api.post("/api/collection-cards/bulk/", bad, format="json").status_code == 400
    assert CollectionCard.objects.filter(user=me).count() == 2  # nichts davon übernommen


def test_rows_match_postgrest_shape(api, game):
    pk = uuid.uuid4()
    r = api.put(f"/api/collection-cards/{pk}/", card(game, quantity=2), format="json").json()
    assert set(r) == {"id", "user_id", "game_id", "card_id", "quantity", "foil", "finish", "card_category",
                      "condition", "language", "oracle_id", "set_code", "created_at"}
    # eine Supabase-Zeile (inkl. user_id/created_at im PostgREST-Format) lässt sich unverändert zurückspielen
    row = {**r, "created_at": "2026-01-02T03:04:05.123456+00:00", "user_id": str(uuid.uuid4())}
    assert api.put(f"/api/collection-cards/{pk}/", row, format="json").status_code == 200


def test_delete_by_card(api, game, me):
    CollectionCard.objects.create(user=me, game=game, card_id="abc")
    CollectionCard.objects.create(user=me, game=game, card_id="abc", foil=True)
    r = api.delete(f"/api/collection-cards/by-card/?game_id={game.id}&card_id=abc")
    assert r.json() == {"deleted": 2}


def test_wishlist_upsert(api, game):
    pk = uuid.uuid4()
    r = api.put(f"/api/wishlist/{pk}/", {"game_id": str(game.id), "card_id": "x", "priority": 1}, format="json")
    assert r.status_code == 201 and WishlistItem.objects.get(pk=pk).priority == 1


def test_deck_cards_only_on_own_decks(api, game, me, other):
    mine = Deck.objects.create(user=me, game=game, name="m")
    theirs = Deck.objects.create(user=other, game=game, name="t")
    assert api.put(f"/api/deck-cards/{uuid.uuid4()}/", {"deck_id": str(mine.id), "card_id": "a"}, format="json").status_code == 201
    assert api.put(f"/api/deck-cards/{uuid.uuid4()}/", {"deck_id": str(theirs.id), "card_id": "a"}, format="json").status_code == 400
    assert api.get(f"/api/deck-cards/?deck_id__in={mine.id}&deck_id__in={theirs.id}").json()["count"] == 1


def test_delete_deck_cascades_and_me_delete(api, game, me):
    d = Deck.objects.create(user=me, game=game, name="m")
    assert api.delete(f"/api/decks/{d.id}/").status_code == 204
    CollectionCard.objects.create(user=me, game=game, card_id="a")
    assert api.delete("/me/").status_code == 204
    assert not CollectionCard.objects.exists() and not User.objects.filter(pk=me.pk).exists()


# --- Phase 4b: Profil, Avatar, Secrets ------------------------------------------------------------
from django.core.files.uploadedfile import SimpleUploadedFile

from core.models import Avatar, UserSecret


def test_patch_profile_sets_only_user_metadata(api, me):
    meta = {"display_name": "Jo", "avatar_url": "https://x/a.jpg?v=1"}
    r = api.patch("/me/", {"user_metadata": meta, "is_staff": True, "email": "evil@example.com"}, format="json")
    me.refresh_from_db()
    assert r.status_code == 200 and me.user_metadata == meta
    assert not me.is_staff and me.email == "me@example.com"  # sonst wird nichts übernommen
    assert api.patch("/me/", {"user_metadata": "x"}, format="json").status_code == 400
    assert api.patch("/me/", {"user_metadata": {"k": "x" * 20000}}, format="json").status_code == 400


def test_avatar_upload_replaces_single_file(api, me, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    img = lambda n, b: SimpleUploadedFile(n, b, content_type="image/jpeg")  # noqa: E731
    assert api.put("/me/avatar/", {"file": img("x.JPG", b"one")}, format="multipart").json() == {"size": 3}
    assert api.put("/me/avatar/", {"file": img("x.png", b"twotwo")}, format="multipart").status_code == 200
    files = [p.name for p in tmp_path.rglob("*") if p.is_file()]
    assert len(files) == 1 and Avatar.objects.get(user=me).image.read() == b"twotwo"


def test_avatar_rejects_non_images_and_oversize(api, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    bad = SimpleUploadedFile("a.txt", b"x", content_type="text/plain")
    assert api.put("/me/avatar/", {"file": bad}, format="multipart").status_code == 400
    big = SimpleUploadedFile("a.jpg", b"x" * (5 * 1024 * 1024 + 1), content_type="image/jpeg")
    assert api.put("/me/avatar/", {"file": big}, format="multipart").status_code == 400
    assert not Avatar.objects.exists()


def test_secret_is_encrypted_allowlisted_and_never_returned(api, me):
    assert api.get("/me/secrets/gemini_api_key/").json() == {"exists": False}
    assert api.put("/me/secrets/gemini_api_key/", {"value": "AIza-key"}, format="json").status_code == 204
    assert api.get("/me/secrets/gemini_api_key/").json() == {"exists": True}
    s = UserSecret.objects.get(user=me)
    assert "AIza" not in s.encrypted_value and s.get_value() == "AIza-key"
    assert api.put("/me/secrets/gemini_api_key/", {"value": "rotated"}, format="json").status_code == 204
    assert UserSecret.objects.get(user=me).get_value() == "rotated" and UserSecret.objects.count() == 1
    assert api.put("/me/secrets/other_name/", {"value": "x"}, format="json").status_code == 404  # nicht in der Allowlist
    assert api.put("/me/secrets/gemini_api_key/", {"value": ""}, format="json").status_code == 400


def test_secrets_are_per_user(api, other):
    api.put("/me/secrets/gemini_api_key/", {"value": "mine"}, format="json")
    assert client_for(other).get("/me/secrets/gemini_api_key/").json() == {"exists": False}


def test_postgrest_style_filters_on_own_tables(api, game, me):
    CollectionCard.objects.create(user=me, game=game, card_id="a", foil=True, set_code=None, quantity=2)
    CollectionCard.objects.create(user=me, game=game, card_id="b", foil=False, set_code="m10", quantity=1)
    ids = lambda q: sorted(c["card_id"] for c in api.get(f"/api/collection-cards/?{q}").json()["results"])
    assert ids("foil=true") == ["a"] and ids("set_code__isnull=true") == ["a"] and ids("set_code__isnull=false") == ["b"]
    assert ids("card_id__in=a&card_id__in=b") == ["a", "b"]
    first = api.get("/api/collection-cards/?ordering=-card_id").json()["results"][0]
    assert first["card_id"] == "b"
    assert api.get("/api/collection-cards/?bogus=1").status_code == 400
    assert api.get("/api/collection-cards/?quantity=abc").status_code == 400
