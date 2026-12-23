"""Moyens de paiement initiaux [défaut Q6] : référence obligatoire sauf pour les espèces.

Données de référence (et non des données de démonstration) : modifiables ensuite dans
l'administration. La migration ne remplace pas un moyen déjà présent.
"""

from django.db import migrations

METHODS = [
    ("cash", "Espèces", False, 1),
    ("wave", "Wave", True, 2),
    ("orange_money", "Orange Money", True, 3),
    ("bank_transfer", "Virement bancaire", True, 4),
]


def create_methods(apps, schema_editor):
    PaymentMethod = apps.get_model("finance", "PaymentMethod")
    for code, label, requires_reference, order in METHODS:
        PaymentMethod.objects.get_or_create(
            code=code, defaults={"label": label, "requires_reference": requires_reference, "order": order}
        )


class Migration(migrations.Migration):
    dependencies = [("finance", "0003_payments")]

    operations = [migrations.RunPython(create_methods, migrations.RunPython.noop)]
