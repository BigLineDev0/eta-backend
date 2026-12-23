"""Quatre rôles (décision du 17 décembre 2026) : la direction fusionne dans l'administrateur.

Chaque compte qui détenait la fonction « direction » reçoit la fonction « admin » (tous les droits),
puis le groupe « direction » est supprimé. Chaque changement est inscrit au journal d'audit, comme un
changement de fonctions fait depuis l'application : rien n'est modifié silencieusement.

Retour arrière : le groupe « direction » est recréé, vide ; les fonctions retirées ne sont pas
reconstituées (le journal garde la liste des comptes concernés).
"""

from django.db import migrations

DIRECTION, ADMIN = "direction", "admin"
STAFF_FUNCTIONS = ("pedagogy", "finance", "admin", "direction")


def merge_direction(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    User = apps.get_model("accounts", "User")
    AuditLog = apps.get_model("common", "AuditLog")

    direction = Group.objects.filter(name=DIRECTION).first()
    if direction is None:
        return
    admin, _ = Group.objects.get_or_create(name=ADMIN)
    for user in User.objects.filter(groups=direction).prefetch_related("groups"):
        before = sorted(g.name for g in user.groups.all() if g.name in STAFF_FUNCTIONS)
        user.groups.remove(direction)
        user.groups.add(admin)
        after = sorted(g.name for g in user.groups.all() if g.name in STAFF_FUNCTIONS)
        AuditLog.objects.create(
            actor=None,
            source="command",
            action="user.functions.change",
            target_type="accounts.user",
            target_id=user.pk,
            target_label=f"{user.first_name} {user.last_name}".strip()[:255],
            before={"functions": before},
            after={"functions": after},
            reason="Quatre rôles : la direction devient administrateur (migration 0003).",
        )
    direction.delete()


def recreate_direction_group(apps, schema_editor):
    apps.get_model("auth", "Group").objects.get_or_create(name=DIRECTION)


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0002_staff_functions"),
        ("common", "0001_initial"),
    ]

    operations = [migrations.RunPython(merge_direction, recreate_direction_group)]
