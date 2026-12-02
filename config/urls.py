from django.contrib import admin
from django.urls import include, path
from rest_framework.routers import DefaultRouter

from core import viewsets
from core.views import health, me

router = DefaultRouter()
router.register("games", viewsets.GameViewSet)
router.register("collection-cards", viewsets.CollectionCardViewSet)
router.register("decks", viewsets.DeckViewSet)
router.register("deck-cards", viewsets.DeckCardViewSet)
router.register("wishlist", viewsets.WishlistItemViewSet)

urlpatterns = [
    path("admin/", admin.site.urls),
    path("health/", health),
    path("me/", me),
    path("api/", include(router.urls)),
]
