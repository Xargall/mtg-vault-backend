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
    return {"game": str(game.id), "card_id": "abc", **kw}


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


def test_list_requires_game_and_is_scoped(api, game, me, other):
    CollectionCard.objects.create(user=me, game=game, card_id="mine")
    CollectionCard.objects.create(user=other, game=game, card_id="theirs")
    assert api.get("/api/collection-cards/").status_code == 400
    r = api.get(f"/api/collection-cards/?game={game.id}").json()
    assert [c["card_id"] for c in r["results"]] == ["mine"] and "user" not in r["results"][0]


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


def test_delete_by_card(api, game, me):
    CollectionCard.objects.create(user=me, game=game, card_id="abc")
    CollectionCard.objects.create(user=me, game=game, card_id="abc", foil=True)
    r = api.delete(f"/api/collection-cards/by-card/?game={game.id}&card_id=abc")
    assert r.json() == {"deleted": 2}


def test_wishlist_upsert(api, game):
    pk = uuid.uuid4()
    r = api.put(f"/api/wishlist/{pk}/", {"game": str(game.id), "card_id": "x", "priority": 1}, format="json")
    assert r.status_code == 201 and WishlistItem.objects.get(pk=pk).priority == 1


def test_deck_cards_only_on_own_decks(api, game, me, other):
    mine = Deck.objects.create(user=me, game=game, name="m")
    theirs = Deck.objects.create(user=other, game=game, name="t")
    assert api.put(f"/api/deck-cards/{uuid.uuid4()}/", {"deck": str(mine.id), "card_id": "a"}, format="json").status_code == 201
    assert api.put(f"/api/deck-cards/{uuid.uuid4()}/", {"deck": str(theirs.id), "card_id": "a"}, format="json").status_code == 400
    assert api.get(f"/api/deck-cards/?deck={mine.id},{theirs.id}").json()["count"] == 1


def test_delete_deck_cascades_and_me_delete(api, game, me):
    d = Deck.objects.create(user=me, game=game, name="m")
    assert api.delete(f"/api/decks/{d.id}/").status_code == 204
    CollectionCard.objects.create(user=me, game=game, card_id="a")
    assert api.delete("/me/").status_code == 204
    assert not CollectionCard.objects.exists() and not User.objects.filter(pk=me.pk).exists()
