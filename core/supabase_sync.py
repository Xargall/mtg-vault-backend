"""Backfill + reconcile: mirrors Supabase (source of truth) exactly to Django.

Reading happens exclusively via the Supabase management API (read_only=True) - nothing is ever written to Supabase here
(writing is the job of supabase_push). The source is swappable (`SupabaseSource` for real, a fake with the same methods in tests)."""
import json
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass, field

from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import DateTimeField

from .models import (Avatar, CollectionCard, Deck, DeckCard, Game, InvitedUser, InviteCode, InviteRedemption, User,
                     UserSecret, WishlistItem)

PAGE = 1000
NOT_ANON = "select id from auth.users where not is_anonymous"  # guests are not mirrored (deleted hourly)
USER_SECRET_FILTER = "name like '%:%'"  # Vault name "<secret>:<user_id>"; never import infra secrets (without ':')


@dataclass(frozen=True)
class TableSpec:
    table: str
    model: type
    source: str  # SQL FROM source (table or filtered subquery)
    pk: str = "id"


def _owned(table):
    return f"(select * from public.{table} where user_id in ({NOT_ANON}))"


# FK-safe order; deletion runs backwards
SPECS = [
    TableSpec("games", Game, "public.games"),
    TableSpec("invite_codes", InviteCode, "public.invite_codes", pk="code"),
    TableSpec("decks", Deck, _owned("decks")),
    TableSpec("deck_cards", DeckCard, f"(select * from public.deck_cards where deck_id in (select id from public.decks where user_id in ({NOT_ANON})))"),
    TableSpec("collection_cards", CollectionCard, _owned("collection_cards")),
    TableSpec("wishlist", WishlistItem, _owned("wishlist")),
    TableSpec("invite_redemptions", InviteRedemption, "public.invite_redemptions", pk="token"),
    TableSpec("invited_users", InvitedUser, _owned("invited_users"), pk="user_id"),
]


class SourceError(Exception):
    pass


class SupabaseSource:
    def __init__(self, url: str, pat: str):
        if not pat:
            raise SourceError("SUPABASE_PAT is missing (read-only access is enough).")
        self.url = url.rstrip("/")
        self.ref = self.url.split("//")[1].split(".")[0]
        self._pat = pat

    def query(self, sql: str, write: bool = False) -> list[dict]:
        req = urllib.request.Request(
            f"https://api.supabase.com/v1/projects/{self.ref}/database/query",
            data=json.dumps({"query": sql, "read_only": not write}).encode(),
            headers={"Authorization": f"Bearer {self._pat}", "Content-Type": "application/json", "User-Agent": "mtg-vault-backend"},
        )
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:  # show the response text (never contains the token), never the request
            raise SourceError(f"Supabase query failed: HTTP {e.code} {e.read()[:300].decode(errors='replace')}") from None
        except Exception as e:
            raise SourceError(f"Supabase query failed: {type(e).__name__}") from None

    def _paged(self, source: str, pk: str) -> list[dict]:
        rows, offset = [], 0
        while True:
            page = self.query(f"select to_jsonb(t) as row from {source} t order by t.{pk} limit {PAGE} offset {offset}")
            rows += [p["row"] for p in page]
            if len(page) < PAGE:
                break
            offset += PAGE
        total = self.query(f"select count(*) as n from {source} t")[0]["n"]
        if total != len(rows):  # a write in the middle of reading -> better to abort than to mirror half
            raise SourceError(f"{source}: read {len(rows)} but {total} exist - please run again.")
        return rows

    def fetch(self, spec: TableSpec) -> list[dict]:
        return self._paged(spec.source, spec.pk)

    def fetch_users(self) -> list[dict]:
        src = ("(select id, email, created_at, raw_app_meta_data->>'provider' as provider, "
               "coalesce(raw_user_meta_data, '{}'::jsonb) as user_metadata, encrypted_password "
               "from auth.users where not is_anonymous)")
        return self._paged(src, "id")

    def fetch_secrets(self) -> list[dict]:
        return self.query(f"select name, decrypted_secret as value from vault.decrypted_secrets where {USER_SECRET_FILTER}")

    def list_avatars(self) -> list[dict]:
        return self.query("select name, (metadata->>'size')::bigint as size from storage.objects where bucket_id = 'avatars'")

    def download_avatar(self, name: str) -> bytes:  # bucket is public -> no key needed
        with urllib.request.urlopen(f"{self.url}/storage/v1/object/public/avatars/{name}", timeout=60) as r:
            return r.read()


@dataclass
class Result:
    name: str
    source: int = 0
    django: int = 0
    missing: list = field(default_factory=list)  # in Supabase, missing in Django
    changed: dict = field(default_factory=dict)  # pk -> {feld: (supabase, django)}
    extra: list = field(default_factory=list)  # in Django, not (or no longer) in Supabase
    unmapped: set = field(default_factory=set)  # Supabase columns without a Django field (schema drift!)
    skipped: str = ""  # reason if this part could not be compared (does not count as a difference)

    @property
    def clean(self):
        return not (self.missing or self.changed or self.extra or self.unmapped)


def convert(model, row: dict) -> tuple[dict, set]:
    """Supabase row -> {attname: python value}; a column matches by field name, attname or column name."""
    out, used = {}, set()
    for f in model._meta.concrete_fields:
        for key in (f.name, f.attname, f.column):
            if key in row:
                out[f.attname] = f.to_python(row[key])
                used.add(key)
                break
    return out, set(row) - used


def _plan_table(spec: TableSpec, rows: list[dict]):
    model = spec.model
    pk = model._meta.pk
    existing = model.objects.in_bulk()
    res = Result(spec.table, source=len(rows), django=len(existing))
    seen, upserts = set(), []
    for row in rows:
        fields, unmapped = convert(model, row)
        res.unmapped |= unmapped
        key = fields[pk.attname]
        seen.add(key)
        obj = existing.get(key)
        if obj is None:
            res.missing.append(key)
        else:
            diff = {k: (v, getattr(obj, k)) for k, v in fields.items() if getattr(obj, k) != v}
            if not diff:
                continue
            res.changed[key] = diff
        upserts.append(model(**fields))
    res.extra = [k for k in existing if k not in seen]
    return res, upserts


def _user_fields(row):
    return {"email": row.get("email") or None, "provider": row.get("provider") or "",
            "user_metadata": row.get("user_metadata") or {}, "created_at": DateTimeField().to_python(row["created_at"])}


def _bcrypt(row):
    enc = row.get("encrypted_password") or ""
    return "bcrypt$" + enc if enc.startswith("$2") else None


def _plan_users(rows):
    existing = User.objects.in_bulk()
    res = Result("users", source=len(rows), django=len(existing))
    wanted = set()
    for row in rows:
        pk = uuid.UUID(row["id"])
        wanted.add(pk)
        obj = existing.get(pk)
        if obj is None:
            res.missing.append(pk)
            continue
        diff = {k: (v, getattr(obj, k)) for k, v in _user_fields(row).items() if getattr(obj, k) != v}
        if _bcrypt(row) and obj.password != _bcrypt(row):
            diff["password"] = ("(hash)", "(different)")  # never print the hash
        if diff:
            res.changed[pk] = diff
    # local admins (created only in Django) are not drift
    res.extra = [k for k, u in existing.items() if k not in wanted and not (u.is_staff or u.is_superuser)]
    return res


def _apply_users(rows, extra):
    for row in rows:
        user = User.objects.filter(pk=row["id"]).first() or User(id=uuid.UUID(row["id"]))
        for k, v in _user_fields(row).items():
            setattr(user, k, v)
        if _bcrypt(row):
            user.password = _bcrypt(row)
        elif not user.password:
            user.set_unusable_password()  # Google accounts have no password
        user.save()
    User.objects.filter(pk__in=extra).delete()  # cascade removes their data


def _plan_secrets(source, user_ids):
    res = Result("user_secrets")
    wanted = {}
    try:
        fetched = source.fetch_secrets()
    except SourceError as e:
        if "42501" not in str(e):
            raise
        # A read-only token may not decrypt Vault - deliberately not circumvented; Django secrets stay untouched.
        res.skipped = "Vault not decryptable (token without rights) - secrets skipped"
        return res, None
    for s in fetched:
        name, _, uid = s["name"].rpartition(":")
        try:
            uid = uuid.UUID(uid)
        except ValueError:
            continue
        if uid in user_ids:
            wanted[(uid, name)] = s["value"]
    existing = {(s.user_id, s.name): s for s in UserSecret.objects.all()}
    res.source, res.django = len(wanted), len(existing)
    for key, value in wanted.items():
        cur = existing.get(key)
        if cur is None:
            res.missing.append(f"{key[1]}:{key[0]}")
        elif cur.get_value() != value:
            res.changed[f"{key[1]}:{key[0]}"] = {"value": ("(secret)", "(different)")}  # never print values
    res.extra = [f"{k[1]}:{k[0]}" for k in existing if k not in wanted]
    return res, wanted


def _plan_avatars(source, user_ids):
    res = Result("avatars")
    wanted = {}
    for a in source.list_avatars():
        try:
            uid = uuid.UUID(a["name"].split("/")[0])
        except ValueError:
            continue
        if uid in user_ids:
            wanted[uid] = a
    existing = {a.user_id: a for a in Avatar.objects.all()}
    res.source, res.django = len(wanted), len(existing)
    for uid, a in wanted.items():
        cur = existing.get(uid)
        if cur is None:
            res.missing.append(a["name"])
            continue
        try:
            same = cur.image.size == int(a["size"])
        except (OSError, ValueError):
            same = False
        if not same:
            res.changed[a["name"]] = {"size": (a["size"], "(Django)")}
    res.extra = [str(k) for k in existing if k not in wanted]
    return res, wanted


def run(source, *, apply: bool = False, allow_empty: bool = False) -> list[Result]:
    """Plans the comparison (read-only). With apply=True Django is brought to the exact Supabase state in ONE transaction
    (upsert + delete extras); if anything fails, Django stays unchanged."""
    user_rows = source.fetch_users()
    user_ids = {uuid.UUID(r["id"]) for r in user_rows}
    results = [_plan_users(user_rows)]
    plans = []
    for spec in SPECS:
        rows = source.fetch(spec)
        res, upserts = _plan_table(spec, rows)
        if not rows and res.django and not allow_empty:  # guard against an empty/faulty source
            raise SourceError(f"{spec.table}: source returned 0 rows, Django has {res.django} - aborted (--allow-empty).")
        results.append(res)
        plans.append((spec, res, upserts))
    secret_res, secrets = _plan_secrets(source, user_ids)
    avatar_res, avatars = _plan_avatars(source, user_ids)
    results += [secret_res, avatar_res]
    if not apply:
        return results

    downloads = {a["name"]: source.download_avatar(a["name"]) for a in avatars.values()
                 if a["name"] in avatar_res.missing or a["name"] in avatar_res.changed}
    with transaction.atomic():
        _apply_users(user_rows, results[0].extra)
        for spec, res, _ in reversed(plans):
            spec.model.objects.filter(pk__in=res.extra).delete()
        for spec, _, upserts in plans:
            if not upserts:
                continue
            model = spec.model
            names = [f.name for f in model._meta.concrete_fields if not f.primary_key]
            model.objects.bulk_create(upserts, batch_size=500, update_conflicts=True,
                                      unique_fields=[model._meta.pk.name], update_fields=names)
        if secrets is not None:
            kept = []
            for (uid, name), value in secrets.items():
                secret, _ = UserSecret.objects.get_or_create(user_id=uid, name=name)
                secret.set_value(value)
                secret.save()
                kept.append(secret.pk)
            UserSecret.objects.exclude(pk__in=kept).delete()
        for uid, a in avatars.items():
            if a["name"] in downloads:
                av, _ = Avatar.objects.get_or_create(user_id=uid)
                if av.image:
                    av.image.delete(save=False)
                av.image.save(a["name"], ContentFile(downloads[a["name"]]), save=True)
        Avatar.objects.exclude(user_id__in=list(avatars)).delete()
    return results
