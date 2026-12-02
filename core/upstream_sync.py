"""Kartendaten direkt von den Quellen (Scryfall-Bulk, YGOPRODeck) in die Django-Mirror-Tabellen - ohne Supabase.
Port von scripts/sync-scryfall-cards.mjs und scripts/sync-ygoprodeck-cards.mjs (gleiche Feldauswahl).
Gelöscht wird nur nach einem vollständigen Lauf, nie nach einem Teilergebnis."""
import gzip
import json
import time
from decimal import Decimal, InvalidOperation

import requests
from django.db import transaction
from django.utils import timezone

from .models import ScryfallCard, YgoCard, YgoPrintCode

UA = {"User-Agent": "TCGVault/1.0 (mathias-mayer.de)"}
BATCH = 1000
MIN_KEEP_RATIO = 0.9  # liefert die Quelle weniger als 90 % des Bestands, wird nichts gelöscht


class SyncError(Exception):
    pass


def _dec(value, positive_only=False):
    try:
        d = Decimal(str(value))
    except (InvalidOperation, TypeError):
        return None
    if not d.is_finite() or (positive_only and d <= 0):
        return None
    return d


def _upsert(model, objs):
    names = [f.attname for f in model._meta.concrete_fields if not f.primary_key]
    model.objects.bulk_create(objs, batch_size=BATCH, update_conflicts=True,
                              unique_fields=[model._meta.pk.attname], update_fields=names)


# ------------------------------------------------------------------ Scryfall
def scryfall_row(raw, now):
    faces = raw.get("card_faces") or [{}]
    first = faces[0] if faces else {}
    sid, code, number = raw.get("id"), raw.get("set"), raw.get("collector_number")
    if not all(isinstance(v, str) for v in (sid, code, number)):
        return None
    oracle = raw.get("oracle_id") or first.get("oracle_id")  # reversible_card: oracle_id nur je Seite
    if not oracle or str(raw.get("lang") or "en") not in ("en", "de"):  # nur EN/DE (Anzeigesprachen der App)
        return None
    prices, img = raw.get("prices") or {}, raw.get("image_uris") or {}
    face_img = first.get("image_uris") or {}
    return ScryfallCard(
        id=sid, oracle_id=oracle, name=str(raw.get("name") or ""), printed_name=raw.get("printed_name"),
        lang=str(raw.get("lang") or "en"), image_url=img.get("normal") or face_img.get("normal"),
        image_url_small=img.get("small") or face_img.get("small"), set_code=code, set_name=str(raw.get("set_name") or ""),
        collector_number=number, rarity=str(raw.get("rarity") or ""), released_at=raw.get("released_at"),
        color_identity=raw.get("color_identity") or [], mana_cost=raw.get("mana_cost") or first.get("mana_cost"),
        cmc=_dec(raw.get("cmc") or 0) or Decimal(0), type_line=str(raw.get("type_line") or ""),
        keywords=raw.get("keywords") or [], legalities=raw.get("legalities"), edhrec_rank=raw.get("edhrec_rank"),
        power=raw.get("power") or first.get("power"), toughness=raw.get("toughness") or first.get("toughness"),
        game_changer=bool(raw.get("game_changer")), price_eur=_dec(prices.get("eur")) if prices.get("eur") else None,
        price_eur_foil=_dec(prices.get("eur_foil")) if prices.get("eur_foil") else None,
        price_usd=_dec(prices.get("usd")) if prices.get("usd") else None,
        price_usd_foil=_dec(prices.get("usd_foil")) if prices.get("usd_foil") else None,
        cardmarket_url=(raw.get("purchase_uris") or {}).get("cardmarket"), synced_at=now)


def iter_scryfall_lines(timeout=60):
    info = requests.get("https://api.scryfall.com/bulk-data", headers=UA, timeout=timeout)
    if not info.ok:
        raise SyncError(f"bulk-data fehlgeschlagen ({info.status_code})")
    entry = next((e for e in info.json()["data"] if e["type"] == "all_cards"), None)
    if not entry:
        raise SyncError('"all_cards" fehlt im bulk-data-Verzeichnis')
    res = requests.get(entry["jsonl_download_uri"], headers=UA, stream=True, timeout=timeout)
    if not res.ok:
        raise SyncError(f"Bulk-Download fehlgeschlagen ({res.status_code})")
    # JSONL: eine Karte pro Zeile (Kommas/Klammern werden beim Parsen trotzdem toleriert)
    with gzip.GzipFile(fileobj=res.raw) as fh:
        for line in fh:
            yield line


def sync_scryfall(lines=None, progress=lambda *_: None) -> dict:
    now, batch, seen = timezone.now(), [], 0
    before = ScryfallCard.objects.count()
    for line in lines if lines is not None else iter_scryfall_lines():
        text = line.decode() if isinstance(line, bytes) else line
        text = text.strip().rstrip(",")
        if text in ("", "[", "]"):
            continue
        try:
            obj = scryfall_row(json.loads(text), now)
        except ValueError:
            continue
        if obj:
            batch.append(obj)
        if len(batch) >= BATCH:
            _upsert(ScryfallCard, batch)
            seen += len(batch)
            batch = []
            progress("scryfall_cards", seen)
    if batch:
        _upsert(ScryfallCard, batch)
        seen += len(batch)
    if seen == 0:
        raise SyncError("Scryfall lieferte 0 verwertbare Karten - nichts gelöscht")
    stale = ScryfallCard.objects.filter(synced_at__lt=now)
    old = stale.count()
    if old and seen < MIN_KEEP_RATIO * before:  # Quelle wirkt unvollständig: nichts löschen
        return {"upserted": seen, "deleted": 0, "delete_skipped": old}
    return {"upserted": seen, "deleted": stale.delete()[0], "delete_skipped": 0}


# ------------------------------------------------------------------ YGOPRODeck
def ygo_card(raw, now):
    price = (raw.get("card_prices") or [{}])[0]
    first_set = (raw.get("card_sets") or [{}])[0]
    img = (raw.get("card_images") or [{}])[0]
    return YgoCard(
        id=raw["id"], name=str(raw.get("name") or ""), card_type=str(raw.get("type") or ""), attribute=raw.get("attribute"),
        atk=raw.get("atk"), defense=raw.get("def"), image_url=img.get("image_url"), image_url_small=img.get("image_url_small"),
        price_eur=_dec(price.get("cardmarket_price"), True), price_usd=_dec(price.get("tcgplayer_price"), True),
        set_name=first_set.get("set_name"), rarity=first_set.get("set_rarity"),
        banlist_status=(raw.get("banlist_info") or {}).get("ban_tcg"), synced_at=now)


def ygo_codes(raw):
    return [YgoPrintCode(set_code=s["set_code"], card_id=raw["id"], set_name=s.get("set_name"), set_rarity=s.get("set_rarity"))
            for s in raw.get("card_sets") or [] if isinstance(s.get("set_code"), str) and s["set_code"]]


def _get(url, params=None, retries=3, timeout=60):
    for attempt in range(1, retries + 1):
        try:
            res = requests.get(url, params=params, headers=UA, timeout=timeout)
            if res.status_code == 400 and params and "cardset" in params:
                return []  # YGOPRODeck: 400 statt leerer Liste bei leerem Set
            if not res.ok:
                raise SyncError(f"{url} fehlgeschlagen ({res.status_code})")
            return res.json() if params is None and "cardsets" in url else res.json().get("data", [])
        except (requests.RequestException, ValueError, SyncError):
            if attempt == retries:
                raise
            time.sleep(2 * attempt)


def sync_ygoprodeck(delay=0.4, progress=lambda *_: None) -> dict:
    """misc=yes liefert für stark nachgedruckte Karten unvollständige card_sets - vollständig nur je Set (cardset=)."""
    now = timezone.now()
    cards = {c["id"]: ygo_card(c, now) for c in _get("https://db.ygoprodeck.com/api/v7/cardinfo.php", {"misc": "yes"})
             if isinstance(c.get("id"), int)}
    if not cards:
        raise SyncError("YGOPRODeck lieferte 0 Karten - nichts gelöscht")
    codes, failed = {}, 0
    sets = _get("https://db.ygoprodeck.com/api/v7/cardsets.php")
    for i, s in enumerate(sets):
        try:
            for raw in _get("https://db.ygoprodeck.com/api/v7/cardinfo.php", {"cardset": s["set_name"]}):
                if not isinstance(raw.get("id"), int):
                    continue
                cards.setdefault(raw["id"], ygo_card(raw, now))  # Karten, die im misc=yes-Dump fehlen (FK!)
                for c in ygo_codes(raw):
                    codes[c.set_code] = c
        except (requests.RequestException, ValueError, SyncError):
            failed += 1
        if (i + 1) % 100 == 0:
            progress("ygoprodeck_sets", i + 1)
        time.sleep(delay)
    with transaction.atomic():
        _upsert(YgoCard, list(cards.values()))
        _upsert(YgoPrintCode, list(codes.values()))
        deleted = 0
        if not failed:  # nur nach vollständigem Lauf aufräumen
            deleted = YgoCard.objects.filter(synced_at__lt=now).delete()[0]
            deleted += YgoPrintCode.objects.exclude(set_code__in=list(codes)).delete()[0]
    return {"cards": len(cards), "print_codes": len(codes), "sets_failed": failed, "deleted": deleted}
