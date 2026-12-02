from django.db import migrations

# Same UUIDs as in Supabase (public.games) so that game_id from the frontend matches 1:1.
GAMES = [
    ("71074770-8c43-4e23-926e-e6a97f53670d", "mtg", "Magic: The Gathering"),
    ("0e75283e-739f-474c-96f3-510e776c6977", "pokemon", "Pokémon"),
    ("b51900fb-08bd-4896-b4f8-7b29fc8145ea", "yugioh", "Yu-Gi-Oh!"),
]


def seed(apps, schema_editor):
    Game = apps.get_model("core", "Game")
    for id_, slug, name in GAMES:
        Game.objects.update_or_create(id=id_, defaults={"slug": slug, "name": name})


class Migration(migrations.Migration):
    dependencies = [("core", "0001_initial")]
    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
