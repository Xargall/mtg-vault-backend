import json
from unittest.mock import patch

import pytest
import requests
from django.test import override_settings
from rest_framework.test import APIClient

from core import proxies
from core.models import User, UserSecret

pytestmark = pytest.mark.django_db


class Resp:
    def __init__(self, data=None, status=200, text=None, headers=None, chunks=()):
        self.status_code, self._data, self.headers, self._chunks = status, data, headers or {}, chunks
        self.text = text if text is not None else json.dumps(data)
        self.content = self.text.encode()
        self.ok = status < 400

    def json(self):
        if self._data is None:
            raise ValueError("no json")
        return self._data

    def iter_content(self, n):
        return iter(self._chunks)


@pytest.fixture
def api():
    c = APIClient()
    c.force_authenticate(User.objects.create_user("a@example.com"))
    return c


@pytest.fixture
def upstream():
    """Fängt jeden ausgehenden HTTP-Aufruf ab; `calls` enthält (Methode, URL, kwargs)."""
    state = {"calls": [], "resp": Resp({})}

    def fake(method, url, **kw):
        state["calls"].append((method, url, kw))
        r = state["resp"]
        if isinstance(r, Exception):
            raise r
        return r

    with patch("core.proxies.requests.request", fake), patch("core.proxies.time.sleep"):
        yield state


def post(api, name, body):
    return api.post(f"/api/proxy/{name}/", body, format="json")


def test_all_proxies_require_login():
    c = APIClient()
    for name in ("edhrec", "moxfield", "mtgo", "gemini", "commanderspellbook", "ygoprodeck-decks"):
        assert c.post(f"/api/proxy/{name}/", {}, format="json").status_code in (401, 403)
    assert c.get("/api/proxy/scryfall/cards/named").status_code in (401, 403)


# ---------------------------------------------------------------- Fehlerbehandlung (gemeinsam)
def test_upstream_errors_map_to_status_and_german_messages(api, upstream):
    upstream["resp"] = Resp({}, status=403)
    r = post(api, "edhrec", {"path": "pages/top/salt.json"})
    assert r.status_code == 403 and r.json() == {"error": "EDHREC-Anfrage fehlgeschlagen (403)"}
    upstream["resp"] = requests.Timeout()
    r = post(api, "edhrec", {"path": "pages/top/salt.json"})
    assert r.status_code == 504 and "zu lange" in r.json()["error"]
    upstream["resp"] = requests.ConnectionError()
    assert post(api, "edhrec", {"path": "pages/top/salt.json"}).json() == {"error": "Netzwerkfehler bei EDHREC-Anfrage"}


# ---------------------------------------------------------------- EDHREC
def test_edhrec_allowlist_and_404_becomes_empty_page(api, upstream):
    for bad in ("../etc/passwd", "pages/other/x.json", "pages/commanders/UPPER.json", "https://evil.test/x", None, 5):
        assert post(api, "edhrec", {"path": bad}).status_code == 400
    assert not upstream["calls"]  # nichts verlässt das System
    upstream["resp"] = Resp({}, status=404)
    assert post(api, "edhrec", {"path": "pages/commanders/atraxa-praetors-voice.json"}).json() == {
        "container": {"json_dict": {"cardlists": []}}}
    upstream["resp"] = Resp({"ok": 1})
    assert post(api, "edhrec", {"path": "pages/average-decks/x.json"}).json() == {"ok": 1}
    method, url, kw = upstream["calls"][-1]
    assert url == "https://json.edhrec.com/pages/average-decks/x.json" and kw["headers"]["Referer"] == "https://edhrec.com/"


# ---------------------------------------------------------------- Commander Spellbook
def test_commanderspellbook_validates_like_the_function(api, upstream):
    ok = {"main": [{"card": "Sol Ring", "quantity": 1}], "commanders": [{"card": "Atraxa", "quantity": 1}]}
    upstream["resp"] = Resp({"bracket": 3})
    r = post(api, "commanderspellbook", ok)
    assert r.json() == {"bracket": 3} and upstream["calls"][0][2]["json"] == ok
    assert post(api, "commanderspellbook", {**ok, "main": [{"card": "", "quantity": 1}]}).status_code == 400
    assert post(api, "commanderspellbook", {**ok, "main": [{"card": "x", "quantity": 0}]}).status_code == 400
    assert post(api, "commanderspellbook", {**ok, "main": [{"card": "x", "quantity": True}]}).status_code == 400
    assert post(api, "commanderspellbook", {**ok, "main": [{"card": "x", "quantity": 1}] * 601}).status_code == 400
    assert post(api, "commanderspellbook", {**ok, "commanders": [{"card": "x" * 257, "quantity": 1}]}).status_code == 400
    extra = {**ok, "evil": 1}
    post(api, "commanderspellbook", extra)
    assert set(upstream["calls"][-1][2]["json"]) == {"main", "commanders"}  # nur die zwei Felder gehen raus


# ---------------------------------------------------------------- Moxfield
def test_moxfield_needs_secret_ua_and_validates(api, upstream):
    with override_settings(MOXFIELD_USER_AGENT=""):
        assert post(api, "moxfield", {"fmt": "commander"}).status_code == 500
    with override_settings(MOXFIELD_USER_AGENT="SECRET-UA"):
        upstream["resp"] = Resp({"data": []})
        assert post(api, "moxfield", {"fmt": "commander", "sort": "recent", "pageSize": 99, "hubName": "Tokens"}).status_code == 200
        method, url, kw = upstream["calls"][-1]
        assert kw["headers"]["User-Agent"] == "SECRET-UA"
        assert "fmt=commander" in url and "sortType=updated" in url and "pageSize=20" in url and "hubName=Tokens" in url
        assert post(api, "moxfield", {"mode": "deck", "deckId": "abc_DEF-1"}).status_code == 200
        assert upstream["calls"][-1][1] == "https://api2.moxfield.com/v3/decks/all/abc_DEF-1"
        for bad in ({"fmt": "Commander!"}, {"fmt": "x", "hubName": "<script>"}, {"mode": "deck", "deckId": "../x"}, {"mode": "deck"}):
            assert post(api, "moxfield", bad).status_code == 400
        assert "SECRET-UA" not in json.dumps(post(api, "moxfield", {"fmt": "BAD"}).json())  # nie in Antworten


# ---------------------------------------------------------------- YGOPRODeck
def test_ygoprodeck_decks_collapses_card_lists(api, upstream):
    upstream["resp"] = Resp([{"deckNum": 1, "deck_name": "D", "format": "TCG", "deck_views": 5, "deck_price": "1.0",
                              "pretty_url": "d", "main_deck": json.dumps(["1", "1", "2"]), "extra_deck": "kaputt", "side_deck": None}])
    r = post(api, "ygoprodeck-decks", {"category": "meta decks", "limit": 999, "offset": -4})
    deck = r.json()[0]
    assert deck["mainDeck"] == [{"cardId": "1", "quantity": 2}, {"cardId": "2", "quantity": 1}]
    assert deck["extraDeck"] == [] and deck["sideDeck"] == [] and deck["name"] == "D" and deck["tournamentName"] is None
    url = upstream["calls"][0][1]
    assert "limit=25" in url and "offset=0" in url and "sort=Deck+Views" in url
    assert post(api, "ygoprodeck-decks", {"category": "https://evil"}).status_code == 400


# ---------------------------------------------------------------- MTGO
EVENT_PAGE = """<script>window.MTGO.decklists.data = {"description": "Standard Challenge 32", "final_rank": [{"loginid": 1, "rank": 1}],
 "standings": [{"loginid": 2, "rank": 9}], "decklists": [
 {"loginid": 1, "player": "Ann", "main_deck": [{"qty": "4", "card_attributes": {"card_name": "Island"}}],
  "sideboard_deck": [{"qty": 2, "card_attributes": {"card_name": "Negate"}}]},
 {"loginid": 2, "player": "Bob", "main_deck": [{"qty": 1, "card_attributes": {"card_name": "Opt"}}], "sideboard_deck": []},
 {"loginid": 3, "player": "NoDeck", "main_deck": []}]};</script><p>x</p>"""


def test_mtgo_event_and_listing_parsing(api, upstream):
    upstream["resp"] = Resp(text=EVENT_PAGE)
    d = post(api, "mtgo", {"mode": "event", "slug": "standard-challenge-32-2026-09-1412854105"}).json()
    assert d["title"] == "Standard Challenge 32" and [x["player"] for x in d["decks"]] == ["Ann", "Bob"]
    assert (d["decks"][0]["rank"], d["decks"][0]["rankType"]) == (1, "final")
    assert (d["decks"][1]["rank"], d["decks"][1]["rankType"]) == (9, "swiss")
    assert d["decks"][0]["mainboard"] == [{"name": "Island", "quantity": 4}] and d["decks"][0]["sideboard"][0]["name"] == "Negate"
    upstream["resp"] = Resp(text=EVENT_PAGE.replace("window.MTGO", "nothing"))
    assert post(api, "mtgo", {"mode": "event", "slug": "x"}).json() == {"title": "", "decks": []}

    links = "".join(f'<a href="/decklist/standard-challenge-32-2026-09-{i}"> Standard  Challenge\n {i} </a>' for i in range(10))
    upstream["resp"] = Resp(text=links + '<a href="/decklist/modern-challenge-64-1">M</a><a href="/decklist/standard-challenge-32-2026-09-0">dup</a>')
    events = post(api, "mtgo", {"format": "standard"}).json()["events"]
    assert len(events) == 8 and events[0] == {"slug": "standard-challenge-32-2026-09-0", "title": "Standard Challenge 0"}
    assert len({e["slug"] for e in events}) == 8 and all("modern" not in e["slug"] for e in events)
    for bad in ({"format": "Standard"}, {"format": "a" * 21}, {"mode": "event", "slug": "../x"}, {"mode": "event", "slug": "UPPER"}):
        assert post(api, "mtgo", bad).status_code == 400


# ---------------------------------------------------------------- Scryfall
def test_scryfall_relays_path_query_and_status_but_only_to_its_host(api, upstream):
    upstream["resp"] = Resp({"object": "card"}, status=200, headers={"content-type": "application/json"})
    r = api.get("/api/proxy/scryfall/cards/named?exact=Sol+Ring&set=c21")
    assert r.status_code == 200 and r.json() == {"object": "card"}
    method, url, kw = upstream["calls"][0]
    assert url == "https://api.scryfall.com/cards/named?exact=Sol+Ring&set=c21" and "TCGVault" in kw["headers"]["User-Agent"]
    upstream["resp"] = Resp({"object": "error"}, status=404, headers={"content-type": "application/json"})
    assert api.get("/api/proxy/scryfall/cards/zzz").status_code == 404  # Status wird durchgereicht
    n = len(upstream["calls"])
    for bad in ("cards/../../x", "cards/%00", "http://evil.test", "a b"):
        assert api.get(f"/api/proxy/scryfall/{bad}").status_code in (400, 404)
    assert len(upstream["calls"]) == n


def test_scryfall_bulk_streams_without_content_disposition(api, upstream):
    upstream["resp"] = Resp(text="", headers={"content-type": "application/gzip", "content-length": "6",
                                              "content-disposition": "attachment"}, chunks=[b"abc", b"def"])
    r = api.get("/api/proxy/scryfall-bulk/default-cards/x.jsonl.gz")
    assert b"".join(r.streaming_content) == b"abcdef" and r["Content-Length"] == "6"
    assert "Content-Disposition" not in r and "immutable" in r["Cache-Control"]
    assert upstream["calls"][0][1] == "https://data.scryfall.io/default-cards/x.jsonl.gz"
    upstream["resp"] = Resp(text="", status=404)
    assert api.get("/api/proxy/scryfall-bulk/x").status_code == 404


# ---------------------------------------------------------------- Gemini
GEMINI_OK = {"candidates": [{"content": {"parts": [{"text": " MSH 82 DE \n"}]}}]}


def test_gemini_prefers_user_key_then_shared_key_and_sends_key_in_header(api, upstream):
    user = User.objects.get()
    with override_settings(GEMINI_API_KEY=""):
        r = post(api, "gemini", {"imageBase64": "aGk=", "game": "mtg"})
        assert r.status_code == 403 and r.json()["error"] == "NO_API_KEY"
    with override_settings(GEMINI_API_KEY="SHARED"):
        upstream["resp"] = Resp(GEMINI_OK)
        assert post(api, "gemini", {"imageBase64": "aGk="}).json() == {"text": "MSH 82 DE"}
        assert upstream["calls"][-1][2]["headers"]["x-goog-api-key"] == "SHARED"
        secret = UserSecret(user=user, name="gemini_api_key")
        secret.set_value("USERKEY")
        secret.save()
        post(api, "gemini", {"imageBase64": "aGk=", "game": "yugioh"})
        method, url, kw = upstream["calls"][-1]
        assert kw["headers"]["x-goog-api-key"] == "USERKEY" and "key=" not in url and "USERKEY" not in url
        assert kw["json"]["generationConfig"] == {"temperature": 0}
        assert "Yu-Gi-Oh" in kw["json"]["contents"][0]["parts"][1]["text"]
        upstream["resp"] = Resp({"candidates": []})
        assert post(api, "gemini", {"imageBase64": "aGk="}).json() == {"text": "UNKNOWN"}
        upstream["resp"] = Resp({}, status=429)
        assert post(api, "gemini", {"imageBase64": "aGk="}).status_code == 429


def test_gemini_validation_prompts_and_key_test(api, upstream):
    assert post(api, "gemini", {}).status_code == 400
    assert post(api, "gemini", {"imageBase64": "x" * (proxies.MAX_IMAGE_B64 + 1)}).status_code == 400
    from core import gemini_prompts as p
    assert "Pokémon" in p.POKEMON_PROMPT and "UNKNOWN" in p.MTG_PROMPT and "SDAZ-DE001" in p.YUGIOH_PROMPT
    with patch("core.proxies.requests.get", return_value=Resp({}, status=400)):
        assert post(api, "gemini", {"testApiKey": "bad"}).json() == {"valid": False, "error": "Ungültiger API Key"}
    with patch("core.proxies.requests.get", return_value=Resp({})) as g:
        assert post(api, "gemini", {"testApiKey": "good"}).json() == {"valid": True}
        assert g.call_args.kwargs["headers"] == {"x-goog-api-key": "good"}
    with patch("core.proxies.requests.get", side_effect=requests.ConnectionError):
        assert post(api, "gemini", {"testApiKey": "x"}).json()["valid"] is False
