import uuid

import pytest
from rest_framework.test import APIClient

from core.card_sync import sync_cards
from core.models import ScryfallCard, User, YgoCard, YgoPrintCode
from core.supabase_sync import SourceError

pytestmark = pytest.mark.django_db

ORA = uuid.uuid4()


def sc(name, **kw):
    base = dict(id=uuid.uuid4(), oracle_id=ORA, name=name, set_code="abc", set_name="Abc", collector_number="1",
                rarity="rare", type_line="Creature", lang="en")
    return ScryfallCard.objects.create(**{**base, **kw})


@pytest.fixture
def api():
    c = APIClient()
    c.force_authenticate(User.objects.create_user("a@example.com"))
    return c


def test_requires_login():
    assert APIClient().get("/api/scryfall-cards/").status_code in (401, 403)


def test_filters_and_postgrest_shape(api):
    sc("Lightning Bolt", cmc=1, price_eur="0.5")
    sc("Lightning Helix", lang="de")
    r = api.get("/api/scryfall-cards/?name__istartswith=lightning&lang=en").json()
    assert [c["name"] for c in r["results"]] == ["Lightning Bolt"]
    assert r["results"][0]["price_eur"] == 0.5 and r["results"][0]["color_identity"] == []  # number instead of string
    assert api.get("/api/scryfall-cards/?name__in=Lightning Bolt&name__in=Lightning Helix").json()["count"] == 2
    assert api.get("/api/scryfall-cards/?nope=1").status_code == 400
    assert api.get("/api/scryfall-cards/?name__regex=x").status_code == 400


def test_ygo_def_column_and_print_codes(api):
    YgoCard.objects.create(id=1, name="Dark Magician", card_type="Normal Monster", atk=2500, defense=2100)
    YgoPrintCode.objects.create(set_code="LOB-EN005", card_id=1, set_name="Legend", set_rarity="Ultra")
    card = api.get("/api/ygoprodeck-cards/?name__icontains=magician").json()["results"][0]
    assert card["def"] == 2100 and "defense" not in card
    assert api.get("/api/ygoprodeck-cards/?ordering=-def").status_code == 200
    pc = api.get("/api/ygoprodeck-print-codes/?card_id=1").json()["results"]
    assert pc == [{"set_code": "LOB-EN005", "card_id": 1, "set_name": "Legend", "set_rarity": "Ultra"}]


def test_rpc_by_name_front_face_and_art_series_exclusion(api):
    sc("Sea Gate Restoration // Sea Gate, Reborn")
    sc("Sea Gate Restoration // Sea Gate Restoration")  # art-series form: never a hit via the front-face name
    sc("Bolt", printed_name="Blitz", released_at="2020-01-01")
    sc("Bolt", released_at="2019-01-01")  # the one without printed_name wins despite the older date
    r = api.post("/api/rpc/scryfall-cards-by-name/", {"names": ["Sea Gate Restoration", "Bolt"]}, format="json").json()
    assert sorted(c["name"] for c in r) == ["Bolt", "Sea Gate Restoration // Sea Gate, Reborn"]
    assert next(c for c in r if c["name"] == "Bolt")["printed_name"] is None
    assert api.post("/api/rpc/scryfall-cards-by-name/", {"names": "x"}, format="json").status_code == 400


def test_rpc_localized_needs_exact_printing(api):
    sc("Bolt", lang="de", printed_name="Blitz", set_code="m10", collector_number="5")
    body = {"oracle_ids": [str(ORA), str(ORA)], "set_codes": ["m10", "m11"], "collector_numbers": ["5", "5"], "target_lang": "de"}
    r = api.post("/api/rpc/scryfall-cards-localized/", body, format="json").json()
    assert [(x["set_code"], x["printed_name"]) for x in r] == [("m10", "Blitz")]


def test_rpc_yugioh_fuzzy_matching(api):
    YgoCard.objects.create(id=1, name="X", card_type="Spell")
    for code in ("LOB-EN005", "LOB-EN006", "SDK-001"):
        YgoPrintCode.objects.create(set_code=code, card_id=1, set_name="S", set_rarity="C")
    r = api.get("/api/rpc/match-yugioh-print-code/?code=LOB-EN0O5").json()
    assert r[0]["set_code"] == "LOB-EN005" and r[0]["distance"] == 1
    assert api.get("/api/rpc/match-yugioh-set-prefix/?prefix=L0B").json()[0]["prefix"] == "LOB"
    r = api.get("/api/rpc/match-yugioh-print-code-in-set/?set_prefix=LOB&code=LOB-EN006").json()
    assert [x["set_code"] for x in r] == ["LOB-EN006", "LOB-EN005"]


class FakeSource:
    def __init__(self, tables):
        self.tables = tables

    def query(self, sql):  # only the keyset paging pattern from card_sync
        import re
        table = re.search(r"public\.(\w+)", sql).group(1)
        pk = re.search(r"order by t\.(\w+)", sql).group(1)
        size = int(re.search(r"limit (\d+)", sql).group(1))
        last = re.search(r"t\.\w+ > '?([^' ]+)'?", sql)
        rows = sorted(self.tables.get(table, []), key=lambda r: r[pk])
        if last:
            rows = [r for r in rows if str(r[pk]) > last.group(1)]
        return [{"row": r} for r in rows[:size]]


def ygo(i):
    return {"id": i, "name": f"Card {i}", "card_type": "Spell", "def": None, "atk": None, "synced_at": "2026-01-01T00:00:00+00:00"}


def test_sync_upserts_pages_and_removes_stale():
    YgoCard.objects.create(id=99, name="Gone", card_type="Trap")  # no longer exists in Supabase
    rows = {"ygoprodeck_cards": [{**ygo(i), "def": 7 if i == 1 else None} for i in range(1, 6)],
            "ygoprodeck_print_codes": [{"set_code": "A-1", "card_id": 1, "set_name": None, "set_rarity": None}]}
    stats = sync_cards(FakeSource(rows))
    assert stats["ygoprodeck_cards"] == [5, 1]
    assert YgoCard.objects.get(id=1).defense == 7 and not YgoCard.objects.filter(id=99).exists()
    assert sync_cards(FakeSource(rows))["ygoprodeck_cards"] == [5, 0]  # idempotent


def test_sync_refuses_empty_source_and_schema_drift():
    YgoCard.objects.create(id=1, name="Keep", card_type="Spell")
    with pytest.raises(SourceError):
        sync_cards(FakeSource({}))
    assert YgoCard.objects.filter(id=1).exists()
    with pytest.raises(SourceError, match="schema drift"):
        sync_cards(FakeSource({"ygoprodeck_cards": [{**ygo(1), "neue_spalte": 1}]}))
    assert YgoCard.objects.get(id=1).name == "Keep"  # transaction rolled back


def test_iregex_and_not_istartswith_filters(api):
    sc("Sol Ring", type_line="Artifact")
    sc("Ring of Sol", type_line="Basic Land — Forest")
    sc("Console", type_line="Artifact")
    names = lambda q: {r["name"] for r in api.get(f"/api/scryfall-cards/?{q}").json()["results"]}
    assert names(r"name__iregex=\ysol") == {"Sol Ring", "Ring of Sol"}  # word boundary: not "Console"
    assert names("type_line__not_istartswith=Basic Land") == {"Sol Ring", "Console"}
    assert api.get("/api/scryfall-cards/?name__iregex=" + "a" * 101).status_code == 400
