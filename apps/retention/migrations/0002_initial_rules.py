"""Règles de suivi proposées (MODELE_DONNEES §12), créées **inactives** : la pédagogie valide les seuils
avec les formateurs avant de les activer (CDC §10.6)."""

from django.db import migrations

RULES = [
    ("consecutive_absences", "Absences consécutives non justifiées", {"count": 2}, "alert",
     "Les N dernières séances tenues de la promotion sont des absences non justifiées."),
    ("absence_rate", "Taux d'absence non justifiée sur une période", {"window_days": 28, "min_rate": 0.25}, "watch",
     "Part des absences non justifiées parmi les séances comptées (absences justifiées exclues) sur la période."),
    ("repeated_lateness", "Retards répétés", {"count": 3, "window_days": 28}, "watch",
     "Nombre de retards sur la période."),
    ("missing_submissions", "Devoirs échus non rendus", {"count": 2}, "watch",
     "Devoirs publiés, échus ou clos, attendant un rendu, sans rendu."),
    ("grade_drop", "Baisse des résultats entre deux modules", {"drop": 4}, "watch",
     "Écart de moyenne (notes publiées, sur 20) entre les deux derniers modules notés."),
]


def create_rules(apps, schema_editor):
    AlertRule = apps.get_model("retention", "AlertRule")
    for code, label, params, level, description in RULES:
        AlertRule.objects.get_or_create(
            code=code,
            defaults={"label": label, "params": params, "level": level, "description": description, "is_active": False},
        )


class Migration(migrations.Migration):
    dependencies = [("retention", "0001_initial")]

    operations = [migrations.RunPython(create_rules, migrations.RunPython.noop)]
