"""Catégories initiales (MODELE_DONNEES §4), identiques à COURSE_CATEGORIES du frontend."""

from django.db import migrations

CATEGORIES = [
    ("formation-professionnelle", "Formation professionnelle", 1),
    ("renforcement", "Cours de renforcement", 2),
    ("initiation", "Initiation au numérique", 3),
]


def create_categories(apps, schema_editor):
    Category = apps.get_model("catalog", "Category")
    for slug, label, order in CATEGORIES:
        Category.objects.get_or_create(slug=slug, defaults={"label": label, "order": order})


class Migration(migrations.Migration):
    dependencies = [("catalog", "0001_initial")]

    operations = [migrations.RunPython(create_categories, migrations.RunPython.noop)]
