"""Feldnamen und -formen entsprechen exakt den PostgREST-Zeilen von Supabase (user_id, game_id, deck_id, ...),
damit der Sync Zeilen unverändert durchreichen kann und ein späterer Read-Failover keine Umbenennung braucht."""
from rest_framework import serializers

from .models import CollectionCard, Deck, DeckCard, Game, WishlistItem


class IdSerializer(serializers.ModelSerializer):
    """`id` ist schreibbar: der Sync übernimmt die Supabase-UUID. Bei Updates wird sie ignoriert."""

    id = serializers.UUIDField(required=False)

    def update(self, instance, validated_data):
        validated_data.pop("id", None)
        return super().update(instance, validated_data)


class OwnedRowSerializer(IdSerializer):
    user_id = serializers.UUIDField(read_only=True)  # gesetzt wird immer der authentifizierte User
    game_id = serializers.PrimaryKeyRelatedField(source="game", queryset=Game.objects.all())


class GameSerializer(serializers.ModelSerializer):
    class Meta:
        model = Game
        fields = ["id", "slug", "name"]


class CollectionCardSerializer(OwnedRowSerializer):
    class Meta:
        model = CollectionCard
        fields = ["id", "user_id", "game_id", "card_id", "quantity", "foil", "finish", "card_category",
                  "condition", "language", "oracle_id", "set_code", "created_at"]


class DeckSerializer(OwnedRowSerializer):
    class Meta:
        model = Deck
        fields = ["id", "user_id", "game_id", "name", "format", "is_precon", "release_date",
                  "mtgjson_file_name", "all_cards_owned", "commander_card_id", "created_at"]


class WishlistItemSerializer(OwnedRowSerializer):
    class Meta:
        model = WishlistItem
        fields = ["id", "user_id", "game_id", "card_id", "priority", "notes", "quantity", "created_at"]


class DeckCardSerializer(IdSerializer):
    deck_id = serializers.PrimaryKeyRelatedField(source="deck", queryset=Deck.objects.all())

    def validate_deck_id(self, deck):
        if str(deck.user_id) != str(self.context["request"].user.id):  # RLS-Ersatz: kein Anhängen an fremde Decks
            raise serializers.ValidationError("Unknown deck")
        return deck

    class Meta:
        model = DeckCard
        fields = ["id", "deck_id", "card_id", "quantity", "is_assigned"]
