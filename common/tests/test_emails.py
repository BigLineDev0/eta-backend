"""E-mails automatiques (COM-005) : préinscription, décision, inscription, copies des notifications,
réglages des canaux et journal des envois. Données fictives (domaine exemple.sn)."""

import pytest
from django.core import mail
from django.core.mail.backends.base import BaseEmailBackend
from rest_framework.test import APIClient

from apps.admissions import services as admissions
from apps.admissions.models import Lead, LeadActivity
from apps.communications.services import notify
from apps.students import services as students
from common.models import AcademySettings, AuditLog, EmailLog

pytestmark = pytest.mark.django_db

APPLY = "/api/v1/admissions/applications/"
SETTINGS = "/api/v1/academy-settings/"
EMAILS = "/api/v1/academy-settings/emails/"


class RefusingBackend(BaseEmailBackend):
    """Serveur d'envoi qui refuse tout (identifiants erronés, serveur injoignable…)."""

    def send_messages(self, email_messages):
        raise ConnectionRefusedError("Connexion refusée par le serveur d'envoi")


def configure(**values):
    config = AcademySettings.load()
    for field, value in values.items():
        setattr(config, field, value)
    config.save()


def apply(course, **extra):
    client = APIClient(enforce_csrf_checks=True)
    token = client.get("/api/v1/auth/csrf/").json()["csrf_token"]
    client.credentials(HTTP_X_CSRFTOKEN=token)
    payload = {
        "first_name": "Awa",
        "last_name": "Ndiaye",
        "email": "awa.ndiaye@exemple.sn",
        "phone": "77 123 45 67",
        "course": course.slug,
        "situation": "university_student",
        "consent": True,
        **extra,
    }
    return client.post(APPLY, payload, format="json")


@pytest.fixture
def course(make_course):
    return make_course(slug="developpement-web", title="Développement web")


@pytest.fixture
def admin(make_user):
    return make_user(kind="staff", functions=("admin",))


def body(message):
    return message.body + message.alternatives[0][0]


class TestPreRegistration:
    def test_acknowledgment_reaches_the_applicant_and_is_traced(self, course):
        configure(official_phone="+221 70 000 00 01", secondary_phone="+221 70 000 00 02")
        response = apply(course)
        assert response.status_code == 201
        assert response.json()["acknowledgment_sent"] is True
        lead = Lead.objects.get()
        [message] = mail.outbox
        assert message.to == ["awa.ndiaye@exemple.sn"]
        assert lead.reference in message.subject
        assert "n'est pas encore une admission" in message.body
        assert "+221 70 000 00 01 ou +221 70 000 00 02" in message.body
        log = EmailLog.objects.get()
        assert (log.kind, log.delivery, log.target_type, log.target_id) == (
            "lead_received", "sent", "lead", lead.pk,
        )  # fmt: skip
        activity = LeadActivity.objects.get(lead=lead, kind="email")
        assert activity.outcome == "E-mail automatique : envoyé" and activity.author is None

    def test_disabled_acknowledgment_is_not_sent_nor_announced(self, course):
        configure(email_lead_acknowledgment=False)
        response = apply(course)
        assert response.status_code == 201 and response.json()["acknowledgment_sent"] is False
        assert mail.outbox == [] and not EmailLog.objects.exists()

    def test_console_backend_is_reported_as_not_configured(self, course, settings):
        settings.EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"
        response = apply(course)
        assert response.json()["acknowledgment_sent"] is False
        assert EmailLog.objects.get().delivery == "not_configured"
        assert LeadActivity.objects.get(kind="email").outcome.endswith("aucun serveur d'envoi configuré")

    def test_refused_by_the_server_keeps_the_request(self, course, settings):
        settings.EMAIL_BACKEND = "common.tests.test_emails.RefusingBackend"
        response = apply(course)
        assert response.status_code == 201 and response.json()["acknowledgment_sent"] is False
        assert Lead.objects.count() == 1
        log = EmailLog.objects.get()
        assert log.delivery == "failed" and log.error.startswith("ConnectionRefusedError")

    def test_team_alert_goes_to_the_configured_address_only(self, course):
        configure(lead_alert_email="admissions@exemple.sn")
        apply(course)
        lead = Lead.objects.get()
        alert = next(message for message in mail.outbox if message.to == ["admissions@exemple.sn"])
        assert f"/espace/equipe/demandes?demande={lead.pk}" in alert.body
        assert "77 123 45 67" not in body(alert)  # le téléphone reste dans la plateforme
        assert len(mail.outbox) == 2


@pytest.fixture
def pre_registered(course):
    def _make(**data):
        lead = admissions.create_lead(
            actor=None,
            data={"course": course, "first_name": "Awa", "last_name": "Ndiaye", "phone": "77 123 45 67",
                  "email": "awa.ndiaye@exemple.sn", "situation": "university_student", **data},
        )  # fmt: skip
        Lead.objects.filter(pk=lead.pk).update(status="pre_registered")
        lead.refresh_from_db()
        return lead

    return _make


class TestDecision:
    @pytest.mark.parametrize(
        ("decision", "subject"),
        [
            ("accepted", "est acceptée"),
            ("waiting", "liste d'attente"),
            ("refused", "Réponse à votre demande"),
        ],
    )
    def test_each_decision_is_emailed_without_the_internal_comment(
        self, decision, subject, pre_registered, staff, django_capture_on_commit_callbacks
    ):
        lead = pre_registered()
        with django_capture_on_commit_callbacks(execute=True):
            admissions.decide(
                actor=staff("admissions"), lead=lead, decision=decision, comment="Note interne confidentielle"
            )
        [message] = mail.outbox
        assert subject in message.subject and message.to == ["awa.ndiaye@exemple.sn"]
        assert "confidentielle" not in body(message)
        assert EmailLog.objects.get().kind == f"admission_{decision}"

    def test_acceptance_never_announces_a_confirmed_enrollment(
        self, pre_registered, staff, django_capture_on_commit_callbacks
    ):
        with django_capture_on_commit_callbacks(execute=True):
            admissions.decide(actor=staff("admissions"), lead=pre_registered(), decision="accepted")
        assert "n'est réservée qu'une fois l'inscription confirmée" in mail.outbox[0].body

    def test_disabled_decisions_are_not_emailed(
        self, pre_registered, staff, django_capture_on_commit_callbacks
    ):
        configure(email_admission_decisions=False)
        with django_capture_on_commit_callbacks(execute=True):
            admissions.decide(actor=staff("admissions"), lead=pre_registered(), decision="accepted")
        assert mail.outbox == []

    def test_nothing_leaves_when_the_operation_fails(
        self, pre_registered, staff, django_capture_on_commit_callbacks
    ):
        lead = pre_registered()
        with django_capture_on_commit_callbacks(execute=True), pytest.raises(Exception):  # noqa: B017
            admissions.decide(actor=staff("admissions"), lead=lead, decision="refused")  # motif manquant
        assert mail.outbox == []


class TestEnrollment:
    def test_confirmation_email_lists_the_schedule(
        self, make_enrollment, staff, django_capture_on_commit_callbacks
    ):
        enrollment = make_enrollment()
        mail.outbox.clear()
        with django_capture_on_commit_callbacks(execute=True):
            students.confirm(actor=staff("finance"), enrollment=enrollment)
        [message] = mail.outbox
        assert message.subject.startswith("Votre inscription est confirmée")
        assert message.to == [enrollment.student.user.email]
        count = enrollment.installments.count()
        assert f"Votre échéancier ({count} échéances)" in message.body
        assert "Activez votre compte" in message.body  # compte jamais activé
        assert EmailLog.objects.get().target_type == "enrollment"

    def test_disabled_enrollment_emails(self, make_enrollment, staff, django_capture_on_commit_callbacks):
        configure(email_enrollment_updates=False)
        enrollment = make_enrollment()
        mail.outbox.clear()
        with django_capture_on_commit_callbacks(execute=True):
            students.confirm(actor=staff("finance"), enrollment=enrollment)
        assert mail.outbox == []


class TestNotificationCopies:
    def test_only_the_kinds_chosen_by_the_administration(self, make_user, django_capture_on_commit_callbacks):
        first, second = make_user(), make_user()
        with django_capture_on_commit_callbacks(execute=True):
            notify([first, second], kind="announcement", title="Rentrée", body="Lundi 9 h", link="/espace")
        assert mail.outbox == []

        configure(email_notification_kinds=["announcement"])
        with django_capture_on_commit_callbacks(execute=True):
            notify([first, second], kind="announcement", title="Rentrée", body="Lundi 9 h", link="/espace")
            notify([first], kind="grade_published", title="Note publiée")
        assert sorted(message.to[0] for message in mail.outbox) == sorted([first.email, second.email])
        assert "http://localhost:5173/espace" in mail.outbox[0].body
        assert EmailLog.objects.filter(kind="notification", delivery="sent").count() == 2


class TestSettingsApi:
    def test_admin_chooses_the_channels_and_the_change_is_audited(self, admin, client_for):
        response = client_for(admin).patch(
            SETTINGS,
            {
                "email_lead_acknowledgment": False,
                "lead_alert_email": "admissions@exemple.sn",
                "email_notification_kinds": ["grade_published", "announcement", "announcement"],
                "secondary_phone": "+221 78 000 00 00",
            },
            format="json",
        )
        assert response.status_code == 200
        data = response.json()
        assert data["email_notification_kinds"] == ["grade_published", "announcement"]
        assert {"id": "announcement", "label": "Annonce"} in data["notification_kinds"]
        config = AcademySettings.load()
        assert config.email_lead_acknowledgment is False and config.secondary_phone == "+221 78 000 00 00"
        assert AuditLog.objects.filter(action="academy_settings.update").exists()

    def test_unknown_notification_kind_is_rejected(self, admin, client_for):
        response = client_for(admin).patch(SETTINGS, {"email_notification_kinds": ["sms"]}, format="json")
        assert response.status_code == 400

    def test_secondary_phone_is_public(self, api_client):
        configure(secondary_phone="+221 78 000 00 00")
        contact = api_client.get("/api/v1/site/content/").json()["contact"]
        assert contact["secondary_phone"] == "+221 78 000 00 00"


class TestEmailLogApi:
    def test_admin_reads_the_log_filtered_by_result(self, admin, client_for, course, settings):
        apply(course)
        settings.EMAIL_BACKEND = "common.tests.test_emails.RefusingBackend"
        apply(course, email="autre@exemple.sn")
        rows = client_for(admin).get(EMAILS, {"delivery": "failed"}).json()["results"]
        assert [row["to"] for row in rows] == ["autre@exemple.sn"]
        assert rows[0]["kind_label"] == "Accusé de réception de préinscription"
        assert "body" not in rows[0]

    def test_reserved_to_the_administration(self, staff, client_for, api_client):
        assert client_for(staff("admissions")).get(EMAILS).status_code == 403
        assert api_client.get(EMAILS).status_code in (401, 403)
