"""Paiements, imputations, reçus, annulations (REGLES_METIER §5.3, §5.4). Données fictives.

Échéancier de `confirmed_enrollment` : inscription 10 000 (jour de la confirmation), puis 3 × 7 500
les 05/02, 05/03 et 05/04/2027.
"""

import datetime
import json

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from apps.finance.models import Payment, Receipt
from common.models import AcademySettings, AuditLog

pytestmark = pytest.mark.django_db

PAYMENTS = "/api/v1/finance/payments/"


def billing(client, enrollment):
    return client.get(f"/api/v1/finance/enrollments/{enrollment.pk}/billing/").json()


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


class TestPreviewAndRecord:
    def test_preview_allocates_oldest_first_without_writing(self, finance_client, confirmed_enrollment):
        enrollment = confirmed_enrollment()
        response = finance_client.post(
            f"{PAYMENTS}preview/", {"enrollment": enrollment.pk, "amount": 12000}, format="json"
        )
        assert response.status_code == 200
        lines = response.json()["allocations"]
        assert [(line["label"], line["amount"]) for line in lines] == [
            ("Frais d'inscription", "10000"),
            ("Mensualité 1", "2000"),
        ]
        assert lines[1]["remaining_after"] == "5500"
        assert not Payment.objects.exists()

    def test_record_validates_issues_receipt_and_keeps_enrollment_status(
        self, finance_client, confirmed_enrollment
    ):
        enrollment = confirmed_enrollment()
        response = pay(finance_client, enrollment, 12000)
        assert response.status_code == 201
        body = response.json()
        year = timezone.localdate().year
        assert body["reference"] == f"PAY-{year}-00001"
        assert body["status"] == "validated"
        assert body["receipt"] == f"REC-{year}-00001"
        assert [a["amount"] for a in body["allocations"]] == ["10000", "2000"]
        enrollment.refresh_from_db()
        assert enrollment.status == "confirmed"  # un paiement ne change jamais le statut
        data = billing(finance_client, enrollment)
        assert data["balances"]["collected"] == "12000"
        assert data["balances"]["remaining"] == "20500"
        assert [i["status"] for i in data["installments"]][:2] == ["paid", "partial"]
        assert AuditLog.objects.filter(action="payment.create").count() == 1

    def test_amount_above_remaining_is_refused(self, finance_client, confirmed_enrollment):
        response = pay(finance_client, confirmed_enrollment(), 40000)
        assert response.status_code == 400
        assert "32 500 FCFA" in response.json()["amount"][0]

    def test_full_advance_is_accepted(self, finance_client, confirmed_enrollment):
        enrollment = confirmed_enrollment()
        assert pay(finance_client, enrollment, 32500).status_code == 201
        statuses = {i["status"] for i in billing(finance_client, enrollment)["installments"]}
        assert statuses == {"paid"}
        assert pay(finance_client, enrollment, 1000).status_code == 400

    def test_future_date_refused(self, finance_client, confirmed_enrollment):
        tomorrow = timezone.localdate() + datetime.timedelta(days=1)
        response = pay(finance_client, confirmed_enrollment(), 1000, paid_on=str(tomorrow))
        assert response.status_code == 400
        assert "paid_on" in response.json()

    def test_no_schedule_conflict(self, finance_client, make_enrollment):
        response = pay(finance_client, make_enrollment(), 1000)
        assert response.status_code == 409
        assert response.json()["code"] == "no_schedule"


class TestReferences:
    def test_reference_required_except_cash(self, finance_client, confirmed_enrollment):
        enrollment = confirmed_enrollment()
        response = pay(finance_client, enrollment, 1000, method="wave")
        assert response.status_code == 400
        assert "external_reference" in response.json()
        assert pay(finance_client, enrollment, 1000).status_code == 201

    def test_unknown_or_inactive_method(self, finance_client, confirmed_enrollment):
        response = pay(finance_client, confirmed_enrollment(), 1000, method="bitcoin")
        assert response.status_code == 400

    def test_duplicate_reference_conflict_until_cancelled(self, finance_client, confirmed_enrollment):
        first, second = confirmed_enrollment(), confirmed_enrollment()
        created = pay(finance_client, first, 1000, method="wave", external_reference="WV-123")
        assert created.status_code == 201
        response = pay(finance_client, second, 1000, method="wave", external_reference="WV-123")
        assert response.status_code == 409
        assert response.json()["code"] == "duplicate_reference"
        # Même référence chez un autre moyen : acceptée.
        assert (
            pay(finance_client, second, 1000, method="orange_money", external_reference="WV-123").status_code
            == 201
        )
        finance_client.post(f"{PAYMENTS}{created.json()['id']}/cancel/", {"reason": "Saisie en double"})
        assert (
            pay(finance_client, second, 1000, method="wave", external_reference="WV-123").status_code == 201
        )


class TestAllocationRules:
    def test_partial_payment_refused_when_not_allowed(self, finance_client, confirmed_enrollment):
        enrollment = confirmed_enrollment(partial_payment_allowed=False)
        response = pay(finance_client, enrollment, 12000)
        assert response.status_code == 400
        assert "Paiements partiels non acceptés" in response.json()["amount"][0]
        assert pay(finance_client, enrollment, 17500).status_code == 201

    def test_custom_allocations(self, finance_client, confirmed_enrollment):
        enrollment = confirmed_enrollment()
        other = confirmed_enrollment()
        m2 = enrollment.installments.get(rank=3)
        mismatch = pay(finance_client, enrollment, 5000, allocations=[{"installment": m2.pk, "amount": 4000}])
        assert mismatch.status_code == 400
        foreign = other.installments.get(rank=1)
        wrong = pay(
            finance_client, enrollment, 5000, allocations=[{"installment": foreign.pk, "amount": 5000}]
        )
        assert wrong.status_code == 400
        too_much = pay(finance_client, enrollment, 8000, allocations=[{"installment": m2.pk, "amount": 8000}])
        assert too_much.status_code == 400
        ok = pay(finance_client, enrollment, 7500, allocations=[{"installment": m2.pk, "amount": 7500}])
        assert ok.status_code == 201
        assert ok.json()["allocations"][0]["label"] == "Mensualité 2"


class TestVerification:
    @pytest.fixture(autouse=True)
    def _double_check(self, db):
        settings = AcademySettings.load()
        settings.payment_verification_required = True
        settings.save()

    def test_pending_then_verified_by_someone_else(self, staff, client_for, confirmed_enrollment):
        author, checker = staff("finance"), staff("finance")
        enrollment = confirmed_enrollment()
        body = pay(client_for(author), enrollment, 10000).json()
        assert body["status"] == "pending_verification"
        assert body["receipt"] is None
        balances = billing(client_for(author), enrollment)["balances"]
        assert balances["collected"] == "0"
        assert balances["pending_verification"] == "10000"
        url = f"{PAYMENTS}{body['id']}/verify/"
        assert client_for(author).post(url, {"reason": "Contrôlé"}).status_code == 403
        assert client_for(checker).post(url, {}).status_code == 400
        response = client_for(checker).post(url, {"reason": "Relevé Wave contrôlé"})
        assert response.status_code == 200
        assert response.json()["status"] == "validated"
        assert response.json()["receipt"].startswith("REC-")
        assert AuditLog.objects.filter(action="payment.validate", reason="Relevé Wave contrôlé").exists()

    def test_pending_amount_is_reserved(self, finance_client, confirmed_enrollment):
        enrollment = confirmed_enrollment()
        pay(finance_client, enrollment, 30000)
        response = pay(finance_client, enrollment, 3000)
        assert response.status_code == 400
        assert "2 500 FCFA" in response.json()["amount"][0]


class TestCancellation:
    def test_same_day_cancel_keeps_receipt_marked_cancelled(self, finance_client, confirmed_enrollment):
        enrollment = confirmed_enrollment()
        payment = pay(finance_client, enrollment, 10000).json()
        url = f"{PAYMENTS}{payment['id']}/cancel/"
        assert finance_client.post(url, {}).status_code == 400  # motif obligatoire
        response = finance_client.post(url, {"reason": "Erreur de montant"})
        assert response.status_code == 200
        assert response.json()["status"] == "cancelled"
        assert response.json()["cancellation_requested"] is False
        assert billing(finance_client, enrollment)["balances"]["collected"] == "0"
        receipt = finance_client.get(f"/api/v1/finance/receipts/{payment['receipt']}/").json()
        assert receipt["cancelled"] is True
        assert finance_client.post(url, {"reason": "Encore"}).status_code == 409

    def test_correction_is_linked(self, finance_client, confirmed_enrollment):
        enrollment = confirmed_enrollment()
        wrong = pay(finance_client, enrollment, 1000).json()
        finance_client.post(f"{PAYMENTS}{wrong['id']}/cancel/", {"reason": "Montant erroné"})
        response = pay(finance_client, enrollment, 10000, replaces=wrong["id"])
        assert response.status_code == 201
        assert response.json()["replaces"] == wrong["reference"]
        assert AuditLog.objects.filter(action="payment.correct").exists()

    def test_later_cancel_needs_admin_approval_by_another_person(
        self, staff, client_for, confirmed_enrollment
    ):
        finance, admin, both = staff("finance"), staff("admin"), staff("finance", "admin")
        enrollment = confirmed_enrollment()
        payment = pay(client_for(both), enrollment, 10000).json()
        Payment.objects.filter(pk=payment["id"]).update(
            recorded_at=timezone.now() - datetime.timedelta(days=2)
        )
        response = client_for(both).post(f"{PAYMENTS}{payment['id']}/cancel/", {"reason": "Chèque refusé"})
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "validated"
        assert body["cancellation_requested"] is True
        assert body["cancel_request"]["reason"] == "Chèque refusé"
        # La finance ne peut pas approuver ; l'auteur de la demande non plus.
        approve = f"{PAYMENTS}{payment['id']}/approve-cancel/"
        assert client_for(finance).post(approve, {"reason": "ok"}).status_code == 403
        assert client_for(both).post(approve, {"reason": "ok"}).status_code == 403
        response = client_for(admin).post(approve, {"reason": "Justificatif bancaire vu"})
        assert response.status_code == 200
        assert response.json()["status"] == "cancelled"
        assert response.json()["cancel_reason"] == "Chèque refusé"
        assert AuditLog.objects.filter(action="payment.cancel_approve").exists()

    def test_reject_cancel_request(self, staff, client_for, confirmed_enrollment):
        finance, admin = staff("finance"), staff("admin")
        payment = pay(client_for(finance), confirmed_enrollment(), 10000).json()
        Payment.objects.filter(pk=payment["id"]).update(
            recorded_at=timezone.now() - datetime.timedelta(days=2)
        )
        client_for(finance).post(f"{PAYMENTS}{payment['id']}/cancel/", {"reason": "Doute"})
        response = client_for(admin).post(
            f"{PAYMENTS}{payment['id']}/reject-cancel/", {"reason": "Paiement réel"}
        )
        assert response.status_code == 200
        assert response.json()["status"] == "validated"
        assert response.json()["cancel_request"] is None
        log = AuditLog.objects.get(action="payment.cancel_reject")
        assert log.before["request_reason"] == "Doute"
        no_request = client_for(admin).post(f"{PAYMENTS}{payment['id']}/reject-cancel/", {"reason": "x"})
        assert no_request.status_code == 409


class TestProof:
    def test_multipart_with_proof_and_download(
        self, finance_client, confirmed_enrollment, settings, tmp_path
    ):
        settings.PRIVATE_MEDIA_ROOT = tmp_path
        enrollment = confirmed_enrollment()
        m1 = enrollment.installments.get(rank=2)
        proof = SimpleUploadedFile("recu.pdf", b"%PDF-1.4 test", content_type="application/pdf")
        response = finance_client.post(
            PAYMENTS,
            {
                "enrollment": enrollment.pk,
                "amount": 7500,
                "paid_on": str(timezone.localdate()),
                "method": "wave",
                "external_reference": "WV-PROOF",
                "allocations": json.dumps([{"installment": m1.pk, "amount": 7500}]),
                "proof": proof,
            },
            format="multipart",
        )
        assert response.status_code == 201, response.json()
        assert response.json()["has_proof"] is True
        download = finance_client.get(f"{PAYMENTS}{response.json()['id']}/proof/")
        assert download.status_code == 200
        assert b"".join(download.streaming_content) == b"%PDF-1.4 test"

    def test_proof_content_must_match_extension(
        self, finance_client, confirmed_enrollment, settings, tmp_path
    ):
        settings.PRIVATE_MEDIA_ROOT = tmp_path
        fake = SimpleUploadedFile("recu.pdf", b"MZ executable", content_type="application/pdf")
        response = finance_client.post(
            PAYMENTS,
            {
                "enrollment": confirmed_enrollment().pk,
                "amount": 1000,
                "paid_on": str(timezone.localdate()),
                "method": "cash",
                "proof": fake,
            },
            format="multipart",
        )
        assert response.status_code == 400
        assert "proof" in response.json()


class TestPermissions:
    def test_access_by_function(self, staff, client_for, confirmed_enrollment, make_user):
        enrollment = confirmed_enrollment()
        pay(client_for(staff("finance")), enrollment, 1000)
        billing_url = f"/api/v1/finance/enrollments/{enrollment.pk}/billing/"
        admin = client_for(staff("admin"))
        assert admin.get(PAYMENTS).status_code == 200
        assert admin.get(billing_url).status_code == 200
        assert pay(admin, enrollment, 1000).status_code == 201
        for functions in (("pedagogy",), ()):
            client = client_for(staff(*functions))
            assert client.get(PAYMENTS).status_code == 403
            assert client.get(billing_url).status_code == 403
        student = client_for(enrollment.student.user)
        assert student.get(PAYMENTS).status_code == 403
        assert pay(student, enrollment, 1000).status_code == 403
        assert client_for(make_user(kind="trainer")).get(billing_url).status_code == 403

    def test_payment_methods(self, finance_client):
        codes = [m["code"] for m in finance_client.get("/api/v1/finance/payment-methods/").json()]
        assert codes == ["cash", "wave", "orange_money", "bank_transfer"]

    def test_journal_filters(self, finance_client, confirmed_enrollment):
        enrollment = confirmed_enrollment()
        pay(finance_client, enrollment, 1000)
        pay(finance_client, enrollment, 2000, method="wave", external_reference="WV-9")
        data = finance_client.get(PAYMENTS, {"method": "wave"}).json()
        assert [p["amount"] for p in data["results"]] == ["2000"]
        assert finance_client.get(PAYMENTS, {"search": "WV-9"}).json()["count"] == 1
        assert Receipt.objects.count() == 2
