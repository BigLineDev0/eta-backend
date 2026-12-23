"""Énumérations des apprenants et inscriptions (REGLES_METIER §3.1, §7)."""

from django.db import models


class EnrollmentStatus(models.TextChoices):
    """Statut administratif de l'inscription (APP-005)."""

    PENDING = "pending", "En attente de confirmation"
    CONFIRMED = "confirmed", "Confirmée"
    SUSPENDED = "suspended", "Suspendue"
    COMPLETED = "completed", "Parcours terminé"
    WITHDRAWN = "withdrawn", "Interruption confirmée"
    CANCELLED = "cancelled", "Annulée"


E = EnrollmentStatus

# Inscriptions qui occupent une place (contrôle de capacité, effectif d'une promotion).
SEAT_STATUSES = (E.PENDING, E.CONFIRMED, E.SUSPENDED)
# Une promotion peut être attribuée ou changée tant que le parcours n'est pas terminé.
ASSIGNABLE_STATUSES = frozenset(SEAT_STATUSES)
# Annulation « avant le démarrage, avec motif » (§3.1).
CANCELLABLE_STATUSES = frozenset(SEAT_STATUSES)


class ParticipationStatus(models.TextChoices):
    """Statut de participation pédagogique (CDC §10.3), mis à jour par le module de suivi."""

    NORMAL = "normal", "Normal"
    WATCH = "watch", "À surveiller"
    ALERT = "alert", "Alerte"
    SUPPORT = "support", "Accompagnement en cours"
    STABILIZED = "stabilized", "Situation stabilisée"
    INTERRUPTION_TO_CONFIRM = "interruption_to_confirm", "Interruption à confirmer"
    DROPOUT_CONFIRMED = "dropout_confirmed", "Abandon confirmé"


class ChangeField(models.TextChoices):
    STATUS = "status", "Statut de l'inscription"
    PARTICIPATION_STATUS = "participation_status", "Statut de participation"
    COHORT = "cohort", "Groupe"


class DocumentKind(models.TextChoices):
    """Pièces d'une candidature (ADM-005) ou d'un dossier apprenant (APP-006)."""

    IDENTITY = "identity", "Pièce d'identité"
    DIPLOMA = "diploma", "Diplôme ou relevé de notes"
    AGREEMENT = "agreement", "Convention ou engagement"
    AUTHORIZATION = "authorization", "Autorisation du responsable légal"
    OTHER = "other", "Autre document"
