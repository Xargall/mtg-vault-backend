"""1:1 zu supabase/schema.sql (Frontend-Repo). PKs sind UUIDs und werden vom
Sync mit den Supabase-IDs befüllt; created_at hat default statt auto_now_add,
damit Importe den Originalzeitpunkt übernehmen können."""
import uuid

from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.auth.models import PermissionsMixin
from django.core.validators import MaxValueValidator, MinValueValidator
from django.contrib.postgres.fields import ArrayField
from django.contrib.postgres.indexes import GinIndex
from django.db import models
from django.db.models.signals import post_delete
from django.dispatch import receiver
from django.db.models import F, Func, Q, Value
from django.db.models.functions import Coalesce, Lower
from django.utils import timezone

from .crypto import decrypt, encrypt


class UserManager(BaseUserManager):
    def create_user(self, email=None, password=None, **extra):
        user = self.model(email=self.normalize_email(email) or None, **extra)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email, password, **extra):
        return self.create_user(email, password, is_staff=True, is_superuser=True, **extra)


class User(AbstractBaseUser, PermissionsMixin):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)  # = auth.users.id
    email = models.EmailField(unique=True, null=True, blank=True)
    is_guest = models.BooleanField(default=False)  # Supabase is_anonymous (Name frei, AbstractBaseUser.is_anonymous ist belegt)
    provider = models.CharField(max_length=32, blank=True)  # app_metadata.provider, z. B. 'email' | 'google'
    user_metadata = models.JSONField(default=dict, blank=True)
    google_sub = models.CharField(max_length=64, unique=True, null=True, blank=True)  # Google-Identität, stabiler als die E-Mail
    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)
    created_at = models.DateTimeField(default=timezone.now)

    USERNAME_FIELD = "email"
    objects = UserManager()


class Game(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    slug = models.CharField(max_length=32, unique=True)
    name = models.TextField()

    def __str__(self):
        return self.slug


class CollectionCard(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="collection_cards")
    game = models.ForeignKey(Game, on_delete=models.PROTECT)
    card_id = models.TextField()
    quantity = models.IntegerField(default=1, validators=[MinValueValidator(1)])
    foil = models.BooleanField(default=False)
    finish = models.TextField(default="nonfoil")  # nonfoil | foil | halo | etched
    card_category = models.TextField(default="normal")  # normal | token | special
    condition = models.TextField(default="NM")
    language = models.TextField(default="de")
    oracle_id = models.TextField(null=True, blank=True)  # nur MTG
    set_code = models.TextField(null=True, blank=True)  # nur Yu-Gi-Oh!
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(quantity__gt=0), name="collection_cards_quantity_gt0"),
            # Coalesce: zwei Zeilen mit set_code=NULL gelten als Duplikat (Migration 042).
            models.UniqueConstraint(
                F("user"), F("game"), F("card_id"), F("foil"), F("finish"), F("language"),
                Coalesce("set_code", Value("")),
                name="collection_cards_dedup_key",
            ),
        ]


class Deck(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="decks")
    game = models.ForeignKey(Game, on_delete=models.PROTECT)
    name = models.TextField()
    format = models.TextField(null=True, blank=True)
    is_precon = models.BooleanField(default=False)
    release_date = models.DateField(null=True, blank=True)
    mtgjson_file_name = models.TextField(null=True, blank=True)
    all_cards_owned = models.BooleanField(default=False)
    commander_card_id = models.TextField(null=True, blank=True)  # Text, kein FK (Kartendaten nie referenzierbar)
    created_at = models.DateTimeField(default=timezone.now)


class DeckCard(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    deck = models.ForeignKey(Deck, on_delete=models.CASCADE, related_name="cards")
    card_id = models.TextField()
    quantity = models.IntegerField(default=1, validators=[MinValueValidator(1)])
    is_assigned = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(quantity__gt=0), name="deck_cards_quantity_gt0"),
            models.UniqueConstraint(fields=["deck", "card_id"], name="deck_cards_deck_card_uniq"),
        ]


class WishlistItem(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="wishlist")
    game = models.ForeignKey(Game, on_delete=models.PROTECT)
    card_id = models.TextField()
    priority = models.SmallIntegerField(default=2, validators=[MinValueValidator(1), MaxValueValidator(3)])
    notes = models.TextField(null=True, blank=True)
    quantity = models.IntegerField(default=1, validators=[MinValueValidator(1)])
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(priority__gte=1, priority__lte=3), name="wishlist_priority_1_3"),
            models.CheckConstraint(condition=Q(quantity__gt=0), name="wishlist_quantity_gt0"),
            models.UniqueConstraint(fields=["user", "game", "card_id"], name="wishlist_user_game_card_uniq"),
        ]


class InviteCode(models.Model):
    code = models.TextField(primary_key=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(default=timezone.now)


class InviteRedemption(models.Model):
    token = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    code = models.ForeignKey(InviteCode, on_delete=models.PROTECT, db_column="code")
    status = models.TextField(default="pending")  # pending | consumed
    created_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField()  # Supabase-Default: created_at + 15 min, vom Import gesetzt
    consumed_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)
    consumed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(status__in=["pending", "consumed"]), name="invite_redemptions_status"),
        ]


class InvitedUser(models.Model):
    user = models.OneToOneField(User, primary_key=True, on_delete=models.CASCADE)
    invited_at = models.DateTimeField(default=timezone.now)


class UserSecret(models.Model):
    """Pendant zu Supabase Vault ("<name>:<user_id>"), Wert Fernet-verschlüsselt."""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="secrets")
    name = models.CharField(max_length=64)
    encrypted_value = models.TextField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "name"], name="user_secrets_user_name_uniq")]

    def set_value(self, value: str):
        self.encrypted_value = encrypt(value)

    def get_value(self) -> str:
        return decrypt(self.encrypted_value)


class Avatar(models.Model):
    user = models.OneToOneField(User, primary_key=True, on_delete=models.CASCADE)
    image = models.FileField(upload_to="avatars/")


@receiver(post_delete, sender=Avatar)
def _delete_avatar_file(sender, instance, **kwargs):
    """Konto-/Avatar-Löschung per Cascade entfernt sonst nur die Zeile, die Datei bliebe im Volume liegen."""
    if instance.image:
        instance.image.delete(save=False)


# --- Karten-Mirrors (öffentliche Referenzdaten, 1:1 zu scryfall_cards / ygoprodeck_* in Supabase) ---
class ScryfallCard(models.Model):
    id = models.UUIDField(primary_key=True)
    oracle_id = models.UUIDField(db_index=True)
    name = models.TextField()
    printed_name = models.TextField(null=True, blank=True)
    image_url = models.TextField(null=True, blank=True)
    image_url_small = models.TextField(null=True, blank=True)
    set_code = models.TextField()
    set_name = models.TextField()
    collector_number = models.TextField()
    rarity = models.TextField()
    released_at = models.DateField(null=True, blank=True)
    color_identity = ArrayField(models.TextField(), default=list)
    mana_cost = models.TextField(null=True, blank=True)
    cmc = models.DecimalField(max_digits=12, decimal_places=4, default=0)
    type_line = models.TextField()
    price_eur = models.DecimalField(max_digits=14, decimal_places=4, null=True, blank=True)
    price_eur_foil = models.DecimalField(max_digits=14, decimal_places=4, null=True, blank=True)
    price_usd = models.DecimalField(max_digits=14, decimal_places=4, null=True, blank=True)
    price_usd_foil = models.DecimalField(max_digits=14, decimal_places=4, null=True, blank=True)
    cardmarket_url = models.TextField(null=True, blank=True)
    lang = models.TextField(default="en")
    keywords = ArrayField(models.TextField(), default=list)
    legalities = models.JSONField(null=True, blank=True)
    edhrec_rank = models.IntegerField(null=True, blank=True)
    power = models.TextField(null=True, blank=True)
    toughness = models.TextField(null=True, blank=True)
    game_changer = models.BooleanField(default=False)
    synced_at = models.DateTimeField(default=timezone.now)

    class Meta:
        indexes = [
            models.Index(fields=["set_code", "collector_number"], name="sc_set_number_idx"),
            models.Index(fields=["name"], name="sc_name_exact_idx"),
            models.Index(Lower("name"), name="sc_name_lower_idx"),
            models.Index(fields=["oracle_id", "lang"], name="sc_oracle_lang_idx"),
            models.Index(Func(F("name"), Value(" // "), Value(1), function="split_part"), name="sc_front_face_idx"),
            GinIndex(fields=["name"], name="sc_name_trgm_en_idx", opclasses=["gin_trgm_ops"], condition=Q(lang="en")),
        ]


class YgoCard(models.Model):
    id = models.IntegerField(primary_key=True)
    name = models.TextField()
    card_type = models.TextField()
    attribute = models.TextField(null=True, blank=True)
    atk = models.IntegerField(null=True, blank=True)
    defense = models.IntegerField(null=True, blank=True, db_column="def")
    image_url = models.TextField(null=True, blank=True)
    image_url_small = models.TextField(null=True, blank=True)
    price_eur = models.DecimalField(max_digits=14, decimal_places=4, null=True, blank=True)
    price_usd = models.DecimalField(max_digits=14, decimal_places=4, null=True, blank=True)
    set_name = models.TextField(null=True, blank=True)
    rarity = models.TextField(null=True, blank=True)
    banlist_status = models.TextField(null=True, blank=True)
    synced_at = models.DateTimeField(default=timezone.now)

    class Meta:
        indexes = [models.Index(Lower("name"), name="ygo_name_lower_idx")]


class YgoPrintCode(models.Model):
    set_code = models.TextField(primary_key=True)
    card = models.ForeignKey(YgoCard, on_delete=models.CASCADE, related_name="print_codes")
    set_name = models.TextField(null=True, blank=True)
    set_rarity = models.TextField(null=True, blank=True)


class RefreshToken(models.Model):
    """Nur der SHA-256-Hash wird gespeichert; `family` verbindet die Rotationskette eines Logins."""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="refresh_tokens")
    family = models.UUIDField(db_index=True)
    token_hash = models.CharField(max_length=64, unique=True)
    created_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True, blank=True)


class JobRun(models.Model):
    """Letzter Lauf je Scheduler-Job (core/jobs.py)."""

    name = models.CharField(max_length=40, primary_key=True)
    last_started = models.DateTimeField(null=True, blank=True)
    last_finished = models.DateTimeField(null=True, blank=True)
    running = models.BooleanField(default=False)
    ok = models.BooleanField(default=True)
    message = models.TextField(blank=True, default="")
