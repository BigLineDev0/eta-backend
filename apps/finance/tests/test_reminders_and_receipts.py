"""Rappels automatiques de paiement et envoi des reçus (décision du 23/12/2026). Données fictives.

Échéancier de `confirmed_enrollment` : inscription 10 000 (jour de la confirmation), puis 3 × 7 500
les 05/02, 05/03 et 05/04/2027.
"""

import datetime

import pytest
from django.core import mail
from django.core.management import call_command
from django.utils import timezone

from apps.communications.models import Notification
from apps.finance import services
from apps.finance.models import Payment, PaymentReminder, Receipt
from common.models import AcademySettings, AuditLog, EmailLog

pytestmark = pytest.mark.django_db

PAYMENTS = "/api/v1/finance/payments/"
FEB_5 = datetime.date(2027, 2, 5)


def pay(client, enrollment, amount, **extra):
    payload = {
        "enrollment": enrollment.pk,
        "amount": amount,
        "paid_on": str(timezone.localdate()),
        "method": "cash",
        **extra,
    }
    return client.post(PAYMENTS, payload, format="json")


@pytest.fixture
def finance_client(staff, client_for):
    return client_for(staff("finance"))


def set_config(**values):
    config = AcademySettings.load()
    for key, value in values.items():
        setattr(config, key, value)
    config.save()


class TestAutomaticReminders:
    def test_first_reminder_three_days_before_once(self, confirmed_enrollment):
        enrollment = confirmed_enrollment()
        assert services.send_payment_reminders(today=FEB_5 - datetime.timedelta(days=4))["before_due"] == 0
        result = services.send_payment_reminders(today=FEB_5 - datetime.timedelta(days=3))
        assert result == {"enabled": True, "before_due": 1, "overdue": 0}
        reminder = PaymentReminder.objects.get()
        assert reminder.kind == "before_due" and reminder.author is None
        assert reminder.installment.label == "Mensualité 1" and reminder.enrollment == enrollment
        assert "7\u202f500 FCFA" in reminder.outcome
        assert (
            Notification.objects.filter(kind="payment_reminder", target_id=reminder.installment_id).count()
            == 1
        )
        assert len(mail.outbox) == 1
        assert mail.outbox[0].to == [enrollment.student.user.email]
        assert "05/02/2027" in mail.outbox[0].subject
        assert EmailLog.objects.filter(kind="payment_reminder").count() == 1
        # Nouveau passage le lendemain ou le jour même : aucun doublon.
        assert services.send_payment_reminders(today=FEB_5 - datetime.timedelta(days=2))["before_due"] == 0
        assert services.send_payment_reminders(today=FEB_5)["before_due"] == 0
        assert PaymentReminder.objects.count() == 1 and len(mail.outbox) == 1
        assert AcademySettings.load().reminders_last_run_at is not None

    def test_second_reminder_five_days_late(self, confirmed_enrollment):
        confirmed_enrollment()
        assert services.send_payment_reminders(today=FEB_5 + datetime.timedelta(days=4))["overdue"] == 0
        result = services.send_payment_reminders(today=FEB_5 + datetime.timedelta(days=5))
        assert result["overdue"] == 1
        assert PaymentReminder.objects.get(kind="overdue").installment.label == "Mensualité 1"
        assert Notification.objects.filter(kind="payment_overdue").count() == 1
        assert mail.outbox[-1].subject.startswith("Paiement en retard : Mensualité 1")
        assert services.send_payment_reminders(today=FEB_5 + datetime.timedelta(days=6))["overdue"] == 0

    def test_catch_up_is_limited(self, confirmed_enrollment):
        confirmed_enrollment()
        late = FEB_5 + datetime.timedelta(days=5 + services.OVERDUE_CATCH_UP_DAYS)
        assert services.send_payment_reminders(today=late)["overdue"] == 1
        PaymentReminder.objects.all().delete()
        Notification.objects.all().delete()
        too_late = late + datetime.timedelta(days=1)
        assert services.send_payment_reminders(today=too_late)["overdue"] == 0

    def test_paid_or_pending_installment_is_not_reminded(self, confirmed_enrollment, finance_client):
        enrollment = confirmed_enrollment()
        assert pay(finance_client, enrollment, 17500).status_code == 201  # inscription + mensualité 1
        assert services.send_payment_reminders(today=FEB_5 - datetime.timedelta(days=3))["before_due"] == 0
        set_config(payment_verification_required=True)
        second = confirmed_enrollment()
        assert pay(finance_client, second, 17500).status_code == 201
        assert Payment.objects.filter(enrollment=second, status="pending_verification").exists()
        assert services.send_payment_reminders(today=FEB_5 - datetime.timedelta(days=3))["before_due"] == 0

    def test_partial_payment_reminds_the_rest(self, confirmed_enrollment, finance_client):
        enrollment = confirmed_enrollment()
        assert pay(finance_client, enrollment, 12500).status_code == 201  # 2 500 sur la mensualité 1
        services.send_payment_reminders(today=FEB_5 - datetime.timedelta(days=1))
        assert "5\u202f000 FCFA" in PaymentReminder.objects.get().outcome

    def test_cancelled_or_finished_enrollment_and_waived_installment_skipped(self, confirmed_enrollment):
        cancelled = confirmed_enrollment()
        type(cancelled).objects.filter(pk=cancelled.pk).update(status="cancelled")
        waived = confirmed_enrollment()
        waived.installments.filter(label="Mensualité 1").update(waived_at=timezone.now())
        assert services.send_payment_reminders(today=FEB_5 - datetime.timedelta(days=3))["before_due"] == 0

    def test_installment_due_at_confirmation_has_no_before_reminder(self, confirmed_enrollment):
        enrollment = confirmed_enrollment()
        fee = enrollment.installments.get(kind="registration")
        result = services.send_payment_reminders(today=fee.due_date)
        assert result["before_due"] == 0

    def test_disabled_and_custom_delays(self, confirmed_enrollment):
        confirmed_enrollment()
        set_config(payment_reminders_enabled=False)
        assert services.send_payment_reminders(today=FEB_5 - datetime.timedelta(days=3)) == {
            "enabled": False,
            "before_due": 0,
            "overdue": 0,
        }
        set_config(payment_reminders_enabled=True, reminder_days_before=7, overdue_reminder_days=2)
        assert services.send_payment_reminders(today=FEB_5 - datetime.timedelta(days=7))["before_due"] == 1
        assert services.send_payment_reminders(today=FEB_5 + datetime.timedelta(days=2))["overdue"] == 1

    def test_manual_reminders_are_unaffected(self, confirmed_enrollment, finance_client):
        enrollment = confirmed_enrollment()
        installment = enrollment.installments.get(label="Mensualité 1")
        for _ in range(2):
            response = finance_client.post(
                "/api/v1/finance/reminders/",
                {
                    "enrollment": enrollment.pk,
                    "installment": installment.pk,
                    "channel": "call",
                    "outcome": "Joint",
                },
                format="json",
            )
            assert response.status_code == 201
            assert response.json()["kind"] == "manual"
        services.send_payment_reminders(today=FEB_5 - datetime.timedelta(days=3))
        assert PaymentReminder.objects.filter(installment=installment).count() == 3

    def test_run_endpoint_and_rights(self, confirmed_enrollment, finance_client, staff, client_for):
        confirmed_enrollment()
        url = "/api/v1/finance/reminders/run/"
        assert client_for(staff("pedagogy")).post(url).status_code == 403
        response = finance_client.post(url)
        assert response.status_code == 200
        body = response.json()
        assert body["enabled"] is True and body["last_run_at"]
        assert AuditLog.objects.filter(action="payment_reminders.run").exists()

    def test_daily_command(self, confirmed_enrollment, capsys):
        confirmed_enrollment()
        call_command("send_payment_reminders")
        assert "rappel(s) avant échéance" in capsys.readouterr().out

    def test_reminder_kinds_not_offered_as_email_copies(self, staff, client_for):
        client = client_for(staff("admin"))
        data = client.get("/api/v1/academy-settings/").json()
        assert "payment_reminder" not in [item["id"] for item in data["notification_kinds"]]
        response = client.patch(
            "/api/v1/academy-settings/",
            {"email_notification_kinds": ["payment_reminder", "grade_published"], "reminder_days_before": 4},
            format="json",
        )
        assert response.status_code == 200, response.json()
        assert response.json()["email_notification_kinds"] == ["grade_published"]
        assert response.json()["reminder_days_before"] == 4
        bad = client.patch("/api/v1/academy-settings/", {"overdue_reminder_days": 0}, format="json")
        assert bad.status_code == 400


class TestReceiptEmails:
    def test_receipt_sent_automatically_with_pdf(
        self, confirmed_enrollment, finance_client, django_capture_on_commit_callbacks
    ):
        enrollment = confirmed_enrollment()
        with django_capture_on_commit_callbacks(execute=True):
            response = pay(finance_client, enrollment, 17500)
        assert response.status_code == 201
        assert response.json()["receipt_emailed"] is True
        assert response.json()["contact"]["email"] == enrollment.student.user.email
        receipt = Receipt.objects.get()
        assert len(mail.outbox) == 1
        message = mail.outbox[0]
        assert message.to == [enrollment.student.user.email]
        assert receipt.number in message.subject
        filename, content, mimetype = message.attachments[0]
        assert filename == f"recu-{receipt.number}.pdf" and mimetype == "application/pdf"
        assert content.startswith(b"%PDF")
        assert "Mensualité 1" in message.body and "17\u202f500 FCFA" in message.body
        assert EmailLog.objects.get(kind="receipt").target_id == receipt.pk

    def test_no_automatic_receipt_when_disabled_or_pending(
        self, confirmed_enrollment, finance_client, django_capture_on_commit_callbacks
    ):
        first, second = confirmed_enrollment(), confirmed_enrollment()
        set_config(email_receipts=False)
        with django_capture_on_commit_callbacks(execute=True):
            response = pay(finance_client, first, 10000)
        assert response.status_code == 201 and response.json()["receipt_emailed"] is False
        set_config(email_receipts=True, payment_verification_required=True)
        with django_capture_on_commit_callbacks(execute=True):
            assert pay(finance_client, second, 10000).status_code == 201
        assert mail.outbox == []

    def test_receipt_sent_on_verification(
        self, confirmed_enrollment, finance_client, staff, client_for, django_capture_on_commit_callbacks
    ):
        set_config(payment_verification_required=True)
        payment_id = pay(finance_client, confirmed_enrollment(), 10000).json()["id"]
        with django_capture_on_commit_callbacks(execute=True):
            response = client_for(staff("finance")).post(
                f"{PAYMENTS}{payment_id}/verify/", {"reason": "Vu sur le relevé"}, format="json"
            )
        assert response.status_code == 200, response.json()
        assert len(mail.outbox) == 1 and mail.outbox[0].attachments

    def test_send_endpoint(self, confirmed_enrollment, finance_client, staff, client_for):
        enrollment = confirmed_enrollment()
        pay(finance_client, enrollment, 10000)
        receipt = Receipt.objects.get()
        url = f"/api/v1/finance/receipts/{receipt.number}/send/"
        assert client_for(staff("pedagogy")).post(url).status_code == 403
        response = finance_client.post(url)
        assert response.status_code == 200
        assert response.json() == {"delivery": "sent", "to": enrollment.student.user.email}
        assert len(mail.outbox) == 1
        assert AuditLog.objects.filter(action="receipt.email").count() == 1

    def test_cancelled_receipt_is_not_sent(self, confirmed_enrollment, finance_client):
        enrollment = confirmed_enrollment()
        payment_id = pay(finance_client, enrollment, 10000).json()["id"]
        cancel = finance_client.post(
            f"{PAYMENTS}{payment_id}/cancel/", {"reason": "Erreur de saisie"}, format="json"
        )
        assert cancel.status_code == 200, cancel.json()
        receipt = Receipt.objects.get()
        response = finance_client.post(f"/api/v1/finance/receipts/{receipt.number}/send/")
        assert response.status_code == 409
        assert response.json()["code"] == "payment_cancelled"
        assert mail.outbox == []
