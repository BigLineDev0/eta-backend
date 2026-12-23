"""Attestation et paiements (décision du 23/12/2026) : tout l'échéancier soldé, sans dérogation. Fictif."""

import datetime

import pytest
from django.utils import timezone

from apps.certificates.models import Certificate
from apps.finance.models import Installment

pytestmark = pytest.mark.django_db

REGISTRY = "/api/v1/certificates/"
ELIGIBILITY = "/api/v1/certificates/eligibility/"


def owe(enrollment, amount=7500, rank=1, due=datetime.date(2027, 3, 5)):
    return Installment.objects.create(
        enrollment=enrollment,
        kind="monthly",
        rank=rank,
        label=f"Mensualité {rank}",
        due_date=due,
        amount_due=amount,
    )


def pay(client, enrollment, amount):
    payload = {
        "enrollment": enrollment.pk,
        "amount": amount,
        "paid_on": str(timezone.localdate()),
        "method": "cash",
    }
    return client.post("/api/v1/finance/payments/", payload, format="json")


def issue(client, enrollment, **extra):
    return client.post(REGISTRY, {"enrollment": enrollment.pk, "confirm": True, **extra}, format="json")


def row_of(client, world):
    data = client.get(ELIGIBILITY, {"cohort": world.cohort.pk}).json()
    return {row["student"]["full_name"]: row for row in data["rows"]}["Awa Ndiaye"]


def test_unpaid_schedule_blocks_issue_even_with_waiver(eligible, client_for):
    owe(eligible.awa_enrollment)
    owe(eligible.awa_enrollment, rank=2, due=datetime.date(2027, 4, 5))  # pas encore échue : compte aussi
    for kind in ("achievement", "participation"):
        response = issue(
            client_for(eligible.manager), eligible.awa_enrollment, kind=kind, waiver_reason="Accord"
        )
        assert response.status_code == 409
        assert response.json()["code"] == "payment_outstanding"
        assert "15\u202f000 FCFA" in response.json()["detail"]
    assert not Certificate.objects.exists()


def test_eligibility_shows_payment_by_role(eligible, client_for):
    owe(eligible.awa_enrollment)
    manager = row_of(client_for(eligible.manager), eligible)
    assert manager["state"] == "payment_due"
    assert manager["can_issue"] is False
    assert manager["payment_settled"] is False and manager["payment_remaining"] == "7500"
    pedagogy = row_of(client_for(eligible.pedagogy), eligible)
    assert pedagogy["payment_settled"] is False and pedagogy["payment_remaining"] is None
    trainer = row_of(client_for(eligible.trainer), eligible)
    assert trainer["payment_settled"] is None and trainer["payment_remaining"] is None
    assert trainer["state"] == "eligible"


def test_paid_or_waived_schedule_allows_issue(eligible, client_for, staff):
    first = owe(eligible.awa_enrollment)
    owe(eligible.awa_enrollment, rank=2, amount=5000)
    assert (
        pay(client_for(staff("finance")), eligible.awa_enrollment, 5000).status_code == 201
    )  # imputé sur la 1re
    assert issue(client_for(eligible.manager), eligible.awa_enrollment).status_code == 409
    assert pay(client_for(staff("finance")), eligible.awa_enrollment, 2500).status_code == 201
    Installment.objects.filter(rank=2, enrollment=eligible.awa_enrollment).update(waived_at=timezone.now())
    assert first.enrollment_id == eligible.awa_enrollment.pk
    response = issue(client_for(eligible.manager), eligible.awa_enrollment)
    assert response.status_code == 201, response.json()
    assert Certificate.objects.get().criteria_snapshot["payment_settled"] is True


def test_pending_verification_payment_does_not_count(eligible, client_for, staff):
    from common.models import AcademySettings

    config = AcademySettings.load()
    config.payment_verification_required = True
    config.save()
    owe(eligible.awa_enrollment)
    assert pay(client_for(staff("finance")), eligible.awa_enrollment, 7500).status_code == 201
    assert issue(client_for(eligible.manager), eligible.awa_enrollment).status_code == 409


def test_learner_sees_own_remaining(eligible, client_for):
    owe(eligible.awa_enrollment)
    data = client_for(eligible.awa.user).get("/api/v1/me/certificate/").json()
    item = data[0] if isinstance(data, list) else data["results"][0]
    assert item["payment_settled"] is False and item["payment_remaining"] == "7500"


def test_issued_certificate_keeps_printed_name_after_rename(eligible, client_for):
    assert issue(client_for(eligible.pedagogy), eligible.awa_enrollment).status_code == 201
    response = client_for(eligible.awa.user).patch("/api/v1/auth/me/", {"last_name": "Diallo"}, format="json")
    assert response.status_code == 200
    assert Certificate.objects.get().holder_name == "Awa Ndiaye"
