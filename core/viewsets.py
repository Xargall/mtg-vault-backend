import uuid

from django.db import IntegrityError, transaction
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from .filters import RESERVED, apply_filters, apply_ordering
from .models import CollectionCard, Deck, DeckCard, Game, WishlistItem
from .serializers import (CollectionCardSerializer, DeckCardSerializer, DeckSerializer, GameSerializer,
                          WishlistItemSerializer)


class Conflict(ValidationError):
    status_code = status.HTTP_409_CONFLICT


class WhereDeleteMixin:
    @action(detail=False, methods=["delete"], url_path="where")
    def where(self, request):
        """Deletes all own rows that match the query filters (like `.delete().eq(...).in(...)` in PostgREST).
        Rejected without at least one filter, so a forgotten parameter never deletes everything."""
        if not any(k not in RESERVED for k in request.query_params):
            raise ValidationError("At least one filter is required")
        deleted, _ = self.get_queryset().delete()
        return Response({"deleted": deleted})


class OwnedViewSet(WhereDeleteMixin, viewsets.ModelViewSet):
    """RLS replacement: own rows only. PUT on an unknown ID creates it (idempotent upsert for the
    dual-write), bulk upserts a list. Other users' IDs behave as if they did not exist (404)."""

    owner_path = "user"  # path to the user, "deck__user" for DeckCard
    game_required = True  # convention: always filter lists by game
    game_path = "game"

    def get_queryset(self):
        qs = self.queryset.filter(**{self.owner_path: self.request.user})
        params = self.request.query_params
        if self.action == "by_card" and not params.get("game_id") and self.game_required:
            raise ValidationError({"game_id": "Required"})
        if self.game_path != "game" and params.get("game_id"):  # DeckCard: the game lives on the deck
            qs = qs.filter(**{self.game_path: params["game_id"]})
        fields = set(self.get_serializer().fields)
        qs = apply_filters(qs, params, fields, skip={"game_id"} if self.game_path != "game" else set())
        return apply_ordering(qs, params, fields)

    def owner_kwargs(self):
        return {"user": self.request.user}

    def _upsert(self, pk, data):
        model = self.queryset.model
        instance = self.get_queryset().filter(pk=pk).first()
        if instance is None and model.objects.filter(pk=pk).exists():
            raise NotFound()  # belongs to another user
        ser = self.get_serializer(instance, data=data)
        ser.is_valid(raise_exception=True)
        try:
            with transaction.atomic():
                ser.save(**({} if instance else {"id": pk, **self.owner_kwargs()}))
        except IntegrityError as e:  # e.g. another record with the same dedup key
            raise Conflict({"detail": str(e).splitlines()[0]})
        return ser.data, instance is None

    def update(self, request, *args, **kwargs):
        if kwargs.get("partial"):
            return super().update(request, *args, **kwargs)
        data, created = self._upsert(kwargs["pk"], request.data)
        return Response(data, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)

    @action(detail=False, methods=["post"])
    def bulk(self, request):
        if not isinstance(request.data, list):
            raise ValidationError("Expected a list")
        results = []
        with transaction.atomic():  # all or nothing
            for item in request.data:
                if not item.get("id"):
                    raise ValidationError("Every item needs an id")
                results.append(self._upsert(item["id"], item)[0])
        return Response(results)


class ByCardMixin:
    @action(detail=False, methods=["delete"], url_path="by-card")
    def by_card(self, request):
        card_id = request.query_params.get("card_id")
        if not card_id:
            raise ValidationError({"card_id": "Required"})
        deleted, _ = self.get_queryset().filter(card_id=card_id).delete()
        return Response({"deleted": deleted})


class CollectionCardViewSet(ByCardMixin, OwnedViewSet):
    queryset = CollectionCard.objects.all().order_by("created_at", "id")
    serializer_class = CollectionCardSerializer

    @action(detail=False, methods=["post"])
    def add(self, request):
        """Atomic "add card" (CollectionService.upsertOne): the same stack (game, card, foil, finish, language,
        set_code) is increased by `quantity`, otherwise a new one is created. Response: {row, merged, previous_quantity}."""
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        qty = d.get("quantity", 1)
        set_code = d.get("set_code") or None  # "" and None are the same stack (dedup key with Coalesce)
        key = {"user": request.user, "game": d["game"], "card_id": d["card_id"], "foil": d.get("foil", False),
               "finish": d.get("finish", "nonfoil"), "language": d.get("language", "de")}
        for attempt in (1, 2):  # 2nd attempt: a parallel request has just created the stack
            try:
                with transaction.atomic():
                    stack = CollectionCard.objects.select_for_update().filter(**key)
                    stack = stack.filter(set_code=set_code) if set_code else stack.filter(set_code__isnull=True)
                    existing = stack.first()
                    if existing:
                        previous = existing.quantity
                        existing.quantity += qty
                        if not existing.oracle_id and d.get("oracle_id"):  # self-heal old rows
                            existing.oracle_id = d["oracle_id"]
                        existing.save()
                        return Response({"row": self.get_serializer(existing).data, "merged": True, "previous_quantity": previous})
                    extra = {k: v for k, v in d.items() if k not in key and k not in ("set_code", "quantity", "game", "id")}
                    row = CollectionCard.objects.create(id=d.get("id") or uuid.uuid4(), quantity=qty, set_code=set_code,
                                                        **key, **extra)
                    return Response({"row": self.get_serializer(row).data, "merged": False, "previous_quantity": None},
                                    status=status.HTTP_201_CREATED)
            except IntegrityError:
                if attempt == 2:
                    raise


class WishlistItemViewSet(ByCardMixin, OwnedViewSet):
    queryset = WishlistItem.objects.all().order_by("created_at", "id")
    serializer_class = WishlistItemSerializer

    @action(detail=False, methods=["post"])
    def upsert(self, request):
        """Wishlist entry by natural key (game_id, card_id), like a PostgREST upsert with onConflict:
        fields that are not sent stay unchanged. `add_quantity` increases the quantity (WishlistService.addEntry)."""
        data = dict(request.data)
        add = data.pop("add_quantity", None)
        if add is not None and (not isinstance(add, int) or isinstance(add, bool) or add < 1):
            raise ValidationError({"add_quantity": "Positive integer expected"})
        if not data.get("game_id") or not data.get("card_id"):
            raise ValidationError("game_id and card_id are required")
        with transaction.atomic():
            existing = (WishlistItem.objects.select_for_update()
                        .filter(user=request.user, game_id=data["game_id"], card_id=data["card_id"]).first())
            if add is not None:
                data["quantity"] = (existing.quantity if existing else 0) + add
            ser = self.get_serializer(existing, data=data, partial=existing is not None)
            ser.is_valid(raise_exception=True)
            row = ser.save(**({} if existing else {"user": request.user}))
        return Response(self.get_serializer(row).data, status=status.HTTP_200_OK if existing else status.HTTP_201_CREATED)


class DeckViewSet(OwnedViewSet):
    queryset = Deck.objects.all().order_by("created_at", "id")
    serializer_class = DeckSerializer


class DeckCardViewSet(OwnedViewSet):
    queryset = DeckCard.objects.all().order_by("id")
    serializer_class = DeckCardSerializer
    owner_path = "deck__user"
    game_path = "deck__game"
    game_required = False

    def owner_kwargs(self):
        return {}


class GameViewSet(viewsets.ReadOnlyModelViewSet):
    authentication_classes = []  # public reference data as in Supabase: GameService loads it before sign-in
    permission_classes = [AllowAny]
    queryset = Game.objects.all().order_by("slug")
    serializer_class = GameSerializer
    pagination_class = None
