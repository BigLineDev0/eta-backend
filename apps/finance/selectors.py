"""Calculs financiers en lecture (REGLES_METIER §5.2, §5.5, §10) : rien n'est stocké.

Montant réglé d'une échéance = imputations des paiements **validés** − parts des remboursements
**approuvés**. Les imputations d'un paiement à vérifier « réservent » seulement le reste dû, pour
qu'un second paiement ne puisse pas solder la même échéance avant la vérification.
"""

import datetime
from decimal import Decimal

from django.db.models import DecimalField, F, OuterRef, Q, Subquery, Sum, Value
from django.db.models.functions import Coalesce
from django.utils import timezone

from common.models import AcademySettings
from common.scopes import enrollment_scope

from .choices import InstallmentStatus, PaymentStatus, RefundStatus
from .models import Installment, Payment, PaymentAllocation, Refund, RefundAllocation

ZERO = Decimal(0)
AMOUNT = DecimalField(max_digits=14, decimal_places=0)


def _installment_sum(model, **filters):
    rows = (
        model.objects.filter(installment=OuterRef("pk"), **filters)
        .values("installment")
        .annotate(total=Sum("amount"))
        .values("total")
    )
    return Coalesce(Subquery(rows, output_field=AMOUNT), Value(ZERO), output_field=AMOUNT)


def with_amounts(queryset):
    """Ajoute `paid_amount` (net) et `pending_amount` (paiements à vérifier) à chaque échéance."""
    return queryset.annotate(
        validated_amount=_installment_sum(PaymentAllocation, payment__status=PaymentStatus.VALIDATED),
        refunded_amount=_installment_sum(RefundAllocation, refund__status=RefundStatus.APPROVED),
        pending_amount=_installment_sum(
            PaymentAllocation, payment__status=PaymentStatus.PENDING_VERIFICATION
        ),
    ).annotate(paid_amount=F("validated_amount") - F("refunded_amount"))


def outstanding_by_enrollment(enrollment_ids) -> dict[int, Decimal]:
    """Reste à payer de tout l'échéancier, par inscription (décision du 23/12/2026, attestation).

    Toutes les échéances non remises comptent, échues ou non ; seuls les paiements validés (nets des
    remboursements approuvés) les soldent : un paiement à vérifier ne compte pas encore.
    """
    outstanding = dict.fromkeys(enrollment_ids, ZERO)
    rows = with_amounts(Installment.objects.filter(enrollment_id__in=enrollment_ids, waived_at__isnull=True))
    for item in rows.only("pk", "enrollment_id", "amount_due"):
        outstanding[item.enrollment_id] += max(ZERO, item.amount_due - item.paid_amount)
    return outstanding


def installment_status(installment, today, due_soon_days) -> str:
    """§5.2. Une échéance en retard et partiellement réglée reste `overdue` (reste dû > 0)."""
    if installment.waived_at:
        return InstallmentStatus.WAIVED
    if installment.paid_amount >= installment.amount_due:
        return InstallmentStatus.PAID
    if installment.due_date < today:
        return InstallmentStatus.OVERDUE
    if installment.paid_amount > 0:
        return InstallmentStatus.PARTIAL
    if (installment.due_date - today).days <= due_soon_days:
        return InstallmentStatus.DUE_SOON
    return InstallmentStatus.UPCOMING


def describe(installments, today=None):
    """Complète des échéances issues de `with_amounts` : reste dû, statut, jours de retard."""
    today = today or timezone.localdate()
    due_soon_days = AcademySettings.load().due_soon_days
    for item in installments:
        item.remaining = ZERO if item.waived_at else max(item.amount_due - item.paid_amount, ZERO)
        item.status = installment_status(item, today, due_soon_days)
        item.days_late = (today - item.due_date).days if item.status == InstallmentStatus.OVERDUE else 0
    return installments


def enrollment_installments(enrollment, today=None):
    return describe(list(with_amounts(enrollment.installments.all()).order_by("rank")), today)


def balances(enrollment, installments, today=None) -> dict:
    """Soldes d'une inscription (§5.5), recalculés à chaque appel."""
    today = today or timezone.localdate()
    active = [item for item in installments if not item.waived_at]
    validated = enrollment.payments.filter(status=PaymentStatus.VALIDATED).aggregate(t=Sum("amount"))["t"]
    refunded = Refund.objects.filter(payment__enrollment=enrollment, status=RefundStatus.APPROVED).aggregate(
        t=Sum("amount")
    )["t"]
    pending = enrollment.payments.filter(status=PaymentStatus.PENDING_VERIFICATION).aggregate(
        t=Sum("amount")
    )["t"]
    overdue = [item for item in active if item.status == InstallmentStatus.OVERDUE]
    total = sum((item.amount_due for item in active), ZERO)
    return {
        "expected_to_date": sum((item.amount_due for item in active if item.due_date <= today), ZERO),
        "total_planned": total,
        "collected": (validated or ZERO) - (refunded or ZERO),
        "remaining": sum((item.remaining for item in active), ZERO),
        "overdue_amount": sum((item.remaining for item in overdue), ZERO),
        "overdue_count": len(overdue),
        "pending_verification": pending or ZERO,
    }


def overdue_installments(today=None):
    """Échéances non remises, échues et non soldées (FIN-008)."""
    today = today or timezone.localdate()
    return (
        with_amounts(Installment.objects.filter(waived_at__isnull=True, due_date__lt=today))
        .filter(amount_due__gt=F("paid_amount"))
        .select_related("enrollment__student__user", "enrollment__session__course", "enrollment__cohort")
        .order_by("due_date", "enrollment_id", "rank")
    )


def summary(*, start: datetime.date | None, end: datetime.date, course=None, session=None, cohort=None):
    """Synthèse FIN-009 (§10). Période = dates d'échéance pour l'attendu, dates de réception pour
    l'encaissé. Une valeur non calculable vaut `None` (jamais 0 inventé)."""
    scope = {"course": course, "session": session, "cohort": cohort}
    installments = with_amounts(
        Installment.objects.filter(enrollment_scope("enrollment__", **scope), waived_at__isnull=True)
    )
    period = Q(due_date__lte=end) & (Q(due_date__gte=start) if start else Q())
    due = installments.filter(period).aggregate(expected=Sum("amount_due"), settled=Sum("paid_amount"))
    totals = installments.aggregate(planned=Sum("amount_due"), paid=Sum("paid_amount"))
    today = timezone.localdate()
    overdue = overdue_installments(today).filter(enrollment_scope("enrollment__", **scope))
    overdue_rows = list(overdue.values_list("enrollment_id", "amount_due", "paid_amount"))

    payments = Payment.objects.filter(enrollment_scope("enrollment__", **scope), paid_on__lte=end)
    refunds = Refund.objects.filter(
        enrollment_scope("payment__enrollment__", **scope),
        status=RefundStatus.APPROVED,
        decided_at__date__lte=end,
    )
    if start:
        payments = payments.filter(paid_on__gte=start)
        refunds = refunds.filter(decided_at__date__gte=start)
    received = payments.filter(status=PaymentStatus.VALIDATED).aggregate(t=Sum("amount"))["t"] or ZERO
    refunded = refunds.aggregate(t=Sum("amount"))["t"] or ZERO
    pending = payments.filter(status=PaymentStatus.PENDING_VERIFICATION).aggregate(t=Sum("amount"))["t"]

    expected = due["expected"] or ZERO
    settled = min(due["settled"] or ZERO, expected)
    return {
        "period": {"from": start, "to": end},
        "scope": {key: getattr(value, "pk", value) for key, value in scope.items()},
        "expected": expected,
        "collected": received - refunded,
        "refunded": refunded,
        "pending_verification": pending or ZERO,
        "total_planned": totals["planned"] or ZERO,
        "remaining": (totals["planned"] or ZERO) - (totals["paid"] or ZERO),
        "overdue": {
            "as_of": today,
            "amount": sum((amount - paid for _, amount, paid in overdue_rows), ZERO),
            "installments": len(overdue_rows),
            "enrollments": len({row[0] for row in overdue_rows}),
        },
        "recovery_rate": round(float(settled / expected), 4) if expected else None,
    }
