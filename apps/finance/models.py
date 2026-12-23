"""Finances (MODELE_DONNEES §11, REGLES_METIER §5).

- Échéances : générées à la confirmation (lot 3). Leur statut et les soldes sont **calculés** à
  partir des imputations des paiements validés et des remboursements approuvés : aucun solde stocké.
- Paiements : jamais modifiés ni supprimés une fois validés ; une erreur se corrige par une
  annulation motivée puis une nouvelle saisie, liées entre elles.
"""

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from common.fields import AmountField
from common.models import TimeStampedModel
from common.storage import private_storage

from .choices import InstallmentKind, PaymentStatus, RefundStatus, ReminderChannel, ReminderKind

USER = settings.AUTH_USER_MODEL


def _user_fk(verbose_name, **extra):
    return models.ForeignKey(
        USER, verbose_name=verbose_name, on_delete=models.PROTECT, null=True, blank=True,
        related_name="+", **extra,
    )  # fmt: skip


class PaymentMethod(models.Model):
    """Moyen de paiement (FIN-010). Valeurs initiales : migration de données [défaut Q6]."""

    code = models.SlugField("code", max_length=32, unique=True)
    label = models.CharField("libellé", max_length=80)
    requires_reference = models.BooleanField("référence de transaction obligatoire", default=True)
    is_active = models.BooleanField("actif", default=True)
    order = models.PositiveSmallIntegerField("ordre", default=0)

    class Meta:
        verbose_name = "moyen de paiement"
        verbose_name_plural = "moyens de paiement"
        ordering = ["order", "label"]

    def __str__(self):
        return self.label


class Installment(TimeStampedModel):
    """Échéance (FIN-001). Montant et date ne changent que par un service motivé et journalisé."""

    enrollment = models.ForeignKey(
        "students.Enrollment",
        verbose_name="inscription",
        on_delete=models.PROTECT,
        related_name="installments",
    )
    kind = models.CharField("type", max_length=12, choices=InstallmentKind.choices)
    rank = models.PositiveSmallIntegerField("ordre")
    label = models.CharField("libellé", max_length=120)
    due_date = models.DateField("échéance")
    amount_due = AmountField("montant dû (FCFA)")
    waived_at = models.DateTimeField("remise le", null=True, blank=True)
    waived_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="remise par",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )
    waived_reason = models.TextField("motif de la remise", blank=True)

    class Meta:
        verbose_name = "échéance"
        verbose_name_plural = "échéances"
        ordering = ["enrollment", "rank"]
        constraints = [
            models.UniqueConstraint(fields=["enrollment", "rank"], name="unique_installment_rank"),
            models.CheckConstraint(
                condition=Q(amount_due__gt=0),
                name="installment_amount_positive",
                violation_error_message="Le montant d'une échéance doit être positif.",
            ),
        ]

    def __str__(self):
        return f"{self.label} — {self.amount_due} FCFA au {self.due_date:%d/%m/%Y}"


class Payment(TimeStampedModel):
    """Paiement reçu (FIN-003). Seuls les paiements validés comptent dans les soldes."""

    reference = models.CharField("référence", max_length=20, unique=True)
    enrollment = models.ForeignKey(
        "students.Enrollment", verbose_name="inscription", on_delete=models.PROTECT, related_name="payments"
    )
    amount = AmountField("montant (FCFA)")
    paid_on = models.DateField("date de réception")
    method = models.ForeignKey(
        PaymentMethod, verbose_name="moyen de paiement", on_delete=models.PROTECT, related_name="payments"
    )
    external_reference = models.CharField("référence de transaction", max_length=80, blank=True)
    proof = models.FileField(
        "justificatif", upload_to="finance/proofs/%Y/%m/", storage=private_storage, blank=True
    )
    status = models.CharField("statut", max_length=24, choices=PaymentStatus.choices)
    note = models.TextField("note", blank=True)
    replaces = models.ForeignKey(
        "self",
        verbose_name="corrige le paiement",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="corrections",
        help_text="Paiement annulé dont celui-ci est la correction (REGLES_METIER §5.4).",
    )
    recorded_by = _user_fk("saisi par")
    recorded_at = models.DateTimeField("saisi le", default=timezone.now)
    verified_by = _user_fk("vérifié par")
    verified_at = models.DateTimeField("vérifié le", null=True, blank=True)
    verification_comment = models.TextField("commentaire de vérification", blank=True)
    cancel_requested_by = _user_fk("annulation demandée par")
    cancel_requested_at = models.DateTimeField("annulation demandée le", null=True, blank=True)
    cancel_request_reason = models.TextField("motif de la demande d'annulation", blank=True)
    cancelled_by = _user_fk("annulé par")
    cancelled_at = models.DateTimeField("annulé le", null=True, blank=True)
    cancel_reason = models.TextField("motif de l'annulation", blank=True)

    class Meta:
        verbose_name = "paiement"
        verbose_name_plural = "paiements"
        ordering = ["-recorded_at", "-pk"]
        constraints = [
            models.CheckConstraint(
                condition=Q(amount__gt=0),
                name="payment_amount_positive",
                violation_error_message="Le montant d'un paiement doit être positif.",
            ),
            models.UniqueConstraint(
                fields=["method", "external_reference"],
                condition=~Q(external_reference="") & ~Q(status=PaymentStatus.CANCELLED),
                name="unique_payment_external_reference",
                violation_error_message="Cette référence de transaction est déjà enregistrée.",
            ),
        ]

    def __str__(self):
        return f"{self.reference} — {self.amount} FCFA"


class PaymentAllocation(models.Model):
    """Imputation d'un paiement sur une échéance (FIN-004). Le total imputé égale le paiement."""

    payment = models.ForeignKey(
        Payment, verbose_name="paiement", on_delete=models.PROTECT, related_name="allocations"
    )
    installment = models.ForeignKey(
        Installment, verbose_name="échéance", on_delete=models.PROTECT, related_name="allocations"
    )
    amount = AmountField("montant imputé (FCFA)")

    class Meta:
        verbose_name = "imputation"
        verbose_name_plural = "imputations"
        ordering = ["payment", "installment__rank"]
        constraints = [
            models.UniqueConstraint(fields=["payment", "installment"], name="unique_allocation"),
            models.CheckConstraint(condition=Q(amount__gt=0), name="allocation_amount_positive"),
        ]

    def __str__(self):
        return f"{self.amount} FCFA sur {self.installment.label}"


class Receipt(models.Model):
    """Reçu (FIN-006), émis à la validation d'un paiement, numéroté par année."""

    number = models.CharField("numéro", max_length=20, unique=True)
    payment = models.OneToOneField(
        Payment, verbose_name="paiement", on_delete=models.PROTECT, related_name="receipt"
    )
    issued_at = models.DateTimeField("émis le", default=timezone.now)
    issued_by = _user_fk("émis par")

    class Meta:
        verbose_name = "reçu"
        verbose_name_plural = "reçus"
        ordering = ["-issued_at", "-pk"]

    def __str__(self):
        return self.number


class Refund(TimeStampedModel):
    """Remboursement (FIN-007) : demande par les finances, décision par l'administration."""

    payment = models.ForeignKey(
        Payment, verbose_name="paiement", on_delete=models.PROTECT, related_name="refunds"
    )
    amount = AmountField("montant (FCFA)")
    method = models.ForeignKey(
        PaymentMethod, verbose_name="moyen de remboursement", on_delete=models.PROTECT, related_name="+"
    )
    external_reference = models.CharField("référence de transaction", max_length=80, blank=True)
    refunded_on = models.DateField("date du remboursement", null=True, blank=True)
    reason = models.TextField("motif")
    status = models.CharField(
        "statut", max_length=12, choices=RefundStatus.choices, default=RefundStatus.REQUESTED
    )
    requested_by = _user_fk("demandé par")
    requested_at = models.DateTimeField("demandé le", default=timezone.now)
    decided_by = _user_fk("décidé par")
    decided_at = models.DateTimeField("décidé le", null=True, blank=True)
    decision_reason = models.TextField("motif de la décision", blank=True)

    class Meta:
        verbose_name = "remboursement"
        verbose_name_plural = "remboursements"
        ordering = ["-requested_at", "-pk"]
        constraints = [
            models.CheckConstraint(
                condition=Q(amount__gt=0),
                name="refund_amount_positive",
                violation_error_message="Le montant d'un remboursement doit être positif.",
            ),
        ]

    def __str__(self):
        return f"Remboursement de {self.amount} FCFA sur {self.payment.reference}"


class RefundAllocation(models.Model):
    """Part d'un remboursement approuvé retirée d'une échéance (l'échéance peut redevenir due)."""

    refund = models.ForeignKey(
        Refund, verbose_name="remboursement", on_delete=models.PROTECT, related_name="allocations"
    )
    installment = models.ForeignKey(
        Installment, verbose_name="échéance", on_delete=models.PROTECT, related_name="refund_allocations"
    )
    amount = AmountField("montant (FCFA)")

    class Meta:
        verbose_name = "part de remboursement"
        verbose_name_plural = "parts de remboursement"
        constraints = [
            models.UniqueConstraint(fields=["refund", "installment"], name="unique_refund_allocation"),
            models.CheckConstraint(condition=Q(amount__gt=0), name="refund_allocation_amount_positive"),
        ]

    def __str__(self):
        return f"{self.amount} FCFA retirés de {self.installment.label}"


class PaymentReminder(models.Model):
    """Relance d'un apprenant pour un impayé (FIN-008)."""

    enrollment = models.ForeignKey(
        "students.Enrollment", verbose_name="inscription", on_delete=models.PROTECT, related_name="reminders"
    )
    installment = models.ForeignKey(
        Installment,
        verbose_name="échéance",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="reminders",
    )
    kind = models.CharField(
        "origine", max_length=12, choices=ReminderKind.choices, default=ReminderKind.MANUAL
    )
    channel = models.CharField("canal", max_length=12, choices=ReminderChannel.choices)
    outcome = models.CharField("résultat", max_length=255)
    note = models.TextField("note", blank=True)
    occurred_at = models.DateTimeField("date de la relance", default=timezone.now)
    next_follow_up_at = models.DateTimeField("prochaine relance", null=True, blank=True)
    author = _user_fk("auteur")
    created_at = models.DateTimeField("créée le", auto_now_add=True)

    class Meta:
        verbose_name = "relance"
        verbose_name_plural = "relances"
        ordering = ["-occurred_at", "-pk"]
        constraints = [
            # Un seul rappel automatique de chaque sorte par échéance, même si la tâche tourne deux fois.
            models.UniqueConstraint(
                fields=["installment", "kind"],
                condition=~models.Q(kind=ReminderKind.MANUAL),
                name="one_automatic_reminder_per_kind",
            )
        ]

    def __str__(self):
        return f"Relance {self.get_channel_display()} du {self.occurred_at:%d/%m/%Y}"
