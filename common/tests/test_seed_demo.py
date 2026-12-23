"""Commande `seed_demo` : données fictives, jamais en production, jamais mêlées à des comptes réels."""

from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings

from apps.accounts.models import User
from apps.attendance.models import Attendance
from apps.certificates.models import Certificate
from apps.finance.models import Payment
from apps.learning.models import Assignment, Grade, Resource, Submission
from apps.schedules.models import Seance
from apps.students.models import Enrollment

PASSWORD = "Demonstration-2027-essai"


def run(**options):
    out = StringIO()
    call_command("seed_demo", stdout=out, **options)
    return out.getvalue()


@pytest.mark.django_db
class TestSeedDemo:
    def test_refused_without_debug(self):
        with pytest.raises(CommandError, match="développement"):
            run(password=PASSWORD)
        assert not User.objects.exists()

    @override_settings(DEBUG=True)
    def test_creates_fictitious_data(self):
        output = run(password=PASSWORD)
        demo = User.objects.filter(email__endswith="@demo.exemple.sn")
        assert demo.count() == 11
        assert all(user.check_password(PASSWORD) and not user.must_set_password for user in demo)
        assert Enrollment.objects.filter(status="confirmed").count() == 5
        certificate = Certificate.objects.get()
        assert certificate.verification_code in output
        assert PASSWORD in output  # affiché une seule fois, jamais stocké en clair

    @override_settings(DEBUG=True)
    def test_current_cohort_has_school_life(self):
        """Séances, appels, ressources, devoirs, notes et paiements : de quoi parcourir l'espace apprenant."""
        run(password=PASSWORD)
        held = Seance.objects.filter(status="held")
        assert held.exists() and Seance.objects.filter(status="planned").exists()
        assert Seance.objects.filter(status="cancelled").count() == 1
        assert Attendance.objects.count() == held.count() * 4
        assert Resource.objects.filter(is_published=True).count() == 4
        assert Assignment.objects.filter(status="published").count() == 3
        assert Grade.objects.filter(published_at__isnull=False).count() == 4
        assert not Submission.objects.filter(is_late=True).exists()
        # 7 dans la session en cours + l'échéancier complet du parcours terminé (attestation délivrée).
        assert Payment.objects.filter(status="validated").count() == 11

    @override_settings(DEBUG=True)
    def test_generated_password_is_printed(self):
        output = run()
        line = next(line for line in output.splitlines() if line.startswith("Mot de passe commun"))
        password = line.split(" : ", 1)[1]
        assert User.objects.get(email="awa.ndiaye@demo.exemple.sn").check_password(password)

    @override_settings(DEBUG=True)
    def test_not_twice(self):
        run(password=PASSWORD)
        with pytest.raises(CommandError, match="déjà présentes"):
            run(password=PASSWORD)

    @override_settings(DEBUG=True)
    def test_refused_with_real_accounts(self, make_user):
        make_user(email="vraie.personne@exemple.sn")
        with pytest.raises(CommandError, match="comptes réels"):
            run(password=PASSWORD)
        assert not User.objects.filter(email__endswith="@demo.exemple.sn").exists()

    @override_settings(DEBUG=True)
    def test_weak_password_refused(self):
        with pytest.raises(CommandError):
            run(password="1234")
