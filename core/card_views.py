"""Lese-API der Karten-Mirrors (Gegenstück zu den PostgREST-Tabellen und RPCs in Supabase).

Spaltennamen und Antwortformen sind identisch zu PostgREST, damit ein späteres Read-Failover im Angular-Client
dieselben Zeilen verarbeiten kann. Filter per Query-Parameter: `feld=x`, `feld__in=a&feld__in=b` (wiederholt, weil
Kartennamen Kommas enthalten), `feld__istartswith`, `feld__icontains`, `feld__isnull=true|false`, `ordering=feld`."""
from django.db import connection
from rest_framework import serializers, viewsets
from rest_framework.decorators import api_view
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from .models import ScryfallCard, YgoCard, YgoPrintCode

LOOKUPS = {"in", "istartswith", "icontains", "isnull"}


def _serializer(model_, field_names, **overrides):
    class Meta:
        model = model_
        fields = field_names

    return type(f"{model_.__name__}Serializer", (serializers.ModelSerializer,), {"Meta": Meta, **overrides})


ScryfallCardSerializer = _serializer(ScryfallCard, [f.name for f in ScryfallCard._meta.concrete_fields])
YgoCardSerializer = _serializer(
    YgoCard, ["id", "name", "card_type", "attribute", "atk", "def", "image_url", "image_url_small", "price_eur",
              "price_usd", "set_name", "rarity", "banlist_status", "synced_at"],
    **{"def": serializers.IntegerField(source="defense", read_only=True)},
)
YgoPrintCodeSerializer = _serializer(
    YgoPrintCode, ["set_code", "card_id", "set_name", "set_rarity"], card_id=serializers.IntegerField(read_only=True)
)


class CardViewSet(viewsets.ReadOnlyModelViewSet):
    """Filter nur auf freigegebenen Feldern; unbekannte Parameter/Felder -> 400 statt stilles Ignorieren."""

    filter_fields: set = set()
    default_ordering: str = "pk"
    RESERVED = {"limit", "offset", "ordering", "format"}

    def get_queryset(self):
        qs, params = self.queryset.all(), self.request.query_params
        for key in params:
            if key in self.RESERVED:
                continue
            field, _, lookup = key.partition("__")
            if field not in self.filter_fields or (lookup and lookup not in LOOKUPS):
                raise ValidationError({key: "Unbekannter Filter."})
            if lookup == "in":
                value = params.getlist(key)
            elif lookup == "isnull":
                value = params[key].lower() == "true"
            else:
                value = params[key]
            try:
                qs = qs.filter(**{self.model_field(key): value})
            except (ValueError, TypeError):
                raise ValidationError({key: "Ungültiger Wert."})
        ordering = params.get("ordering", self.default_ordering)
        if ordering.lstrip("-") not in self.filter_fields | {"pk"}:
            raise ValidationError({"ordering": "Unbekanntes Feld."})
        return qs.order_by(self.model_field(ordering), "pk")

    @staticmethod
    def model_field(key):  # API-Name -> Model-Feld ("def" ist in Python ein Keyword)
        head, _, rest = key.partition("__")
        neg = "-" if head.startswith("-") else ""
        return neg + {"def": "defense"}.get(head.lstrip("-"), head.lstrip("-")) + (f"__{rest}" if rest else "")


class ScryfallCardViewSet(CardViewSet):
    queryset = ScryfallCard.objects.all()
    serializer_class = ScryfallCardSerializer
    filter_fields = {"id", "oracle_id", "name", "set_code", "collector_number", "lang", "rarity", "edhrec_rank",
                     "type_line", "released_at"}


class YgoCardViewSet(CardViewSet):
    queryset = YgoCard.objects.all()
    serializer_class = YgoCardSerializer
    filter_fields = {"id", "name", "card_type", "attribute", "banlist_status", "atk", "def"}


class YgoPrintCodeViewSet(CardViewSet):
    queryset = YgoPrintCode.objects.all()
    serializer_class = YgoPrintCodeSerializer
    filter_fields = {"set_code", "card_id", "set_name", "set_rarity"}
    default_ordering = "set_code"


def _rows(sql, params):
    with connection.cursor() as c:
        c.execute(sql, params)
        cols = [d.name for d in c.description]
        return [dict(zip(cols, r)) for r in c.fetchall()]


def _int(request, name, default):
    try:
        return max(0, min(int(request.query_params.get(name, default)), 50))
    except ValueError:
        raise ValidationError({name: "Ganze Zahl erwartet."})


@api_view(["POST"])
def scryfall_cards_by_name(request):
    """RPC scryfall_cards_by_name: eine Zeile je Name (auch Vorderseiten-Name von DFC/Split/Adventure, aber nie
    Art-Series-Treffer mit Vorder- = Rückseitenname)."""
    names = request.data.get("names")
    if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
        raise ValidationError({"names": "Liste von Strings erwartet."})
    rows = _rows(
        """select distinct on (name) * from core_scryfallcard
           where name = any(%s) or (split_part(name, ' // ', 1) = any(%s)
                 and split_part(name, ' // ', 1) <> split_part(name, ' // ', 2))
           order by name, (printed_name is null) desc, released_at desc nulls last, id""",
        [names, names],
    )
    return Response(rows)


@api_view(["POST"])
def scryfall_cards_localized(request):
    """RPC scryfall_cards_localized: nur exakte (oracle_id, set_code, collector_number)-Treffer in der Zielsprache."""
    d = request.data
    try:
        oracle_ids, sets, numbers, lang = d["oracle_ids"], d["set_codes"], d["collector_numbers"], d["target_lang"]
    except KeyError as e:
        raise ValidationError({e.args[0]: "Pflichtfeld."})
    if not (len(oracle_ids) == len(sets) == len(numbers)) or not isinstance(lang, str):
        raise ValidationError("oracle_ids, set_codes und collector_numbers müssen gleich lang sein.")
    return Response(_rows(
        """select req.oracle_id, req.set_code, req.collector_number, m.name, m.printed_name, m.image_url, m.image_url_small
           from unnest(%s::uuid[], %s::text[], %s::text[]) as req(oracle_id, set_code, collector_number)
           join lateral (select sc.name, sc.printed_name, sc.image_url, sc.image_url_small from core_scryfallcard sc
                         where sc.oracle_id = req.oracle_id and sc.lang = %s and sc.set_code = req.set_code
                           and sc.collector_number = req.collector_number limit 1) m on true""",
        [oracle_ids, sets, numbers, lang],
    ))


@api_view(["GET"])
def match_yugioh_print_code(request):
    code = request.query_params.get("code", "")
    return Response(_rows(
        """select set_code, card_id, set_name, set_rarity, levenshtein(set_code, %s) as distance
           from core_ygoprintcode where levenshtein(set_code, %s) <= %s order by distance, set_code limit %s""",
        [code, code, _int(request, "max_distance", 2), _int(request, "limit", 5)],
    ))


@api_view(["GET"])
def match_yugioh_set_prefix(request):
    prefix = request.query_params.get("prefix", "")
    return Response(_rows(
        """with prefixes as (select distinct on (split_part(set_code, '-', 1)) split_part(set_code, '-', 1) as prefix, set_name
                            from core_ygoprintcode order by split_part(set_code, '-', 1))
           select prefix, set_name, levenshtein(prefix, %s) as distance from prefixes
           where levenshtein(prefix, %s) <= %s order by distance, prefix limit %s""",
        [prefix, prefix, _int(request, "max_distance", 2), _int(request, "limit", 15)],
    ))


@api_view(["GET"])
def match_yugioh_print_code_in_set(request):
    prefix, code = request.query_params.get("set_prefix", ""), request.query_params.get("code", "")
    return Response(_rows(
        """select set_code, card_id, set_name, set_rarity,
                  levenshtein(split_part(set_code, '-', 2), split_part(%s, '-', 2)) as distance
           from core_ygoprintcode where set_code like %s order by distance, set_code limit %s""",
        [code, prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "-%", _int(request, "limit", 5)],
    ))
