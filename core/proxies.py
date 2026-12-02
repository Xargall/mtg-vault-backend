"""Ports der Supabase Edge Functions (moxfield, edhrec, mtgo, scryfall, ygoprodeck-decks, commanderspellbook,
gemini-ocr). Eingaben und Antwortformen sind identisch zu den Functions, damit der Client nur die URL wechselt.
Alle Upstream-Hosts sind fest verdrahtet und jede Eingabe wird per Allowlist/Regex geprüft - nie ein offener Proxy.
Fehler: {"error": "..."} mit dem Upstream-Status (Netzwerk/Timeout -> 504)."""
import json
import re
import threading
import time
from html.parser import HTMLParser

import requests
from django.conf import settings
from django.http import HttpResponse, StreamingHttpResponse
from rest_framework.decorators import api_view, throttle_classes
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle

from .gemini_prompts import MTG_PROMPT, POKEMON_PROMPT, YUGIOH_PROMPT
from .models import UserSecret

TIMEOUT = 15
BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/131.0.0.0 Safari/537.36")


class Upstream(APIException):
    def __init__(self, message: str, status: int = 502):
        super().__init__({"error": message})
        self.status_code = status


def bad(message: str):
    return Upstream(message, 400)


def fetch(method, url, *, label, headers=None, json_body=None, timeout=TIMEOUT, stream=False):
    try:
        return requests.request(method, url, headers=headers, json=json_body, timeout=timeout, stream=stream)
    except requests.Timeout:
        raise Upstream(f"{label}-Anfrage hat zu lange gedauert", 504)
    except requests.RequestException:
        raise Upstream(f"Netzwerkfehler bei {label}-Anfrage", 504)


def ok_json(res, label):
    if not res.ok:
        raise Upstream(f"{label}-Anfrage fehlgeschlagen ({res.status_code})", res.status_code)
    try:
        return res.json()
    except ValueError:
        raise Upstream(f"{label}-Antwort ist kein gültiges JSON", 502)


def body_of(request) -> dict:
    if not isinstance(request.data, dict):
        raise bad("Ungültige Anfrage")
    return request.data


# ------------------------------------------------------------------ EDHREC
EDHREC_PATH = re.compile(r"^pages/(average-decks|commanders)/[a-z0-9-]+\.json$|^pages/top/salt\.json$")


@api_view(["POST"])
def edhrec(request):
    path = body_of(request).get("path")
    if not isinstance(path, str) or not EDHREC_PATH.match(path):
        raise bad("Ungültiger EDHREC-Pfad")
    res = fetch("GET", f"https://json.edhrec.com/{path}", label="EDHREC", headers={
        "User-Agent": BROWSER_UA, "Accept": "application/json", "Referer": "https://edhrec.com/", "Origin": "https://edhrec.com"})
    if res.status_code == 404:  # Karte/Commander ohne Seite: leere Liste statt Fehler (wie die Function)
        return Response({"container": {"json_dict": {"cardlists": []}}})
    return Response(ok_json(res, "EDHREC"))


# ------------------------------------------------------------------ Commander Spellbook
MAX_MAIN, MAX_COMMANDERS, MAX_NAME = 600, 12, 256


def _card_list(value, limit):
    return (isinstance(value, list) and len(value) <= limit and all(
        isinstance(i, dict) and isinstance(i.get("card"), str) and 0 < len(i["card"]) <= MAX_NAME
        and isinstance(i.get("quantity"), int) and not isinstance(i["quantity"], bool) and i["quantity"] >= 1 for i in value))


@api_view(["POST"])
def commanderspellbook(request):
    body = body_of(request)
    if not _card_list(body.get("main"), MAX_MAIN):
        raise bad("Ungültige Hauptdeck-Kartenliste")
    if not _card_list(body.get("commanders"), MAX_COMMANDERS):
        raise bad("Ungültige Commander-Liste")
    res = fetch("POST", "https://backend.commanderspellbook.com/estimate-bracket", label="Commander-Spellbook",
                json_body={"main": body["main"], "commanders": body["commanders"]})
    return Response(ok_json(res, "Commander-Spellbook"))


# ------------------------------------------------------------------ Moxfield
SORT_MAP = {"mostLiked": ("likes", "descending"), "mostViewed": ("views", "descending"), "recent": ("updated", "descending")}
FORMAT_RE, HUB_RE, DECK_ID_RE = re.compile(r"^[a-z0-9]{1,30}$"), re.compile(r"^[a-zA-Z0-9 '-]{1,60}$"), re.compile(r"^[a-zA-Z0-9_-]{1,40}$")
_moxfield_lock, _moxfield_last = threading.Lock(), [0.0]


def _moxfield_pace():
    # shortcut: Moxfield erlaubt <= 1 Anfrage/s; hier pro Prozess erzwungen (Gunicorn-Worker zählen einzeln), bei mehreren Nutzern auf geteilten Zähler umstellen
    with _moxfield_lock:
        wait = 1.0 - (time.monotonic() - _moxfield_last[0])
        if wait > 0:
            time.sleep(wait)
        _moxfield_last[0] = time.monotonic()


def _int(value, default):
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else default


@api_view(["POST"])
def moxfield(request):
    if not settings.MOXFIELD_USER_AGENT:
        raise Upstream("MOXFIELD_USER_AGENT ist nicht konfiguriert", 500)
    body = body_of(request)
    if body.get("mode") == "deck":
        deck_id = body.get("deckId")
        if not isinstance(deck_id, str) or not DECK_ID_RE.match(deck_id):
            raise bad("Ungültige Deck-ID")
        url = f"https://api2.moxfield.com/v3/decks/all/{deck_id}"
    else:
        fmt, hub = body.get("fmt"), body.get("hubName")
        if not isinstance(fmt, str) or not FORMAT_RE.match(fmt):
            raise bad("Ungültiges Format")
        if hub is not None and (not isinstance(hub, str) or not HUB_RE.match(hub)):
            raise bad("Ungültiger Hub-Name")
        sort_type, direction = SORT_MAP.get(body.get("sort"), SORT_MAP["mostLiked"])
        params = {"fmt": fmt, "sortType": sort_type, "sortDirection": direction,
                  "pageSize": min(20, max(1, _int(body.get("pageSize"), 20))), "pageNumber": max(1, _int(body.get("pageNumber"), 1))}
        if hub:
            params["hubName"] = hub
        url = "https://api2.moxfield.com/v2/decks/search?" + requests.compat.urlencode(params)
    _moxfield_pace()
    res = fetch("GET", url, label="Moxfield", headers={
        "User-Agent": settings.MOXFIELD_USER_AGENT, "Accept": "application/json",
        "Referer": "https://www.moxfield.com/", "Origin": "https://www.moxfield.com"})
    return Response(ok_json(res, "Moxfield"))


# ------------------------------------------------------------------ YGOPRODeck Deck-Browser
YGO_CATEGORIES = {
    "Tournament Meta Decks", "Tournament Meta Decks OCG", "Tournament Meta Decks Worlds", "Tournament Meta Decks (Genesys)",
    "meta decks", "non-meta decks", "theorycrafting decks", "master duel decks", "genesys decks", "speed duel decks",
    "goat format decks", "edison format decks", "domain format decks", "trinity format decks", "worlds format decks",
    "world championship decks", "anime decks", "fun/casual decks",
}
YGO_SORTS = {"Deck Views", "Date", "Comments", "Updated"}


def _quantities(raw):
    """getDecks.php liefert Kartenlisten als JSON-STRING mit einer ID je Kopie -> [{cardId, quantity}]."""
    try:
        ids = json.loads(raw) if raw else []
    except ValueError:
        return []
    counts: dict[str, int] = {}
    for i in ids if isinstance(ids, list) else []:
        counts[str(i)] = counts.get(str(i), 0) + 1
    return [{"cardId": k, "quantity": v} for k, v in counts.items()]


@api_view(["POST"])
def ygoprodeck_decks(request):
    body = body_of(request)
    if body.get("category") not in YGO_CATEGORIES:
        raise bad("Ungültige Kategorie")
    sort = body.get("sort") if body.get("sort") in YGO_SORTS else "Deck Views"
    params = {"_sft_category": body["category"], "sort": sort, "limit": min(25, max(1, _int(body.get("limit"), 25))),
              "offset": max(0, _int(body.get("offset"), 0))}
    res = fetch("GET", "https://ygoprodeck.com/api/decks/getDecks.php?" + requests.compat.urlencode(params), label="YGOPRODeck",
                headers={"Accept": "application/json", "User-Agent": "Mozilla/5.0 (compatible; TCGVaultBot/1.0; +https://ygoprodeck.com)"})
    raw = ok_json(res, "YGOPRODeck")
    if not isinstance(raw, list):
        raise Upstream("YGOPRODeck-Antwort hat ein unerwartetes Format", 502)
    return Response([{
        "deckNum": d.get("deckNum"), "name": d.get("deck_name"), "format": d.get("format"), "views": d.get("deck_views"),
        "price": d.get("deck_price"), "prettyUrl": d.get("pretty_url"), "tournamentName": d.get("tournamentName"),
        "tournamentPlacement": d.get("tournamentPlacement"), "mainDeck": _quantities(d.get("main_deck")),
        "extraDeck": _quantities(d.get("extra_deck")), "sideDeck": _quantities(d.get("side_deck")),
    } for d in raw if isinstance(d, dict)])


# ------------------------------------------------------------------ MTGO
MTGO_FORMAT_RE, MTGO_SLUG_RE, MAX_EVENTS = re.compile(r"^[a-z]{1,20}$"), re.compile(r"^[a-z0-9-]{1,120}$"), 8


class _Links(HTMLParser):
    def __init__(self, prefix):
        super().__init__()
        self.prefix, self.links, self._open = prefix, [], None

    def handle_starttag(self, tag, attrs):
        href = dict(attrs).get("href") or ""
        if tag == "a" and href.startswith(self.prefix):
            self._open = [href, ""]
            self.links.append(self._open)

    def handle_data(self, data):
        if self._open:
            self._open[1] += data

    def handle_endtag(self, tag):
        if tag == "a":
            self._open = None


def parse_events(html: str, fmt: str):
    parser = _Links(f"/decklist/{fmt}-challenge-")
    parser.feed(html)
    seen, events = set(), []
    for href, text in parser.links:
        slug = href.removeprefix("/decklist/")
        if slug and slug not in seen and MTGO_SLUG_RE.match(slug):
            seen.add(slug)
            events.append({"slug": slug, "title": " ".join(text.split())})
            if len(events) >= MAX_EVENTS:
                break
    return events


def extract_embedded(html: str):
    """Die Eventseite liefert den Turnierstand als Inline-JSON (`window.MTGO.decklists.data = {...}`)."""
    marker = "window.MTGO.decklists.data = "
    start = html.find(marker)
    if start == -1:
        return None
    try:
        return json.JSONDecoder().raw_decode(html, start + len(marker))[0]
    except ValueError:
        return None


def _cards(entries):
    out = []
    for e in entries if isinstance(entries, list) else []:
        name = str(((e or {}).get("card_attributes") or {}).get("card_name") or "").strip()
        try:
            qty = int(float((e or {}).get("qty") or 0))
        except (TypeError, ValueError):
            qty = 0
        if name and qty > 0:
            out.append({"name": name, "quantity": qty})
    return out


def parse_event_decks(html: str):
    data = extract_embedded(html)
    if not isinstance(data, dict):
        return {"title": "", "decks": []}
    final = {str(r.get("loginid")): r.get("rank") for r in data.get("final_rank") or [] if r.get("loginid") is not None}
    swiss = {str(r.get("loginid")): r.get("rank") for r in data.get("standings") or [] if r.get("loginid") is not None}
    decks = []
    for d in data.get("decklists") or []:
        player, main = str(d.get("player") or "").strip(), _cards(d.get("main_deck"))
        if not player or not main:
            continue
        login = str(d.get("loginid") or "")
        rank, kind = ((final[login], "final") if login in final else (swiss[login], "swiss") if login in swiss else (None, None))
        decks.append({"player": player, "rank": rank, "rankType": kind, "mainboard": main, "sideboard": _cards(d.get("sideboard_deck"))})
    return {"title": str(data.get("description") or ""), "decks": decks}


def _mtgo_html(url):
    res = fetch("GET", url, label="MTGO", headers={"User-Agent": BROWSER_UA, "Accept": "text/html"})
    if not res.ok:
        raise Upstream(f"MTGO-Anfrage fehlgeschlagen ({res.status_code})", res.status_code)
    return res.text


@api_view(["POST"])
def mtgo(request):
    body = body_of(request)
    if body.get("mode") == "event":
        slug = body.get("slug")
        if not isinstance(slug, str) or not MTGO_SLUG_RE.match(slug):
            raise bad("Ungültiger Event-Slug")
        return Response(parse_event_decks(_mtgo_html(f"https://www.mtgo.com/decklist/{slug}")))
    fmt = body.get("format")
    if not isinstance(fmt, str) or not MTGO_FORMAT_RE.match(fmt):
        raise bad("Ungültiges Format")
    return Response({"events": parse_events(_mtgo_html("https://www.mtgo.com/decklists"), fmt)})


# ------------------------------------------------------------------ Scryfall
SCRYFALL_UA = {"User-Agent": "TCGVault/1.0 (mathias-mayer.de)", "Accept": "application/json"}
SCRYFALL_PATH = re.compile(r"^/[A-Za-z0-9/_.-]*$")  # nur harmlose Pfadzeichen (Scryfall-Pfade brauchen nicht mehr); ".." und "//" separat verworfen


@api_view(["GET"])
def scryfall(request, path=""):
    full = "/" + path
    if not SCRYFALL_PATH.match(full) or ".." in full or "//" in full:
        raise bad("Ungültiger Pfad")
    query = request.META.get("QUERY_STRING", "")
    res = fetch("GET", f"https://api.scryfall.com{full}" + (f"?{query}" if query else ""), label="Scryfall",
                headers=SCRYFALL_UA, timeout=25)
    return HttpResponse(res.content, status=res.status_code, content_type=res.headers.get("content-type", "application/json"))


@api_view(["GET"])
def scryfall_bulk(request, path=""):
    """Bulk-Dateien (data.scryfall.io) durchgereicht, ohne Content-Disposition (Safari-fetch-Problem), unveränderlich cachebar."""
    full = "/" + path
    if not SCRYFALL_PATH.match(full) or ".." in full or "//" in full:
        raise bad("Ungültiger Pfad")
    res = fetch("GET", f"https://data.scryfall.io{full}", label="Bulk-Data", headers=SCRYFALL_UA, timeout=60, stream=True)
    if not res.ok:
        raise Upstream("Bulk-Data-Download fehlgeschlagen", res.status_code or 502)
    out = StreamingHttpResponse(res.iter_content(64 * 1024), status=res.status_code,
                                content_type=res.headers.get("content-type", "application/gzip"))
    if res.headers.get("content-length"):
        out["Content-Length"] = res.headers["content-length"]
    out["Cache-Control"] = "public, max-age=604800, immutable"  # die URL enthält einen Zeitstempel, die Bytes ändern sich nie
    return out


# ------------------------------------------------------------------ Gemini
GEMINI = "https://generativelanguage.googleapis.com"
GEMINI_MODEL = "gemini-3.1-flash-lite"
MAX_IMAGE_B64 = 12 * 1024 * 1024  # ~9 MB Bild; größer ist kein Kamera-Ausschnitt mehr

class GeminiThrottle(UserRateThrottle):
    scope = "gemini"  # schützt den geteilten Fallback-Key vor Kostenexplosion


def _user_gemini_key(user):
    secret = UserSecret.objects.filter(user=user, name="gemini_api_key").first()
    return secret.get_value() if secret else None


@api_view(["POST"])
@throttle_classes([GeminiThrottle])
def gemini(request):
    body = body_of(request)
    if body.get("testApiKey"):  # "Key testen": Modellliste abfragen (billig, keine Bildkosten)
        key = body["testApiKey"]
        if not isinstance(key, str) or len(key) > 512:
            raise bad("Ungültiger Key")
        try:
            res = requests.get(f"{GEMINI}/v1beta/models", headers={"x-goog-api-key": key}, timeout=10)
        except requests.RequestException:
            return Response({"valid": False, "error": "Gemini konnte nicht erreicht werden"})
        return Response({"valid": True} if res.ok else {"valid": False, "error": "Ungültiger API Key"})

    image = body.get("imageBase64")
    if not isinstance(image, str) or not image:
        raise bad("imageBase64 fehlt")
    if len(image) > MAX_IMAGE_B64:
        raise bad("Bild zu groß")
    prompt = {"yugioh": YUGIOH_PROMPT, "pokemon": POKEMON_PROMPT}.get(body.get("game"), MTG_PROMPT)
    key = _user_gemini_key(request.user) or settings.GEMINI_API_KEY
    if not key:
        return Response({"error": "NO_API_KEY", "message": "Bitte hinterlege deinen Gemini API Key in den Einstellungen"}, status=403)
    res = fetch("POST", f"{GEMINI}/v1beta/models/{GEMINI_MODEL}:generateContent", label="Gemini", timeout=25,
                headers={"x-goog-api-key": key},  # Header statt ?key=, damit der Key in keinem URL-Log landet
                json_body={"contents": [{"parts": [{"inline_data": {"mime_type": "image/jpeg", "data": image}}, {"text": prompt}]}],
                           "generationConfig": {"temperature": 0}})  # exakte Textlesung, kein "kreatives" Raten
    if not res.ok:
        raise Upstream("Gemini-Anfrage fehlgeschlagen", res.status_code)
    try:
        text = res.json()["candidates"][0]["content"]["parts"][0]["text"]
    except (KeyError, IndexError, TypeError, ValueError):
        text = None
    return Response({"text": (text or "").strip() or "UNKNOWN"})
