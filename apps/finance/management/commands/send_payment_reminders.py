"""Tâche quotidienne des paiements (décision du 23/12/2026) : à lancer une fois par jour par le
planificateur du serveur (cron, minuteur systemd…), par exemple à 8 h :

    0 8 * * *  cd /chemin/backend && .venv/bin/python manage.py send_payment_reminders

Elle regroupe la notification « échéance à venir » (`due_soon_days`) et les deux rappels automatiques
(avant l'échéance, puis en retard). Sans doublon si elle est relancée : chaque rappel part une seule fois.
"""

from django.core.management.base import BaseCommand

from apps.finance.services import notify_due_installments, send_payment_reminders


class Command(BaseCommand):
    help = "Rappels de paiement automatiques (avant l'échéance, puis en retard) et échéances à venir."

    def handle(self, *args, **options):
        upcoming = notify_due_installments()
        result = send_payment_reminders()
        if not result["enabled"]:
            self.stdout.write("Rappels automatiques désactivés dans les paramètres.")
        else:
            self.stdout.write(
                f"{result['before_due']} rappel(s) avant échéance, {result['overdue']} rappel(s) de retard."
            )
        self.stdout.write(f"{upcoming} notification(s) d'échéance à venir.")
