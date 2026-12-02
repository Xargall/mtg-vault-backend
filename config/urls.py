from django.conf import settings
from django.contrib import admin
from django.urls import include, path
from rest_framework.routers import DefaultRouter

from core import card_views, viewsets
from core import auth_views, proxies
from core.invites import invite_redeem, invite_verify
from core.views import avatar_file, health, me, me_avatar, me_secret

router = DefaultRouter()
router.register("games", viewsets.GameViewSet)
router.register("collection-cards", viewsets.CollectionCardViewSet)
router.register("decks", viewsets.DeckViewSet)
router.register("deck-cards", viewsets.DeckCardViewSet)
router.register("wishlist", viewsets.WishlistItemViewSet)
router.register("scryfall-cards", card_views.ScryfallCardViewSet)
router.register("ygoprodeck-cards", card_views.YgoCardViewSet)
router.register("ygoprodeck-print-codes", card_views.YgoPrintCodeViewSet)

urlpatterns = [
    path("health/", health),
    path("api/invites/verify/", invite_verify),
    path("api/invites/redeem/", invite_redeem),
    path("auth/password/signup/", auth_views.password_signup),
    path("auth/password/login/", auth_views.password_login),
    path("auth/password/change/", auth_views.password_change),
    path("auth/google/", auth_views.google_login),
    path("auth/guest/", auth_views.guest_login),
    path("auth/refresh/", auth_views.refresh),
    path("auth/logout/", auth_views.logout),
    path("auth/jwks.json", auth_views.jwks),
    path("me/", me),
    path("me/avatar/", me_avatar),
    path("avatars/<uuid:user_id>/", avatar_file),
    path("me/secrets/<str:name>/", me_secret),
    path("api/rpc/scryfall-cards-by-name/", card_views.scryfall_cards_by_name),
    path("api/rpc/scryfall-cards-localized/", card_views.scryfall_cards_localized),
    path("api/rpc/match-yugioh-print-code/", card_views.match_yugioh_print_code),
    path("api/rpc/match-yugioh-set-prefix/", card_views.match_yugioh_set_prefix),
    path("api/rpc/match-yugioh-print-code-in-set/", card_views.match_yugioh_print_code_in_set),
    path("api/proxy/edhrec/", proxies.edhrec),
    path("api/proxy/commanderspellbook/", proxies.commanderspellbook),
    path("api/proxy/moxfield/", proxies.moxfield),
    path("api/proxy/ygoprodeck-decks/", proxies.ygoprodeck_decks),
    path("api/proxy/mtgo/", proxies.mtgo),
    path("api/proxy/gemini/", proxies.gemini),
    path("api/proxy/scryfall-bulk/<path:path>", proxies.scryfall_bulk),
    path("api/proxy/scryfall/<path:path>", proxies.scryfall),
    path("api/", include(router.urls)),
]

if settings.ENABLE_ADMIN:
    urlpatterns.insert(0, path("admin/", admin.site.urls))
