from django.db import models

from common.choices import ContactChannel


class InstallmentKind(models.TextChoices):
    REGISTRATION = "registration", "Frais d'inscription"
    MONTHLY = "monthly", "Mensualité"
    OTHER = "other", "Autres frais"


class InstallmentStatus(models.TextChoices):
    """Statut calculé d'une échéance (REGLES_METIER §5.2), jamais stocké."""

    PAID = "paid", "Réglée"
    PARTIAL = "partial", "Partiellement réglée"
    OVERDUE = "overdue", "En retard"
    DUE_SOON = "due_soon", "À régler bientôt"
    UPCOMING = "upcoming", "À venir"
    WAIVED = "waived", "Remise"


class PaymentStatus(models.TextChoices):
    PENDING_VERIFICATION = "pending_verification", "À vérifier"
    VALIDATED = "validated", "Validé"
    CANCELLED = "cancelled", "Annulé"


CANCELLABLE_PAYMENT_STATUSES = {PaymentStatus.PENDING_VERIFICATION, PaymentStatus.VALIDATED}


class RefundStatus(models.TextChoices):
    REQUESTED = "requested", "Demandé"
    APPROVED = "approved", "Approuvé"
    REJECTED = "rejected", "Refusé"


# Canaux d'une relance : liste commune avec le suivi du décrochage.
ReminderChannel = ContactChannel


class ReminderKind(models.TextChoices):
    """Origine d'une relance : l'équipe, ou l'un des deux rappels automatiques (décision du 23/12/2026)."""

    MANUAL = "manual", "Relance de l'équipe"
    BEFORE_DUE = "before_due", "Rappel automatique avant échéance"
    OVERDUE = "overdue", "Rappel automatique de retard"
