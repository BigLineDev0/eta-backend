"""Crée les quatre fonctions du personnel (groupes Django), sans permission pour l'instant.

Les permissions de chaque fonction sont ajoutées à l'étape 4 (authentification et autorisations).
"""

from django.db import migrations

FUNCTIONS = ["pedagogy", "finance", "admin", "direction"]


def create_functions(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    for name in FUNCTIONS:
        Group.objects.get_or_create(name=name)


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0001_initial"),
        ("auth", "0012_alter_user_first_name_max_length"),
    ]

    # Retour arrière sans effet : supprimer les groupes effacerait les fonctions attribuées.
    operations = [migrations.RunPython(create_functions, migrations.RunPython.noop)]
