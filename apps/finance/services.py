"""Échéancier d'une inscription (REGLES_METIER §5.1, FIN-001).

Généré une seule fois, à la confirmation, à partir des conditions **figées** dans l'inscription :
aucun montant n'est lu ailleurs ni écrit dans le code.
"""

import calendar
import datetime
from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.utils import timezone

from common.audit import record_audit
from common.choices import ContactChannel, EmailKind
from common.exceptions import Conflict
from common.mail import after_commit, send_batch
from common.models import AcademySettings
from common.sequences import next_reference
from common.transitions import require_status

from .choices import InstallmentKind, PaymentStatus, RefundStatus, ReminderKind
from .models import (
    Installment,
    Payment,
    PaymentAllocation,
    PaymentReminder,
    Receipt,
    Refund,
    RefundAllocation,
)
from .selectors import ZERO, describe, with_amounts


def add_months(start: datetime.date, months: int) -> datetime.date:
    """Même jour, `months` mois plus tard ; dernier jour du mois si ce jour n'existe pas."""
    month_index = start.month - 1 + months
    year, month = start.year + month_index // 12, month_index % 12 + 1
    return datetime.date(year, month, min(start.day, calendar.monthrange(year, month)[1]))


def registration_due_date(enrollment) -> datetime.date:
    """`before_start` : veille du démarrage de la session ; sinon : date de confirmation."""
    if enrollment.registration_fee_due == "before_start":
        return enrollment.session.start_date - datetime.timedelta(days=1)
    return timezone.localdate(enrollment.confirmed_at)


def _apply_discount(monthly: list[int], discount: int) -> list[int]:
    """Réduction imputée sur la ou les dernières mensualités [défaut Q5]."""
    if discount > sum(monthly):
        raise ValidationError({"discount_amount": "La réduction dépasse le total des mensualités."})
    amounts = list(monthly)
    for index in range(len(amounts) - 1, -1, -1):
        taken = min(amounts[index], discount)
        amounts[index] -= taken
        discount -= taken
        if not discount:
            break
    return amounts


@transaction.atomic
def generate_schedule(enrollment) -> list[Installment]:
    if enrollment.installments.exists():
        raise Conflict("L'échéancier de cette inscription existe déjà.", code="schedule_exists")
    fee_date = registration_due_date(enrollment)
    rows = []
    if enrollment.registration_fee:
        rows.append(
            (InstallmentKind.REGISTRATION, "Frais d'inscription", fee_date, int(enrollment.registration_fee))
        )
    # Autres frais : même échéance que les frais d'inscription [défaut, à confirmer].
    for fee in enrollment.other_fees or []:
        if fee["amount"] > 0:
            rows.append((InstallmentKind.OTHER, fee["label"][:120], fee_date, int(fee["amount"])))
    count = enrollment.installments_count or 0
    if count and enrollment.monthly_fee:
        amounts = _apply_discount([int(enrollment.monthly_fee)] * count, int(enrollment.discount_amount or 0))
        for index, amount in enumerate(amounts):
            if amount > 0:
                due = add_months(enrollment.first_installment_date, index)
                rows.append((InstallmentKind.MONTHLY, f"Mensualité {index + 1}", due, amount))
    return Installment.objects.bulk_create(
        Installment(enrollment=enrollment, kind=kind, rank=rank, label=label, due_date=due, amount_due=amount)
        for rank, (kind, label, due, amount) in enumerate(rows, start=1)
    )


# =====================================================================================
# Paiements, imputations, reçus, annulations, remboursements, relances (lot 5)
# =====================================================================================


def _require_reason(reason, message="Motif obligatoire pour cette opération."):
    reason = (reason or "").strip()
    if not reason:
        raise ValidationError({"reason": message})
    return reason


def _fcfa(value) -> str:
    return f"{int(value):,} FCFA".replace(",", " ")


def _lock(enrollment):
    """Verrou de l'inscription : deux saisies simultanées ne peuvent pas imputer le même reste dû."""
    return type(enrollment).objects.select_for_update().get(pk=enrollment.pk)


def _installments_for_allocation(enrollment):
    """Échéances non remises, avec le montant encore imputable (`available`)."""
    items = describe(list(with_amounts(enrollment.installments.filter(waived_at__isnull=True))))
    for item in items:
        item.available = max(item.amount_due - item.paid_amount - item.pending_amount, ZERO)
    return sorted(items, key=lambda item: (item.due_date, item.rank))


def plan_allocation(enrollment, amount, allocations=None):
    """Imputation proposée ou demandée (REGLES_METIER §5.3) : liste de `(échéance, montant)`.

    - par défaut, sur l'échéance non soldée la plus ancienne, puis les suivantes (avances admises) ;
    - le montant ne peut pas dépasser le reste dû de l'inscription ;
    - si les paiements partiels ne sont pas acceptés, chaque échéance touchée doit être soldée.
    """
    amount = Decimal(amount)
    if amount <= 0:
        raise ValidationError({"amount": "Le montant doit être strictement positif."})
    items = _installments_for_allocation(enrollment)
    if not items:
        raise Conflict("Aucune échéance n'est due pour cette inscription.", code="no_schedule")
    total_available = sum((item.available for item in items), ZERO)
    if amount > total_available:
        raise ValidationError(
            {"amount": f"Le montant dépasse le reste dû de l'inscription ({_fcfa(total_available)})."}
        )
    if allocations:
        by_id = {item.pk: item for item in items}
        plan, seen = [], set()
        for row in allocations:
            item = by_id.get(row["installment"].pk)
            if item is None:
                raise ValidationError(
                    {"allocations": "Échéance inconnue, remise ou d'une autre inscription."}
                )
            if item.pk in seen:
                raise ValidationError({"allocations": "Une échéance apparaît deux fois."})
            seen.add(item.pk)
            if row["amount"] > item.available:
                raise ValidationError(
                    {"allocations": f"{item.label} : au plus {_fcfa(item.available)} imputables."}
                )
            plan.append((item, Decimal(row["amount"])))
        if sum((part for _, part in plan), ZERO) != amount:
            raise ValidationError({"allocations": "La répartition doit être égale au montant du paiement."})
    else:
        plan, left = [], amount
        for item in items:
            if not left:
                break
            part = min(item.available, left)
            if part > 0:
                plan.append((item, part))
                left -= part
    if enrollment.partial_payment_allowed is False:
        for item, part in plan:
            if part != item.available:
                raise ValidationError(
                    {
                        "amount": "Paiements partiels non acceptés pour cette inscription : le montant "
                        "doit solder exactement une ou plusieurs échéances "
                        f"({item.label} : {_fcfa(item.available)})."
                    }
                )
    return plan


def _check_reference(method, external_reference, exclude=None):
    if method.requires_reference and not external_reference:
        raise ValidationError(
            {"external_reference": f"Référence de transaction obligatoire pour « {method.label} »."}
        )
    if not external_reference:
        return
    duplicates = Payment.objects.filter(method=method, external_reference=external_reference).exclude(
        status=PaymentStatus.CANCELLED
    )
    if exclude is not None:
        duplicates = duplicates.exclude(pk=exclude.pk)
    existing = duplicates.first()
    if existing:
        raise Conflict(
            f"La référence « {external_reference} » ({method.label}) est déjà enregistrée "
            f"pour le paiement {existing.reference}.",
            code="duplicate_reference",
        )


def _issue_receipt(payment, actor):
    receipt = Receipt.objects.create(
        number=next_reference("REC", "receipt", width=5), payment=payment, issued_by=_author(actor)
    )
    if AcademySettings.load().email_receipts:
        # Après validation de la transaction, dans un fil séparé : l'encaissement n'attend pas l'e-mail.
        after_commit(lambda: _send_receipt_by_id(receipt.pk), background=True)
    return receipt


def _send_receipt_by_id(receipt_id):
    from . import emails

    receipt = Receipt.objects.select_related(
        "payment__method", "payment__enrollment__student__user", "payment__enrollment__session__course"
    ).get(pk=receipt_id)
    return emails.send_receipt(receipt)


def email_receipt(*, actor, receipt, request=None) -> str:
    """Envoi (ou nouvel envoi) du reçu à l'apprenant, à l'adresse de son compte. Renvoie le résultat."""
    from . import emails

    if receipt.payment.status == PaymentStatus.CANCELLED:
        raise Conflict("Ce paiement est annulé : son reçu n'est plus envoyé.", code="payment_cancelled")
    if not receipt.payment.enrollment.student.user.email:
        raise Conflict("L'apprenant n'a pas d'adresse e-mail.", code="no_email")
    delivery = emails.send_receipt(receipt)
    record_audit(
        actor=actor, action="receipt.email", target=receipt, after={"delivery": delivery}, request=request
    )
    return delivery


def _author(actor):
    return actor if getattr(actor, "is_authenticated", False) else None


def _allocation_summary(plan):
    return [{"installment": item.pk, "label": item.label, "amount": int(part)} for item, part in plan]


@transaction.atomic
def record_payment(
    *,
    actor,
    enrollment,
    amount,
    paid_on,
    method,
    external_reference="",
    allocations=None,
    note="",
    proof=None,
    replaces=None,
    request=None,
):
    """Saisie d'un paiement (FIN-003). Ne change jamais le statut de la demande ni de l'inscription."""
    enrollment = _lock(enrollment)
    if not method.is_active:
        raise ValidationError({"method": "Ce moyen de paiement n'est plus proposé."})
    if paid_on > timezone.localdate():
        raise ValidationError({"paid_on": "La date de réception ne peut pas être dans le futur."})
    external_reference = (external_reference or "").strip()
    _check_reference(method, external_reference)
    if replaces is not None and (
        replaces.enrollment_id != enrollment.pk or replaces.status != PaymentStatus.CANCELLED
    ):
        raise ValidationError(
            {"replaces": "Seul un paiement annulé de la même inscription peut être corrigé."}
        )
    plan = plan_allocation(enrollment, amount, allocations)
    verification = AcademySettings.load().payment_verification_required
    payment = Payment(
        reference=next_reference("PAY", "payment", width=5),
        enrollment=enrollment,
        amount=amount,
        paid_on=paid_on,
        method=method,
        external_reference=external_reference,
        note=(note or "").strip(),
        replaces=replaces,
        status=PaymentStatus.PENDING_VERIFICATION if verification else PaymentStatus.VALIDATED,
        recorded_by=_author(actor),
    )
    if proof:
        payment.proof = proof
    try:
        with transaction.atomic():
            payment.save()
    except IntegrityError as exc:  # course entre deux saisies de la même référence
        raise Conflict(
            "Cette référence de transaction est déjà enregistrée.", code="duplicate_reference"
        ) from exc
    PaymentAllocation.objects.bulk_create(
        PaymentAllocation(payment=payment, installment=item, amount=part) for item, part in plan
    )
    if payment.status == PaymentStatus.VALIDATED:
        _issue_receipt(payment, actor)
    record_audit(
        actor=actor,
        action="payment.create",
        target=payment,
        after={
            "enrollment": enrollment.pk,
            "amount": int(payment.amount),
            "method": method.code,
            "status": payment.status,
            "allocations": _allocation_summary(plan),
            "replaces": replaces.reference if replaces else None,
        },
        request=request,
    )
    if replaces is not None:
        record_audit(
            actor=actor,
            action="payment.correct",
            target=replaces,
            after={"corrected_by": payment.reference},
            reason=replaces.cancel_reason,
            request=request,
        )
    return payment


@transaction.atomic
def verify_payment(*, actor, payment, reason, request=None):
    """Validation par une **autre** personne des finances (double vérification activée)."""
    reason = _require_reason(reason, "Commentaire de vérification obligatoire.")
    payment = Payment.objects.select_for_update().get(pk=payment.pk)
    require_status(payment, {PaymentStatus.PENDING_VERIFICATION}, action="valider")
    if payment.recorded_by_id == getattr(actor, "pk", None):
        raise PermissionDenied(
            "La vérification doit être faite par une autre personne que l'auteur de la saisie."
        )
    enrollment = _lock(payment.enrollment)
    allocations = list(payment.allocations.select_related("installment"))
    paid = {
        item.pk: item
        for item in with_amounts(
            enrollment.installments.filter(pk__in=[allocation.installment_id for allocation in allocations])
        )
    }
    for allocation in allocations:
        item = paid[allocation.installment_id]
        if item.waived_at or item.paid_amount + allocation.amount > item.amount_due:
            raise Conflict(
                f"L'imputation sur « {item.label} » n'est plus possible (échéance modifiée, remise ou soldée "
                "depuis la saisie). Annulez ce paiement puis saisissez-le à nouveau.",
                code="allocation_outdated",
            )
    payment.status = PaymentStatus.VALIDATED
    payment.verified_by, payment.verified_at = _author(actor), timezone.now()
    payment.verification_comment = reason
    payment.save(update_fields=["status", "verified_by", "verified_at", "verification_comment", "updated_at"])
    receipt = _issue_receipt(payment, actor)
    record_audit(
        actor=actor,
        action="payment.validate",
        target=payment,
        before={"status": PaymentStatus.PENDING_VERIFICATION},
        after={"status": PaymentStatus.VALIDATED, "receipt": receipt.number},
        reason=reason,
        request=request,
    )
    return payment


def _has_open_refunds(payment):
    return payment.refunds.exclude(status=RefundStatus.REJECTED).exists()


def _apply_cancel(payment, *, actor, reason):
    before = payment.status
    payment.status = PaymentStatus.CANCELLED
    payment.cancelled_by, payment.cancelled_at, payment.cancel_reason = _author(actor), timezone.now(), reason
    payment.save(update_fields=["status", "cancelled_by", "cancelled_at", "cancel_reason", "updated_at"])
    return before


CANCELLABLE_PAYMENT_STATUSES = {PaymentStatus.PENDING_VERIFICATION, PaymentStatus.VALIDATED}


@transaction.atomic
def cancel_payment(*, actor, payment, reason, request=None):
    """Annulation (FIN-007, défaut Q7) : directe le jour de la saisie ; ensuite, demande soumise à
    l'approbation de la fonction admin. Renvoie `(paiement, demande_seulement)`."""
    reason = _require_reason(reason, "Motif obligatoire pour annuler un paiement.")
    payment = Payment.objects.select_for_update().get(pk=payment.pk)
    require_status(payment, CANCELLABLE_PAYMENT_STATUSES, action="annuler")
    if payment.cancel_requested_at:
        raise Conflict("Une demande d'annulation est déjà en attente.", code="cancel_already_requested")
    if _has_open_refunds(payment):
        raise Conflict(
            "Ce paiement fait l'objet d'un remboursement : il ne peut plus être annulé.",
            code="payment_has_refunds",
        )
    if timezone.localdate(payment.recorded_at) == timezone.localdate():
        before = _apply_cancel(payment, actor=actor, reason=reason)
        record_audit(
            actor=actor,
            action="payment.cancel",
            target=payment,
            before={"status": before},
            after={"status": PaymentStatus.CANCELLED},
            reason=reason,
            request=request,
        )
        return payment, False
    payment.cancel_requested_by, payment.cancel_requested_at = _author(actor), timezone.now()
    payment.cancel_request_reason = reason
    payment.save(
        update_fields=["cancel_requested_by", "cancel_requested_at", "cancel_request_reason", "updated_at"]
    )
    record_audit(actor=actor, action="payment.cancel_request", target=payment, reason=reason, request=request)
    return payment, True


def _pending_cancel_request(payment, actor):
    payment = Payment.objects.select_for_update().get(pk=payment.pk)
    if not payment.cancel_requested_at or payment.status == PaymentStatus.CANCELLED:
        raise Conflict("Aucune demande d'annulation en attente pour ce paiement.", code="no_cancel_request")
    if payment.cancel_requested_by_id == getattr(actor, "pk", None):
        raise PermissionDenied("La demande doit être approuvée par une autre personne que son auteur.")
    return payment


@transaction.atomic
def approve_cancellation(*, actor, payment, reason, request=None):
    reason = _require_reason(reason)
    payment = _pending_cancel_request(payment, actor)
    before = _apply_cancel(payment, actor=actor, reason=payment.cancel_request_reason)
    record_audit(
        actor=actor,
        action="payment.cancel_approve",
        target=payment,
        before={"status": before},
        after={"status": PaymentStatus.CANCELLED, "requested_by": payment.cancel_requested_by_id},
        reason=reason,
        request=request,
    )
    return payment


@transaction.atomic
def reject_cancellation(*, actor, payment, reason, request=None):
    """La demande refusée reste dans le journal ; le paiement peut faire l'objet d'une nouvelle demande."""
    reason = _require_reason(reason)
    payment = _pending_cancel_request(payment, actor)
    record_audit(
        actor=actor,
        action="payment.cancel_reject",
        target=payment,
        before={
            "requested_by": payment.cancel_requested_by_id,
            "requested_at": payment.cancel_requested_at.isoformat(),
            "request_reason": payment.cancel_request_reason,
        },
        reason=reason,
        request=request,
    )
    payment.cancel_requested_by, payment.cancel_requested_at, payment.cancel_request_reason = None, None, ""
    payment.save(
        update_fields=["cancel_requested_by", "cancel_requested_at", "cancel_request_reason", "updated_at"]
    )
    return payment


# --- Remboursements ---


def refundable_amount(payment):
    taken = payment.refunds.exclude(status=RefundStatus.REJECTED).aggregate(t=Sum("amount"))["t"] or ZERO
    return payment.amount - taken


@transaction.atomic
def request_refund(
    *, actor, payment, amount, method, reason, external_reference="", refunded_on=None, request=None
):
    reason = _require_reason(reason, "Motif obligatoire pour un remboursement.")
    payment = Payment.objects.select_for_update().get(pk=payment.pk)
    if payment.status != PaymentStatus.VALIDATED or payment.cancel_requested_at:
        raise Conflict(
            "Seul un paiement validé, sans demande d'annulation, peut être remboursé.",
            code="invalid_transition",
        )
    available = refundable_amount(payment)
    if amount <= 0 or amount > available:
        raise ValidationError({"amount": f"Montant remboursable : au plus {_fcfa(available)}."})
    refund = Refund.objects.create(
        payment=payment,
        amount=amount,
        method=method,
        external_reference=(external_reference or "").strip(),
        refunded_on=refunded_on,
        reason=reason,
        requested_by=_author(actor),
    )
    record_audit(
        actor=actor,
        action="refund.request",
        target=refund,
        after={"payment": payment.reference, "amount": int(amount), "method": method.code},
        reason=reason,
        request=request,
    )
    return refund


def _pending_refund(refund, actor):
    refund = Refund.objects.select_for_update().select_related("payment").get(pk=refund.pk)
    require_status(refund, {RefundStatus.REQUESTED}, action="décider")
    if refund.requested_by_id == getattr(actor, "pk", None):
        raise PermissionDenied("La demande doit être décidée par une autre personne que son auteur.")
    return refund


@transaction.atomic
def approve_refund(*, actor, refund, reason, refunded_on=None, external_reference="", request=None):
    """Le montant est retiré des imputations du paiement, en commençant par la dernière échéance
    [défaut, règles de calcul à valider — CDC §19]."""
    reason = _require_reason(reason)
    refund = _pending_refund(refund, actor)
    left = refund.amount
    already = {
        row["installment"]: row["total"]
        for row in RefundAllocation.objects.filter(
            refund__payment=refund.payment, refund__status=RefundStatus.APPROVED
        )
        .values("installment")
        .annotate(total=Sum("amount"))
    }
    rows = []
    for allocation in refund.payment.allocations.select_related("installment").order_by("-installment__rank"):
        part = min(allocation.amount - already.get(allocation.installment_id, ZERO), left)
        if part > 0:
            rows.append(RefundAllocation(refund=refund, installment=allocation.installment, amount=part))
            left -= part
        if not left:
            break
    RefundAllocation.objects.bulk_create(rows)
    refund.status = RefundStatus.APPROVED
    refund.decided_by, refund.decided_at, refund.decision_reason = _author(actor), timezone.now(), reason
    if refunded_on:
        refund.refunded_on = refunded_on
    if external_reference:
        refund.external_reference = external_reference.strip()
    refund.save()
    record_audit(
        actor=actor,
        action="refund.approve",
        target=refund,
        before={"status": RefundStatus.REQUESTED},
        after={
            "status": RefundStatus.APPROVED,
            "installments": [{"installment": row.installment_id, "amount": int(row.amount)} for row in rows],
        },
        reason=reason,
        request=request,
    )
    return refund


@transaction.atomic
def reject_refund(*, actor, refund, reason, request=None):
    reason = _require_reason(reason)
    refund = _pending_refund(refund, actor)
    refund.status = RefundStatus.REJECTED
    refund.decided_by, refund.decided_at, refund.decision_reason = _author(actor), timezone.now(), reason
    refund.save()
    record_audit(
        actor=actor,
        action="refund.reject",
        target=refund,
        before={"status": RefundStatus.REQUESTED},
        after={"status": RefundStatus.REJECTED},
        reason=reason,
        request=request,
    )
    return refund


# --- Échéances : report, modification, remise, réduction ---


def _reserved(installment):
    item = with_amounts(Installment.objects.filter(pk=installment.pk)).get()
    return item.paid_amount + item.pending_amount


@transaction.atomic
def update_installment(*, actor, installment, reason, due_date=None, amount_due=None, request=None):
    reason = _require_reason(reason, "Motif obligatoire pour reporter ou modifier une échéance.")
    _lock(installment.enrollment)
    installment = Installment.objects.select_for_update().get(pk=installment.pk)
    if installment.waived_at:
        raise Conflict("Échéance remise : elle ne se modifie plus.", code="installment_waived")
    before = {"due_date": installment.due_date.isoformat(), "amount_due": int(installment.amount_due)}
    if amount_due is not None:
        reserved = _reserved(installment)
        if amount_due <= 0 or amount_due < reserved:
            raise ValidationError(
                {
                    "amount_due": f"Le montant doit être positif et au moins égal au montant déjà imputé "
                    f"({_fcfa(reserved)})."
                }
            )
        installment.amount_due = amount_due
    if due_date is not None:
        installment.due_date = due_date
    after = {"due_date": installment.due_date.isoformat(), "amount_due": int(installment.amount_due)}
    if after == before:
        raise ValidationError({"detail": "Aucune modification demandée."})
    installment.save(update_fields=["due_date", "amount_due", "updated_at"])
    record_audit(
        actor=actor,
        action="installment.update",
        target=installment,
        before=before,
        after=after,
        reason=reason,
        request=request,
    )
    return installment


def _waive(installment, *, actor, reason):
    installment.waived_at, installment.waived_by, installment.waived_reason = (
        timezone.now(),
        _author(actor),
        reason,
    )
    installment.save(update_fields=["waived_at", "waived_by", "waived_reason", "updated_at"])


@transaction.atomic
def waive_installment(*, actor, installment, reason, request=None):
    """Remise d'une échéance sans imputation. Pour une échéance en partie réglée, on réduit plutôt
    son montant au montant déjà réglé (PATCH)."""
    reason = _require_reason(reason, "Motif obligatoire pour une remise.")
    _lock(installment.enrollment)
    installment = Installment.objects.select_for_update().get(pk=installment.pk)
    if installment.waived_at:
        raise Conflict("Cette échéance est déjà remise.", code="installment_waived")
    if _reserved(installment) > 0:
        raise Conflict(
            "Des paiements sont imputés sur cette échéance : réduisez son montant au lieu de la remettre.",
            code="installment_has_payments",
        )
    _waive(installment, actor=actor, reason=reason)
    record_audit(
        actor=actor,
        action="installment.waive",
        target=installment,
        after={"amount_due": int(installment.amount_due)},
        reason=reason,
        request=request,
    )
    return installment


@transaction.atomic
def apply_discount(*, actor, enrollment, amount, reason, request=None):
    """Réduction (montant total) imputée sur les dernières mensualités [défaut Q5].

    Avant la confirmation, elle est enregistrée et appliquée à la génération de l'échéancier.
    Ensuite, elle ne peut qu'augmenter : la hausse réduit le reste dû des dernières mensualités ;
    une mensualité ramenée à zéro est remise, avec le même motif.
    """
    reason = _require_reason(reason, "Motif obligatoire pour une réduction.")
    enrollment = _lock(enrollment)
    amount = Decimal(amount)
    current = enrollment.discount_amount or ZERO
    if amount < 0:
        raise ValidationError({"amount": "Le montant ne peut pas être négatif."})
    changes = []
    if not enrollment.installments.exists():
        session = enrollment.session
        if session.monthly_fee and session.installments_count:
            ceiling = session.monthly_fee * session.installments_count
            if amount > ceiling:
                raise ValidationError({"amount": "La réduction dépasse le total des mensualités."})
    else:
        if amount < current:
            raise Conflict(
                "Une réduction déjà appliquée à l'échéancier ne peut pas être diminuée ; "
                "modifiez les échéances concernées.",
                code="discount_decrease",
            )
        left = amount - current
        monthlies = [
            item for item in _installments_for_allocation(enrollment) if item.kind == InstallmentKind.MONTHLY
        ]
        for item in sorted(monthlies, key=lambda item: item.rank, reverse=True):
            if not left:
                break
            part = min(item.available, left)
            if part <= 0:
                continue
            left -= part
            if part == item.amount_due:
                _waive(item, actor=actor, reason=f"Réduction : {reason}")
                changes.append({"installment": item.pk, "waived": True})
            else:
                item.amount_due -= part
                item.save(update_fields=["amount_due", "updated_at"])
                changes.append({"installment": item.pk, "amount_due": int(item.amount_due)})
        if left:
            raise ValidationError({"amount": "La réduction dépasse le reste dû des mensualités."})
    enrollment.discount_amount, enrollment.discount_reason = amount, reason
    enrollment.save(update_fields=["discount_amount", "discount_reason", "updated_at"])
    record_audit(
        actor=actor,
        action="enrollment.discount",
        target=enrollment,
        before={"discount_amount": int(current)},
        after={"discount_amount": int(amount), "installments": changes},
        reason=reason,
        request=request,
    )
    return enrollment


# --- Relances ---


def record_reminder(*, actor, enrollment, data):
    installment = data.get("installment")
    if installment is not None and installment.enrollment_id != enrollment.pk:
        raise ValidationError({"installment": "Cette échéance n'appartient pas à l'inscription."})
    return PaymentReminder.objects.create(enrollment=enrollment, author=_author(actor), **data)


# --- Rappel des échéances (COM-002) ---

# Rattrapage : si la tâche quotidienne n'a pas tourné quelques jours, le rappel de retard part encore
# pendant ce délai ; au-delà, les relances restent manuelles (une vieille dette ne reçoit pas un
# « retard de 5 jours » le jour où la tâche est mise en route).
OVERDUE_CATCH_UP_DAYS = 10


def _reminder_windows(config, today):
    yield ReminderKind.BEFORE_DUE, today, today + datetime.timedelta(days=config.reminder_days_before)
    late = today - datetime.timedelta(days=config.overdue_reminder_days)
    yield ReminderKind.OVERDUE, late - datetime.timedelta(days=OVERDUE_CATCH_UP_DAYS), late


def send_payment_reminders(today=None) -> dict:
    """Rappels automatiques (décision du 23/12/2026), une seule fois chacun par échéance non soldée :

    - avant l'échéance (`reminder_days_before` jours avant, jusqu'au jour même) ;
    - en retard (`overdue_reminder_days` jours après l'échéance, rattrapage de `OVERDUE_CATCH_UP_DAYS`).

    Envoyés par e-mail et dans l'espace de l'apprenant, inscrits dans ses relances (sans auteur). Un
    paiement à vérifier compte comme réglé (pas de rappel à qui vient de payer). Une échéance due dès la
    confirmation de l'inscription n'a pas de rappel « avant ». Sans effet si l'administration a désactivé
    les rappels. La contrainte d'unicité empêche tout doublon, même si deux passages se chevauchent.
    """
    from django.utils import translation

    from apps.communications.choices import FOLLOWING_ENROLLMENT_STATUSES, NotificationKind
    from apps.communications.events import amount_label, day_label
    from apps.communications.models import Notification

    from .emails import LEARNER_PAYMENTS, reminder_message

    config = AcademySettings.load()
    today = today or timezone.localdate()
    counts = {ReminderKind.BEFORE_DUE: 0, ReminderKind.OVERDUE: 0}
    if not config.payment_reminders_enabled:
        return {"enabled": False, "before_due": 0, "overdue": 0}
    messages = {ReminderKind.BEFORE_DUE: [], ReminderKind.OVERDUE: []}
    for kind, start, end in _reminder_windows(config, today):
        overdue = kind == ReminderKind.OVERDUE
        installments = (
            with_amounts(
                Installment.objects.filter(
                    waived_at__isnull=True,
                    due_date__gte=start,
                    due_date__lte=end,
                    enrollment__status__in=FOLLOWING_ENROLLMENT_STATUSES,
                    enrollment__student__user__is_active=True,
                )
            )
            .exclude(pk__in=PaymentReminder.objects.filter(kind=kind).values("installment_id"))
            .select_related("enrollment__student__user", "enrollment__session__course")
            .order_by("due_date", "pk")
        )
        for installment in installments:
            remaining = installment.amount_due - installment.paid_amount - installment.pending_amount
            if remaining <= 0:
                continue
            enrollment = installment.enrollment
            confirmed_at = enrollment.confirmed_at
            if not overdue and confirmed_at and installment.due_date <= timezone.localdate(confirmed_at):
                continue
            user = enrollment.student.user
            if overdue:
                title = f"Paiement en retard : {installment.label}"
                body = f"Échéance du {day_label(installment.due_date)} : {amount_label(remaining)} à régler."
            else:
                title = f"Rappel : échéance du {day_label(installment.due_date)}"
                body = f"{installment.label} : {amount_label(remaining)} à régler."
            outcome = (
                f"{ReminderKind(kind).label} : e-mail et espace apprenant (reste {amount_label(remaining)})."
                if user.email
                else f"{ReminderKind(kind).label} : espace apprenant seulement (pas d'adresse e-mail)."
            )
            try:
                with transaction.atomic():
                    PaymentReminder.objects.create(
                        enrollment=enrollment,
                        installment=installment,
                        kind=kind,
                        channel=ContactChannel.EMAIL,
                        outcome=outcome,
                    )
                    Notification.objects.create(
                        recipient=user,
                        kind=NotificationKind.PAYMENT_OVERDUE
                        if overdue
                        else NotificationKind.PAYMENT_REMINDER,
                        title=title[:160],
                        body=body,
                        link=LEARNER_PAYMENTS,
                        target_type="installment",
                        target_id=installment.pk,
                    )
            except IntegrityError:  # rappel déjà inscrit par un passage simultané
                continue
            counts[kind] += 1
            if user.email:
                messages[kind].append(reminder_message(installment, remaining=remaining, overdue=overdue))
    # Mise à jour ciblée : ne touche ni la date de modification ni un réglage enregistré entre-temps.
    AcademySettings.objects.filter(pk=config.pk).update(reminders_last_run_at=timezone.now())
    with translation.override("fr"):
        for kind, email_kind in (
            (ReminderKind.BEFORE_DUE, EmailKind.PAYMENT_REMINDER),
            (ReminderKind.OVERDUE, EmailKind.PAYMENT_OVERDUE),
        ):
            if messages[kind]:
                send_batch(messages[kind], kind=email_kind)
    return {
        "enabled": True,
        "before_due": counts[ReminderKind.BEFORE_DUE],
        "overdue": counts[ReminderKind.OVERDUE],
    }


def notify_due_installments(today=None) -> int:
    """Notifie l'apprenant de chaque échéance non soldée qui arrive dans `due_soon_days` jours (ou
    aujourd'hui), une seule fois par échéance. Appelée chaque jour par `notify_due_installments`."""
    from apps.communications import events
    from apps.communications.choices import FOLLOWING_ENROLLMENT_STATUSES, NotificationKind
    from apps.communications.models import Notification

    today = today or timezone.localdate()
    horizon = today + datetime.timedelta(days=AcademySettings.load().due_soon_days)
    already = Notification.objects.filter(
        kind=NotificationKind.INSTALLMENT_DUE, target_type="installment"
    ).values("target_id")
    installments = (
        with_amounts(
            Installment.objects.filter(
                waived_at__isnull=True,
                due_date__gte=today,
                due_date__lte=horizon,
                enrollment__status__in=FOLLOWING_ENROLLMENT_STATUSES,
            )
        )
        .exclude(pk__in=already)
        .select_related("enrollment__student__user")
        .order_by("due_date", "pk")
    )
    sent = 0
    for installment in installments:
        remaining = installment.amount_due - installment.paid_amount - installment.pending_amount
        if remaining > 0:
            with transaction.atomic():
                sent += events.installment_due(installment, remaining=remaining)
    return sent
