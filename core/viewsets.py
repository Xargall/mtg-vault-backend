from django.db import IntegrityError, transaction
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.response import Response

from .filters import apply_filters, apply_ordering
from .models import CollectionCard, Deck, DeckCard, Game, WishlistItem
from .serializers import (CollectionCardSerializer, DeckCardSerializer, DeckSerializer, GameSerializer,
                          WishlistItemSerializer)


class Conflict(ValidationError):
    status_code = status.HTTP_409_CONFLICT


class OwnedViewSet(viewsets.ModelViewSet):
    """RLS-Ersatz: nur eigene Zeilen. PUT auf eine unbekannte ID legt sie an (idempotenter Upsert für den
    Dual-Write), Bulk upsertet eine Liste. Fremde IDs verhalten sich wie nicht vorhanden (404)."""

    owner_path = "user"  # Pfad zum User, bei DeckCard "deck__user"
    game_required = True  # Konvention: Listen immer mit game filtern
    game_path = "game"

    def get_queryset(self):
        qs = self.queryset.filter(**{self.owner_path: self.request.user})
        params = self.request.query_params
        if self.action == "by_card" and not params.get("game_id") and self.game_required:
            raise ValidationError({"game_id": "Required"})
        if self.game_path != "game" and params.get("game_id"):  # DeckCard: Spiel steckt im Deck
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
            raise NotFound()  # gehört einem anderen User
        ser = self.get_serializer(instance, data=data)
        ser.is_valid(raise_exception=True)
        try:
            with transaction.atomic():
                ser.save(**({} if instance else {"id": pk, **self.owner_kwargs()}))
        except IntegrityError as e:  # z. B. anderer Datensatz mit gleichem Dedup-Key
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
        with transaction.atomic():  # alles oder nichts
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


class WishlistItemViewSet(ByCardMixin, OwnedViewSet):
    queryset = WishlistItem.objects.all().order_by("created_at", "id")
    serializer_class = WishlistItemSerializer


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
    queryset = Game.objects.all().order_by("slug")
    serializer_class = GameSerializer
    pagination_class = None
