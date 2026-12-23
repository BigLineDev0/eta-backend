"""Documents financiers : reçus en PDF (FIN-006) et export CSV des paiements (FIN-012). Données fictives."""

import io

import pytest
from django.utils import timezone
from pypdf import PdfReader

from apps.finance import services
from apps.finance.models import PaymentMethod

pytestmark = pytest.mark.django_db


def text_of(response) -> str:
    """Texte du PDF, espaces insécables ramenés à des espaces simples."""
    reader = PdfReader(io.BytesIO(response.content))
    return " ".join(page.extract_text() for page in reader.pages).replace("\xa0", " ")


@pytest.fixture
def paid(confirmed_enrollment):
    def _make(**extra):
        enrollment = confirmed_enrollment()
        payment = services.record_payment(
            actor=None,
            enrollment=enrollment,
            amount=10000,
            paid_on=timezone.localdate(),
            method=PaymentMethod.objects.get(code="cash"),
            **extra,
        )
        return enrollment, payment.receipt

    return _make


def test_finance_downloads_a_branded_receipt(client_for, staff, paid):
    enrollment, receipt = paid(note="Note interne confidentielle")
    response = client_for(staff("finance")).get(f"/api/v1/finance/receipts/{receipt.number}/pdf/")
    assert response.status_code == 200
    assert response["Content-Type"] == "application/pdf"
    assert response["Cache-Control"] == "private, no-store"
    assert f'filename="recu-{receipt.number}.pdf"' in response["Content-Disposition"]
    assert response.content.startswith(b"%PDF")
    text = text_of(response)
    assert "REÇU DE PAIEMENT" in text
    assert receipt.number in text
    assert enrollment.student.user.get_full_name() in text
    assert "10 000 FCFA" in text
    assert "Frais d'inscription" in text
    assert "Note interne" not in text
    assert "ANNULÉ" not in text


def test_cancelled_receipt_is_marked(client_for, staff, paid):
    _, receipt = paid()
    services.cancel_payment(actor=staff("finance"), payment=receipt.payment, reason="Erreur de saisie")
    response = client_for(staff("admin")).get(f"/api/v1/finance/receipts/{receipt.number}/pdf/")
    assert response.status_code == 200
    assert "ANNULÉ" in text_of(response)


def test_student_downloads_only_his_receipt(client_for, paid):
    mine, receipt = paid()
    _, other = paid()
    student = client_for(mine.student.user)
    assert student.get(f"/api/v1/me/receipts/{receipt.number}/pdf/").status_code == 200
    assert student.get(f"/api/v1/me/receipts/{other.number}/pdf/").status_code == 404
    assert student.get(f"/api/v1/finance/receipts/{receipt.number}/pdf/").status_code == 403


@pytest.mark.parametrize("functions", [("pedagogy",), ()])
def test_staff_without_finance_access_is_refused(client_for, staff, paid, functions):
    _, receipt = paid()
    response = client_for(staff(*functions)).get(f"/api/v1/finance/receipts/{receipt.number}/pdf/")
    assert response.status_code == 403


def test_markup_in_names_is_escaped(client_for, staff, paid):
    enrollment, receipt = paid()
    user = enrollment.student.user
    user.last_name = "Diop & <b>Fils</b>"
    user.save(update_fields=["last_name"])
    response = client_for(staff("finance")).get(f"/api/v1/finance/receipts/{receipt.number}/pdf/")
    assert response.status_code == 200
    assert "Diop & <b>Fils</b>" in text_of(response)


# --- Export CSV (FIN-012) ---


def test_finance_exports_payments_as_csv(client_for, staff, paid):
    from common.models import AuditLog

    enrollment, receipt = paid(external_reference="=HYPERLIEN(1)")
    response = client_for(staff("finance")).get("/api/v1/finance/export/", {"status": "validated"})
    assert response.status_code == 200
    assert response["Content-Type"].startswith("text/csv")
    content = response.content.decode("utf-8")
    assert content.startswith("﻿Référence;Date du paiement;Apprenant")
    line = content.splitlines()[1].split(";")
    assert line[2] == enrollment.student.user.get_full_name()
    assert line[6] == "10000"
    assert line[8] == "'=HYPERLIEN(1)"  # formule neutralisée
    assert line[10] == receipt.number
    log = AuditLog.objects.get(action="finance.export")
    assert log.after["rows"] == 1 and log.after["filters"] == {"status": "validated"}


def rows_of(response):
    return [line.split(";") for line in response.content.decode("utf-8-sig").splitlines()]


def test_installments_export_shows_balances_of_the_day(client_for, staff, paid):
    enrollment, _ = paid()
    client = client_for(staff("finance"))
    response = client.get("/api/v1/finance/export/installments/", {"enrollment": enrollment.pk})
    assert response.status_code == 200
    assert 'filename="echeanciers-' in response["Content-Disposition"]
    header, *lines = rows_of(response)
    assert len(lines) == enrollment.installments.count()
    first = dict(zip(header, lines[0], strict=True))
    assert first["Apprenant"] == enrollment.student.user.get_full_name()
    assert (first["Réglé (FCFA)"], first["Reste dû (FCFA)"], first["Statut"]) == ("10000", "0", "Réglée")
    other = client.get("/api/v1/finance/export/installments/", {"enrollment": 999999})
    assert len(rows_of(other)) == 1


def test_refunds_export(client_for, staff, paid):
    from common.models import AuditLog

    _, receipt = paid()
    services.request_refund(
        actor=staff("finance"),
        payment=receipt.payment,
        amount=4000,
        method=PaymentMethod.objects.get(code="cash"),
        reason="=Départ; avant le début",
    )
    response = client_for(staff("finance")).get("/api/v1/finance/export/refunds/")
    assert response.status_code == 200
    assert "4000" in response.content.decode() and "'=Départ" in response.content.decode()
    assert AuditLog.objects.get(action="finance.export").after["document"] == "remboursements"


@pytest.mark.parametrize("path", ["", "installments/", "refunds/"])
@pytest.mark.parametrize("functions", [("pedagogy",), ()])
def test_export_is_reserved_to_finance_and_admin(client_for, staff, functions, path):
    assert client_for(staff(*functions)).get(f"/api/v1/finance/export/{path}").status_code == 403
