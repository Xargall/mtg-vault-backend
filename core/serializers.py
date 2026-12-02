import uuid

from rest_framework import serializers

from .models import CollectionCard, Deck, DeckCard, Game, WishlistItem


class IdSerializer(serializers.ModelSerializer):
    """`id` ist schreibbar: der Sync übernimmt die Supabase-UUID. Bei Updates wird sie ignoriert."""

    id = serializers.UUIDField(required=False)

    def update(self, instance, validated_data):
        validated_data.pop("id", None)
        return super().update(instance, validated_data)


class GameSerializer(serializers.ModelSerializer):
    class Meta:
        model = Game
        fields = ["id", "slug", "name"]


class CollectionCardSerializer(IdSerializer):
    class Meta:
        model = CollectionCard
        exclude = ["user"]


class DeckSerializer(IdSerializer):
    class Meta:
        model = Deck
        exclude = ["user"]


class WishlistItemSerializer(IdSerializer):
    class Meta:
        model = WishlistItem
        exclude = ["user"]


class DeckCardSerializer(IdSerializer):
    def validate_deck(self, deck):
        if deck.user_id != self.context["request"].user.id:  # RLS-Ersatz: kein Anhängen an fremde Decks
            raise serializers.ValidationError("Unknown deck")
        return deck

    class Meta:
        model = DeckCard
        fields = "__all__"
