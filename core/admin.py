from django.contrib import admin

from . import models

for m in (models.User, models.Game, models.CollectionCard, models.Deck, models.DeckCard, models.WishlistItem,
          models.InviteCode, models.InviteRedemption, models.InvitedUser, models.Avatar):
    admin.site.register(m)
