"""Rappels d'échéance dans l'application (COM-002).

À lancer une fois par jour par le planificateur du serveur (cron, minuteur systemd…). Sans effet
de bord en cas de relance : une échéance n'est rappelée qu'une seule fois.
"""

from django.core.management.base import BaseCommand

from apps.finance.services import notify_due_installments


class Command(BaseCommand):
    help = "Notifie les apprenants des échéances à régler bientôt (une fois par échéance)."

    def handle(self, *args, **options):
        sent = notify_due_installments()
        self.stdout.write(f"{sent} rappel(s) d'échéance créé(s).")
