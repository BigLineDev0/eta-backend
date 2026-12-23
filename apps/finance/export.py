"""Exports CSV des finances (FIN-012, PIL-004), pour un tableur : paiements, échéanciers, remboursements.

Format commun (`common.csv_export`) ; montants entiers en FCFA. Chaque export est journalisé
(`finance.export`) : il sort des données nominatives de la plateforme.
"""

from common.csv_export import csv_response as common_csv_response
from common.csv_export import day as _day

from .choices import InstallmentStatus

ENROLLMENT_COLUMNS = ["Apprenant", "Dossier", "Formation", "Session"]
PAYMENT_COLUMNS = [
    "Référence", "Date du paiement", *ENROLLMENT_COLUMNS, "Montant (FCFA)", "Moyen",
    "Référence de l'opération", "Statut", "Reçu", "Saisi par", "Saisi le",
]  # fmt: skip
INSTALLMENT_COLUMNS = [
    *ENROLLMENT_COLUMNS, "Échéance", "Date d'échéance", "Montant dû (FCFA)", "Réglé (FCFA)",
    "À vérifier (FCFA)", "Reste dû (FCFA)", "Statut", "Jours de retard",
]  # fmt: skip
REFUND_COLUMNS = [
    "Demandé le", *ENROLLMENT_COLUMNS, "Paiement", "Montant (FCFA)", "Moyen", "Référence de l'opération",
    "Statut", "Motif", "Demandé par", "Décidé par", "Décidé le", "Remboursé le",
]  # fmt: skip


def _name(user) -> str:
    return user.get_full_name() if user is not None else ""


def _enrollment_cells(enrollment) -> list:
    return [
        enrollment.student.user.get_full_name(),
        enrollment.student.reference,
        enrollment.session.course.title,
        enrollment.session.label,
    ]


def payment_rows(payments):
    for payment in payments:
        receipt = getattr(payment, "receipt", None)
        yield [
            payment.reference,
            _day(payment.paid_on),
            *_enrollment_cells(payment.enrollment),
            int(payment.amount),
            payment.method.label,
            payment.external_reference,
            payment.get_status_display(),
            receipt.number if receipt else "",
            _name(payment.recorded_by),
            _day(payment.recorded_at),
        ]


def installment_rows(installments):
    """`installments` : échéances complétées par `selectors.describe` (statut et reste dû calculés)."""
    for item in installments:
        yield [
            *_enrollment_cells(item.enrollment),
            item.label,
            _day(item.due_date),
            int(item.amount_due),
            int(item.paid_amount),
            int(item.pending_amount),
            int(item.remaining),
            InstallmentStatus(item.status).label,
            item.days_late or "",
        ]


def refund_rows(refunds):
    for refund in refunds:
        yield [
            _day(refund.requested_at),
            *_enrollment_cells(refund.payment.enrollment),
            refund.payment.reference,
            int(refund.amount),
            refund.method.label,
            refund.external_reference,
            refund.get_status_display(),
            refund.reason,
            _name(refund.requested_by),
            _name(refund.decided_by),
            _day(refund.decided_at),
            _day(refund.refunded_on),
        ]


def csv_response(*, request, kind, columns, rows):
    return common_csv_response(
        request=request, kind=kind, columns=columns, rows=rows, action="finance.export"
    )
