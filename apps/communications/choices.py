from django.db import models


class Audience(models.TextChoices):
    """Destinataires d'une annonce (MODELE_DONNEES, Announcement)."""

    STUDENTS = "students", "Apprenants"
    TRAINERS = "trainers", "Formateurs"
    ALL = "all", "Apprenants et formateurs"


class AnnouncementStatus(models.TextChoices):
    DRAFT = "draft", "Brouillon"
    PUBLISHED = "published", "Publiée"


class NotificationKind(models.TextChoices):
    """Événements notifiés dans l'application (COM-002, PLN-005)."""

    SEANCE_SCHEDULED = "seance_scheduled", "Nouvelle séance"
    SEANCE_CHANGED = "seance_changed", "Séance modifiée"
    SEANCE_CANCELLED = "seance_cancelled", "Séance annulée"
    SEANCE_POSTPONED = "seance_postponed", "Séance reportée"
    ASSIGNMENT_PUBLISHED = "assignment_published", "Nouveau devoir"
    GRADE_PUBLISHED = "grade_published", "Note publiée"
    GRADE_CHANGED = "grade_changed", "Note modifiée"
    INSTALLMENT_DUE = "installment_due", "Échéance à venir"
    PAYMENT_REMINDER = "payment_reminder", "Rappel de paiement"
    PAYMENT_OVERDUE = "payment_overdue", "Paiement en retard"
    ANNOUNCEMENT = "announcement", "Annonce"
    ALERT_TO_HANDLE = "alert_to_handle", "Alerte à traiter"
    ALERT_ASSIGNED = "alert_assigned", "Alerte confiée"
    ACTION_ASSIGNED = "action_assigned", "Action d'accompagnement confiée"
    LEAD_ASSIGNED = "lead_assigned", "Demande confiée"
    SEAT_AVAILABLE = "seat_available", "Place libérée"
    COURSE_PROPOSAL = "course_proposal", "Proposition de contenu"
    PROPOSAL_REVIEWED = "proposal_reviewed", "Proposition relue"
    MESSAGE_RECEIVED = "message_received", "Nouveau message"
    MESSAGE_REPORTED = "message_reported", "Conversation signalée"


# Rappels toujours envoyés aussi par e-mail : exclus du choix « copie par e-mail » (pas de doublon).
ALWAYS_EMAILED_KINDS = frozenset({NotificationKind.PAYMENT_REMINDER, NotificationKind.PAYMENT_OVERDUE})

# Inscriptions dont l'apprenant reçoit annonces et notifications de sa promotion.
FOLLOWING_ENROLLMENT_STATUSES = ("confirmed", "suspended")
# Inscriptions qui donnent accès aux annonces passées de la promotion (parcours terminé compris).
READING_ENROLLMENT_STATUSES = ("confirmed", "suspended", "completed")
