import uuid

import pytest
from rest_framework.test import APIClient

from core.models import CollectionCard, Deck, DeckCard, Game, User, WishlistItem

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


def test_games_are_public_reference_data():
    from rest_framework.test import APIClient
    assert {g["slug"] for g in APIClient().get("/api/games/").json()} >= {"mtg", "yugioh"}  # without login, as in Supabase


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
    assert CollectionCard.objects.filter(user=me).count() == 2  # none of it was adopted


def test_rows_match_postgrest_shape(api, game):
    pk = uuid.uuid4()
    r = api.put(f"/api/collection-cards/{pk}/", card(game, quantity=2), format="json").json()
    assert set(r) == {"id", "user_id", "game_id", "card_id", "quantity", "foil", "finish", "card_category",
                      "condition", "language", "oracle_id", "set_code", "created_at"}
    # a Supabase row (incl. user_id/created_at in PostgREST format) can be replayed unchanged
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
    assert not me.is_staff and me.email == "me@example.com"  # otherwise nothing is adopted
    assert api.patch("/me/", {"user_metadata": "x"}, format="json").status_code == 400
    assert api.patch("/me/", {"user_metadata": {"k": "x" * 20000}}, format="json").status_code == 400


JPEG, PNG = b"\xff\xd8\xff\xe0" + b"jpeg-bytes", b"\x89PNG\r\n\x1a\n" + b"png-bytes"


def img(name, data, ctype="image/jpeg"):
    return SimpleUploadedFile(name, data, content_type=ctype)


def test_avatar_upload_replaces_single_file_and_ignores_client_extension(api, me, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    r = api.put("/me/avatar/", {"file": img("x.JPG", JPEG)}, format="multipart").json()
    assert r == {"size": len(JPEG), "path": f"/avatars/{me.id}/"}
    assert api.put("/me/avatar/", {"file": img("x.jpg", PNG)}, format="multipart").status_code == 200  # the real type counts
    files = [p.name for p in tmp_path.rglob("*") if p.is_file()]
    assert files == ["avatar.png"] and Avatar.objects.get(user=me).image.read() == PNG


def test_avatar_rejects_fake_images_svg_and_oversize(api, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    svg = b"<svg xmlns='http://www.w3.org/2000/svg' onload='alert(1)'/>"
    for name, data, ctype in (("a.txt", b"x", "text/plain"), ("a.jpg", svg, "image/jpeg"), ("a.svg", svg, "image/svg+xml"),
                              ("a.jpg", b"not an image", "image/jpeg")):
        assert api.put("/me/avatar/", {"file": img(name, data, ctype)}, format="multipart").status_code == 400
    assert api.put("/me/avatar/", {"file": img("a.jpg", JPEG + b"x" * (5 * 1024 * 1024))}, format="multipart").status_code == 400
    assert not Avatar.objects.exists()


def test_avatar_is_served_publicly_with_safe_headers(api, me, settings, tmp_path):
    from rest_framework.test import APIClient
    settings.MEDIA_ROOT = tmp_path
    api.put("/me/avatar/", {"file": img("x.jpg", JPEG)}, format="multipart")
    r = APIClient().get(f"/avatars/{me.id}/")  # without login, like an <img>
    assert r.status_code == 200 and b"".join(r.streaming_content) == JPEG and r["Content-Type"] == "image/jpeg"
    assert r["X-Content-Type-Options"] == "nosniff" and "sandbox" in r["Content-Security-Policy"] and "max-age" in r["Cache-Control"]
    Avatar.objects.get(user=me).image.save(f"{me.id}/avatar.jpeg", SimpleUploadedFile("a", JPEG), save=True)  # legacy file from the mirror
    assert APIClient().get(f"/avatars/{me.id}/")["Content-Type"] == "image/jpeg"
    import uuid
    assert APIClient().get(f"/avatars/{uuid.uuid4()}/").status_code == 404
    assert APIClient().get("/avatars/not-a-uuid/").status_code == 404


def test_avatar_delete_and_account_deletion_remove_the_file(api, me, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    api.put("/me/avatar/", {"file": img("x.jpg", JPEG)}, format="multipart")
    assert api.delete("/me/avatar/").status_code == 204 and not list(tmp_path.rglob("*.jpg"))
    assert api.delete("/me/avatar/").status_code == 204  # idempotent
    api.put("/me/avatar/", {"file": img("x.jpg", JPEG)}, format="multipart")
    assert api.delete("/me/").status_code == 204
    assert not [p for p in tmp_path.rglob("*") if p.is_file()]  # no orphaned file after account deletion


def test_secret_is_encrypted_allowlisted_and_never_returned(api, me):
    assert api.get("/me/secrets/gemini_api_key/").json() == {"exists": False}
    assert api.put("/me/secrets/gemini_api_key/", {"value": "AIza-key"}, format="json").status_code == 204
    assert api.get("/me/secrets/gemini_api_key/").json() == {"exists": True}
    s = UserSecret.objects.get(user=me)
    assert "AIza" not in s.encrypted_value and s.get_value() == "AIza-key"
    assert api.put("/me/secrets/gemini_api_key/", {"value": "rotated"}, format="json").status_code == 204
    assert UserSecret.objects.get(user=me).get_value() == "rotated" and UserSecret.objects.count() == 1
    assert api.put("/me/secrets/other_name/", {"value": "x"}, format="json").status_code == 404  # not in the allowlist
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


# ---------------------------------------------------------------- Phase 8: write contracts (Angular -> Django)
def add(api, game, **kw):
    return api.post("/api/collection-cards/add/", {"game_id": str(game.id), "card_id": "abc", **kw}, format="json")


def test_add_creates_then_merges_same_stack(api, game):
    r = add(api, game, quantity=2, oracle_id=None)
    assert r.status_code == 201 and r.json()["merged"] is False and r.json()["row"]["quantity"] == 2
    r = add(api, game, quantity=3, oracle_id="ora")
    body = r.json()
    assert r.status_code == 200 and body["merged"] and body["previous_quantity"] == 2
    assert body["row"]["quantity"] == 5 and body["row"]["oracle_id"] == "ora"  # the old row gets oracle_id back-filled
    assert CollectionCard.objects.count() == 1


def test_add_keeps_variants_apart(api, game):
    add(api, game)
    for variant in ({"foil": True}, {"finish": "halo"}, {"language": "en"}, {"set_code": "LOB"}):
        assert add(api, game, **variant).status_code == 201
    assert CollectionCard.objects.count() == 5
    assert add(api, game, set_code="LOB").json()["merged"]  # same set_code -> same stack
    assert add(api, game, set_code="").json()["merged"]  # "" == NULL (dedup with Coalesce)


def test_add_is_per_user_and_validates(api, game, other):
    CollectionCard.objects.create(user=other, game=game, card_id="abc", quantity=9)
    r = add(api, game)
    assert r.status_code == 201 and r.json()["row"]["quantity"] == 1  # other user's stack untouched
    assert CollectionCard.objects.get(user=other).quantity == 9
    assert add(api, game, quantity=0).status_code == 400
    assert api.post("/api/collection-cards/add/", {"card_id": "x"}, format="json").status_code == 400


def test_wishlist_upsert_keeps_untouched_fields_and_adds_quantity(api, game):
    body = {"game_id": str(game.id), "card_id": "c"}
    up = lambda **kw: api.post("/api/wishlist/upsert/", {**body, **kw}, format="json")
    assert up(priority=3, notes="n").status_code == 201
    r = up(priority=1)  # priority only: note and quantity stay
    assert r.status_code == 200 and r.json()["priority"] == 1 and r.json()["notes"] == "n" and r.json()["quantity"] == 1
    assert up(add_quantity=2).json()["quantity"] == 3
    assert up(quantity=1).json()["quantity"] == 1
    assert WishlistItem.objects.count() == 1
    assert up(priority=9).status_code == 400 and up(add_quantity=0).status_code == 400
    assert api.post("/api/wishlist/upsert/", {"card_id": "x"}, format="json").status_code == 400


def test_delete_where_is_scoped_and_requires_a_filter(api, game, me, other):
    deck = Deck.objects.create(user=me, game=game, name="m")
    foreign = Deck.objects.create(user=other, game=game, name="t")
    for c in "abc":
        DeckCard.objects.create(deck=deck, card_id=c)
    DeckCard.objects.create(deck=foreign, card_id="a")
    assert api.delete("/api/deck-cards/where/").status_code == 400  # never without a filter
    r = api.delete(f"/api/deck-cards/where/?deck_id={deck.id}&card_id__in=a&card_id__in=b")
    assert r.json() == {"deleted": 2}
    assert DeckCard.objects.filter(deck=deck).count() == 1 and DeckCard.objects.filter(deck=foreign).count() == 1  # the other user's row stays
    assert api.delete(f"/api/deck-cards/where/?deck_id={foreign.id}").json() == {"deleted": 0}
    assert DeckCard.objects.filter(deck=foreign).count() == 1


def test_deleting_a_deck_cascades_and_profile_merge(api, game, me):
    deck = Deck.objects.create(user=me, game=game, name="m")
    DeckCard.objects.create(deck=deck, card_id="a")
    assert api.delete(f"/api/decks/{deck.id}/").status_code == 204 and not DeckCard.objects.exists()
    assert api.patch("/me/", {"user_metadata": {"display_name": "A", "x": 1}}, format="json").status_code == 200
    r = api.patch("/me/", {"user_metadata_merge": {"active_game": "mtg", "x": None}}, format="json").json()
    assert r["user_metadata"] == {"display_name": "A", "active_game": "mtg"} and r["is_invited"] is False
    assert api.patch("/me/", {"user_metadata": {}, "user_metadata_merge": {}}, format="json").status_code == 400
    assert api.patch("/me/", {}, format="json").status_code == 400


@pytest.mark.django_db(transaction=True)
def test_concurrent_adds_never_lose_or_duplicate_copies(game, me):
    from concurrent.futures import ThreadPoolExecutor

    from django.db import connection

    def worker(_):
        try:
            return add(client_for(me), game, quantity=1).status_code
        finally:
            connection.close()

    with ThreadPoolExecutor(8) as pool:
        codes = list(pool.map(worker, range(8)))
    assert set(codes) <= {200, 201} and codes.count(201) == 1
    assert [c.quantity for c in CollectionCard.objects.filter(user=me)] == [8]
