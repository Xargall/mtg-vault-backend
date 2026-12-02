"""Field names and shapes match the PostgREST rows of Supabase exactly (user_id, game_id, deck_id, ...),
so the sync can pass rows through unchanged and a later read failover needs no renaming."""
from rest_framework import serializers

from .models import CollectionCard, Deck, DeckCard, Game, WishlistItem


class IdSerializer(serializers.ModelSerializer):
    """`id` is writable: the sync adopts the Supabase UUID. It is ignored on updates."""

    id = serializers.UUIDField(required=False)

    def update(self, instance, validated_data):
        validated_data.pop("id", None)
        return super().update(instance, validated_data)


class OwnedRowSerializer(IdSerializer):
    user_id = serializers.UUIDField(read_only=True)  # always set to the authenticated user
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
        if str(deck.user_id) != str(self.context["request"].user.id):  # RLS replacement: no attaching to other users' decks
            raise serializers.ValidationError("Unknown deck")
        return deck

    class Meta:
        model = DeckCard
        fields = ["id", "deck_id", "card_id", "quantity", "is_assigned"]
