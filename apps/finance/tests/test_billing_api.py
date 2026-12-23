"""Remboursements, échéances (statut, report, remise), réduction, impayés, relances, synthèse et
espace apprenant (REGLES_METIER §5). Données fictives."""

import datetime

import pytest
from django.utils import timezone

from apps.finance import selectors
from apps.finance.models import Installment
from common.models import AuditLog

pytestmark = pytest.mark.django_db

PAYMENTS = "/api/v1/finance/payments/"
INSTALLMENTS = "/api/v1/finance/installments/"
TODAY = timezone.localdate


def pay(client, enrollment, amount, **extra):
    payload = {"enrollment": enrollment.pk, "amount": amount, "paid_on": str(TODAY()), "method": "cash"}
    return client.post(PAYMENTS, {**payload, **extra}, format="json").json()


def billing(client, enrollment):
    return client.get(f"/api/v1/finance/enrollments/{enrollment.pk}/billing/").json()


def shift_due_dates(enrollment, days):
    """Rend l'échéancier échu : chaque date recule de `days` jours."""
    for item in enrollment.installments.all():
        Installment.objects.filter(pk=item.pk).update(due_date=item.due_date - datetime.timedelta(days=days))


@pytest.fixture
def finance(staff, client_for):
    return client_for(staff("finance"))


class TestInstallmentStatus:
    def test_computed_statuses(self, confirmed_enrollment):
        enrollment = confirmed_enrollment()
        today = datetime.date(2027, 3, 1)
        items = {i.rank: i for i in selectors.enrollment_installments(enrollment, today=today)}
        # Inscription (aujourd'hui de la confirmation) et M1 (05/02) échues ; M2 (05/03) dans 4 jours.
        assert items[1].status == "overdue"
        assert items[2].status == "overdue"
        assert items[2].days_late == 24
        assert items[3].status == "due_soon"
        assert items[4].status == "upcoming"

    def test_partial_and_paid(self, finance, confirmed_enrollment):
        enrollment = confirmed_enrollment()
        pay(finance, enrollment, 12000)
        statuses = [i["status"] for i in billing(finance, enrollment)["installments"]]
        assert statuses[:2] == ["paid", "partial"]


class TestRefunds:
    def test_request_then_approve_reduces_collected(self, staff, client_for, confirmed_enrollment):
        fin, admin = client_for(staff("finance")), client_for(staff("admin"))
        enrollment = confirmed_enrollment()
        payment = pay(fin, enrollment, 17500)
        too_much = fin.post(
            "/api/v1/finance/refunds/",
            {"payment": payment["id"], "amount": 20000, "method": "cash", "reason": "Trop perçu"},
        )
        assert too_much.status_code == 400
        no_reason = fin.post(
            "/api/v1/finance/refunds/", {"payment": payment["id"], "amount": 5000, "method": "cash"}
        )
        assert no_reason.status_code == 400
        refund = fin.post(
            "/api/v1/finance/refunds/",
            {"payment": payment["id"], "amount": 5000, "method": "wave", "reason": "Désistement partiel"},
        )
        assert refund.status_code == 201
        refund = refund.json()
        assert refund["status"] == "requested"
        assert billing(fin, enrollment)["balances"]["collected"] == "17500"
        url = f"/api/v1/finance/refunds/{refund['id']}/approve/"
        assert fin.post(url, {"reason": "ok"}).status_code == 403
        response = admin.post(url, {"reason": "Validé par l'administration", "refunded_on": str(TODAY())})
        assert response.status_code == 200
        assert response.json()["status"] == "approved"
        data = billing(fin, enrollment)
        assert data["balances"]["collected"] == "12500"
        # Retiré de la dernière échéance imputée (M1) : elle redevient partiellement due.
        m1 = data["installments"][1]
        assert (m1["paid_amount"], m1["status"]) == ("2500", "partial")
        assert admin.post(url, {"reason": "encore"}).status_code == 409
        # Un paiement remboursé ne peut plus être annulé.
        cancel = fin.post(f"{PAYMENTS}{payment['id']}/cancel/", {"reason": "x"})
        assert cancel.status_code == 409
        assert cancel.json()["code"] == "payment_has_refunds"
        assert AuditLog.objects.filter(action__in=["refund.request", "refund.approve"]).count() == 2

    def test_requester_with_admin_function_cannot_approve(self, staff, client_for, confirmed_enrollment):
        both = client_for(staff("finance", "admin"))
        payment = pay(both, confirmed_enrollment(), 10000)
        refund = both.post(
            "/api/v1/finance/refunds/",
            {"payment": payment["id"], "amount": 1000, "method": "cash", "reason": "x"},
        ).json()
        assert (
            both.post(f"/api/v1/finance/refunds/{refund['id']}/approve/", {"reason": "ok"}).status_code == 403
        )

    def test_reject(self, staff, client_for, confirmed_enrollment):
        fin, admin = client_for(staff("finance")), client_for(staff("admin"))
        payment = pay(fin, confirmed_enrollment(), 10000)
        refund = fin.post(
            "/api/v1/finance/refunds/",
            {"payment": payment["id"], "amount": 1000, "method": "cash", "reason": "x"},
        ).json()
        url = f"/api/v1/finance/refunds/{refund['id']}/reject/"
        assert admin.post(url, {}).status_code == 400
        response = admin.post(url, {"reason": "Pas de trop perçu"})
        assert response.json()["status"] == "rejected"
        assert fin.get("/api/v1/finance/refunds/", {"status": "rejected"}).json()["count"] == 1


class TestInstallmentChanges:
    def test_postpone_and_amount_change(self, finance, confirmed_enrollment):
        enrollment = confirmed_enrollment()
        pay(finance, enrollment, 12000)
        m1 = enrollment.installments.get(rank=2)
        url = f"{INSTALLMENTS}{m1.pk}/"
        assert finance.patch(url, {"due_date": "2027-02-20"}).status_code == 400  # motif
        assert finance.patch(url, {"amount_due": 1000, "reason": "x"}).status_code == 400  # < 2 000 imputés
        response = finance.patch(
            url, {"due_date": "2027-02-20", "amount_due": 5000, "reason": "Accord familial"}
        )
        assert response.status_code == 200
        body = response.json()
        assert (body["due_date"], body["amount_due"], body["remaining"]) == ("2027-02-20", "5000", "3000")
        log = AuditLog.objects.get(action="installment.update")
        assert log.before == {"due_date": "2027-02-05", "amount_due": 7500}

    def test_waive(self, finance, confirmed_enrollment):
        enrollment = confirmed_enrollment()
        pay(finance, enrollment, 1000)
        paid, m3 = enrollment.installments.get(rank=1), enrollment.installments.get(rank=4)
        conflict = finance.post(f"{INSTALLMENTS}{paid.pk}/waive/", {"reason": "Geste"})
        assert conflict.status_code == 409
        assert conflict.json()["code"] == "installment_has_payments"
        assert finance.post(f"{INSTALLMENTS}{m3.pk}/waive/", {}).status_code == 400
        response = finance.post(f"{INSTALLMENTS}{m3.pk}/waive/", {"reason": "Bourse"})
        assert response.json()["status"] == "waived"
        assert billing(finance, enrollment)["balances"]["total_planned"] == "25000"
        assert finance.post(f"{INSTALLMENTS}{m3.pk}/waive/", {"reason": "Bourse"}).status_code == 409

    def test_rights(self, staff, client_for, confirmed_enrollment):
        m1 = confirmed_enrollment().installments.get(rank=2)
        admin = client_for(staff("pedagogy"))  # sans le bloc finances
        assert (
            admin.patch(f"{INSTALLMENTS}{m1.pk}/", {"due_date": "2027-03-01", "reason": "x"}).status_code
            == 403
        )
        assert admin.post(f"{INSTALLMENTS}{m1.pk}/waive/", {"reason": "x"}).status_code == 403


class TestDiscount:
    def test_before_confirmation_applies_at_generation(self, finance, make_enrollment):
        from apps.students import services as students

        enrollment = make_enrollment()
        url = f"/api/v1/enrollments/{enrollment.pk}/discount/"
        assert finance.post(url, {"amount": 9000}).status_code == 400  # motif
        assert finance.post(url, {"amount": 99999, "reason": "x"}).status_code == 400
        assert finance.post(url, {"amount": 9000, "reason": "Fratrie"}).status_code == 200
        enrollment.refresh_from_db()
        students.confirm(actor=None, enrollment=enrollment)
        amounts = list(enrollment.installments.filter(kind="monthly").values_list("amount_due", flat=True))
        assert amounts == [7500, 6000]

    def test_after_confirmation_increase_only(self, finance, confirmed_enrollment):
        enrollment = confirmed_enrollment()
        url = f"/api/v1/enrollments/{enrollment.pk}/discount/"
        response = finance.post(url, {"amount": 9000, "reason": "Bourse partielle"})
        assert response.status_code == 200
        rows = [(i["label"], i["amount_due"], i["status"]) for i in response.json()["installments"]]
        assert rows[2:] == [("Mensualité 2", "6000", "upcoming"), ("Mensualité 3", "7500", "waived")]
        assert response.json()["enrollment"]["discount_amount"] == "9000"
        decrease = finance.post(url, {"amount": 1000, "reason": "Erreur"})
        assert decrease.status_code == 409
        assert decrease.json()["code"] == "discount_decrease"
        assert AuditLog.objects.filter(action="enrollment.discount").count() == 1


class TestOverdueAndReminders:
    def test_overdue_list_filters_and_reminder(self, staff, client_for, confirmed_enrollment, make_cohort):
        fin = client_for(staff("finance"))
        cohort = make_cohort()
        late = confirmed_enrollment()
        late.cohort = cohort
        late.save(update_fields=["cohort"])
        shift_due_dates(late, 60)  # inscription et M1 échues
        on_time = confirmed_enrollment()
        pay(fin, late, 10000)
        response = fin.get(f"{INSTALLMENTS}overdue/")
        assert response.status_code == 200
        rows = response.json()["results"]
        assert [(r["enrollment"]["id"], r["label"]) for r in rows] == [(late.pk, "Mensualité 1")]
        assert rows[0]["days_late"] > 0
        assert rows[0]["last_reminder_at"] is None
        assert fin.get(f"{INSTALLMENTS}overdue/", {"cohort": cohort.pk}).json()["count"] == 1
        assert fin.get(f"{INSTALLMENTS}overdue/", {"min_days": 400}).json()["count"] == 0
        assert on_time.pk not in {r["enrollment"]["id"] for r in rows}

        m1 = late.installments.get(rank=2)
        reminder = fin.post(
            "/api/v1/finance/reminders/",
            {
                "enrollment": late.pk,
                "installment": m1.pk,
                "channel": "whatsapp",
                "outcome": "Promesse de paiement",
                "next_follow_up_at": (timezone.now() + datetime.timedelta(days=7)).isoformat(),
            },
            format="json",
        )
        assert reminder.status_code == 201
        assert fin.get(f"{INSTALLMENTS}overdue/").json()["results"][0]["last_reminder_at"] is not None
        wrong = fin.post(
            "/api/v1/finance/reminders/",
            {"enrollment": on_time.pk, "installment": m1.pk, "channel": "call", "outcome": "x"},
        )
        assert wrong.status_code == 400
        assert fin.get("/api/v1/finance/reminders/", {"enrollment": late.pk}).json()["count"] == 1

    def test_overdue_and_reminders_restricted(self, staff, client_for):
        for functions in (("pedagogy",), ()):
            client = client_for(staff(*functions))
            assert client.get(f"{INSTALLMENTS}overdue/").status_code == 403
            assert client.get("/api/v1/finance/reminders/").status_code == 403
        assert client_for(staff("admin")).get(f"{INSTALLMENTS}overdue/").status_code == 200
        assert client_for(staff("admin")).get("/api/v1/finance/reminders/").status_code == 200


class TestSummary:
    def test_values_and_null_rate(self, staff, client_for, confirmed_enrollment):
        fin = client_for(staff("finance"))
        enrollment = confirmed_enrollment()
        shift_due_dates(enrollment, 60)
        pay(fin, enrollment, 12000)
        data = client_for(staff("pedagogy")).get("/api/v1/finance/summary/").json()
        # Échues : inscription 10 000 + M1 7 500 = 17 500 ; réglé dessus 12 000.
        assert data["expected"] == "17500"
        assert data["collected"] == "12000"
        assert data["remaining"] == "20500"
        assert data["overdue"]["amount"] == "5500"
        assert data["overdue"]["enrollments"] == 1
        assert data["recovery_rate"] == round(12000 / 17500, 4)
        empty = client_for(staff("pedagogy")).get("/api/v1/finance/summary/", {"to": "2000-01-01"}).json()
        assert empty["expected"] == "0"
        assert empty["recovery_rate"] is None
        bad = fin.get("/api/v1/finance/summary/", {"from": "2027-02-01", "to": "2027-01-01"})
        assert bad.status_code == 400

    def test_student_cannot_see_summary(self, client_for, confirmed_enrollment):
        enrollment = confirmed_enrollment()
        assert client_for(enrollment.student.user).get("/api/v1/finance/summary/").status_code == 403


class TestStudentSpace:
    def test_my_billing_and_receipts(self, finance, client_for, confirmed_enrollment):
        mine = confirmed_enrollment()
        other = confirmed_enrollment()
        receipt = pay(finance, mine, 10000, note="Note interne")["receipt"]
        other_receipt = pay(finance, other, 10000)["receipt"]
        student = client_for(mine.student.user)
        data = student.get("/api/v1/me/billing/").json()
        assert len(data) == 1
        assert data[0]["enrollment"]["id"] == mine.pk
        payment = data[0]["payments"][0]
        assert payment["receipt"] == receipt
        assert "note" not in payment and "recorded_by" not in payment
        assert "waived_reason" not in data[0]["installments"][0]
        assert student.get(f"/api/v1/me/receipts/{receipt}/").status_code == 200
        assert student.get(f"/api/v1/me/receipts/{other_receipt}/").status_code == 404
        assert student.get(f"/api/v1/finance/receipts/{receipt}/").status_code == 403
