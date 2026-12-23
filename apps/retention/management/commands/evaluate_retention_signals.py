"""Commande quotidienne de détection des signaux de décrochage (REGLES_METIER §7.2).

Applique les règles **actives** aux inscriptions confirmées des promotions actives. Un fait nouveau
s'ajoute à l'alerte ouverte de l'inscription, ou ouvre une alerte. Aucune décision n'est prise : le
statut de l'inscription n'est jamais modifié.

`--dry-run` affiche les faits sans rien écrire ; avec `--include-inactive`, il permet de tester les
seuils d'une règle avant son activation (CDC §10.6).
"""

from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.retention import services
from apps.retention.models import AlertRule
from apps.retention.rules import evaluate
from apps.students.models import Enrollment


class Command(BaseCommand):
    help = "Applique les règles de suivi du décrochage et ouvre ou complète les alertes."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run", action="store_true", help="Afficher les faits sans rien enregistrer."
        )
        parser.add_argument(
            "--include-inactive",
            action="store_true",
            help="Avec --dry-run : évaluer aussi les règles inactives (test des seuils).",
        )
        parser.add_argument("--cohort", type=int, help="Limiter à une promotion.")

    def handle(self, *args, dry_run=False, include_inactive=False, cohort=None, **options):
        rules = (
            AlertRule.objects.all()
            if (dry_run and include_inactive)
            else AlertRule.objects.filter(is_active=True)
        )
        rules = list(rules)
        if not rules:
            self.stdout.write("Aucune règle active : rien à évaluer.")
            return
        enrollments = Enrollment.objects.filter(status="confirmed", cohort__status="active").select_related(
            "student__user", "cohort"
        )
        if cohort:
            enrollments = enrollments.filter(cohort_id=cohort)
        now = timezone.now()
        touched = 0
        for enrollment in enrollments:
            facts = evaluate(rules, enrollment, now)
            if not facts:
                continue
            if dry_run:
                for fact in facts:
                    self.stdout.write(f"{enrollment} : {fact['label']} — {fact['values']}")
                continue
            if services.record_signals(enrollment=enrollment, facts=facts) is not None:
                touched += 1
        if not dry_run:
            self.stdout.write(
                f"{len(rules)} règle(s) appliquée(s) ; {touched} alerte(s) ouverte(s) ou complétée(s)."
            )
