"""Énumérations des admissions (REGLES_METIER §2, MODELE_DONNEES §6).

Les codes des formulaires publics reprennent ceux du frontend (`src/data/formOptions.js`).
"""

from django.db import models


class LeadStatus(models.TextChoices):
    """REGLES_METIER §2.1 (défaut Q2 : 8 statuts du cahier des charges, plus `cancelled`)."""

    NEW = "new", "Nouvelle"
    TO_CONTACT = "to_contact", "À contacter"
    IN_DISCUSSION = "in_discussion", "En échange"
    PRE_REGISTERED = "pre_registered", "Préinscrite"
    ACCEPTED = "accepted", "Acceptée"
    WAITING = "waiting", "En attente"
    REFUSED = "refused", "Refusée"
    CANCELLED = "cancelled", "Annulée"
    CONVERTED = "converted", "Convertie"


S = LeadStatus

# Transitions non décisionnelles (`leads/{id}/status/`), retours en arrière compris (§2.2).
FOLLOW_UP_TRANSITIONS: dict[str, frozenset[str]] = {
    S.NEW: frozenset({S.TO_CONTACT}),
    S.TO_CONTACT: frozenset({S.IN_DISCUSSION}),
    S.IN_DISCUSSION: frozenset({S.PRE_REGISTERED, S.TO_CONTACT}),
    S.WAITING: frozenset({S.PRE_REGISTERED}),
}
FOLLOW_UP_TARGETS = frozenset({S.TO_CONTACT, S.IN_DISCUSSION, S.PRE_REGISTERED})

# Décisions d'admission (`leads/{id}/decision/`, ADM-006). Depuis le 22/12/2026, les étapes de suivi
# (à contacter, en échange, préinscrite) sont facultatives : on décide depuis toute demande ouverte.
DECISIONS = frozenset({S.ACCEPTED, S.REFUSED, S.WAITING})
_ALL_DECISIONS = frozenset({S.ACCEPTED, S.REFUSED, S.WAITING})
DECISION_FROM: dict[str, frozenset[str]] = {
    S.NEW: _ALL_DECISIONS,
    S.TO_CONTACT: _ALL_DECISIONS,
    S.IN_DISCUSSION: _ALL_DECISIONS,
    S.PRE_REGISTERED: _ALL_DECISIONS,
    S.WAITING: frozenset({S.ACCEPTED, S.REFUSED}),
}
# « Accepter et inscrire » (`leads/{id}/enroll/`) : décision, compte, inscription confirmée et échéancier.
ENROLLABLE_FROM = frozenset({*DECISION_FROM, S.ACCEPTED})
DECISIONS_REQUIRING_COMMENT = frozenset({S.REFUSED, S.WAITING})

# Annulation (motif obligatoire) : avant toute décision.
CANCELLABLE = frozenset({S.NEW, S.TO_CONTACT, S.IN_DISCUSSION, S.PRE_REGISTERED})

# Plus aucune modification des données de la demande (l'historique reste consultable).
CLOSED_STATUSES = frozenset({S.REFUSED, S.CANCELLED, S.CONVERTED})


class LeadSource(models.TextChoices):
    """Origine technique de la demande."""

    PRE_REGISTRATION_FORM = "pre_registration_form", "Formulaire de préinscription"
    CONTACT_FORM = "contact_form", "Formulaire de contact"
    MANUAL = "manual", "Saisie par l'équipe"


class OriginChannel(models.TextChoices):
    """Canal d'acquisition, liste unifiée [défaut Q22]. Le formulaire public en propose une partie."""

    WEBSITE = "website", "Site web"
    WHATSAPP = "whatsapp", "WhatsApp"
    SOCIAL_MEDIA = "social_media", "Réseaux sociaux"
    PHONE = "phone", "Téléphone"
    WORD_OF_MOUTH = "word_of_mouth", "Bouche-à-oreille"
    SEARCH_ENGINE = "search_engine", "Moteur de recherche"
    EVENT = "event", "Événement ou salon"
    WALK_IN = "walk_in", "Visite sur place"
    OTHER = "other", "Autre"


class LearnerSituation(models.TextChoices):
    SECONDARY_STUDENT = "secondary_student", "Élève du secondaire"
    UNIVERSITY_STUDENT = "university_student", "Étudiant(e)"
    EMPLOYEE = "employee", "Professionnel(le) en activité"
    CAREER_CHANGE = "career_change", "En reconversion"
    JOB_SEEKER = "job_seeker", "En recherche d'emploi"
    OTHER = "other", "Autre situation"


class LearnerLevel(models.TextChoices):
    BEGINNER = "beginner", "Débutant"
    INTERMEDIATE = "intermediate", "Intermédiaire"
    ADVANCED = "advanced", "Avancé"


class ContactSubject(models.TextChoices):
    INFORMATION = "information", "Demande d'information sur une formation"
    ADMISSION = "admission", "Admission et inscription"
    PARTNERSHIP = "partnership", "Partenariat"
    OTHER = "other", "Autre demande"


class ContactStatus(models.TextChoices):
    NEW = "new", "Nouveau"
    HANDLED = "handled", "Traité"
    CONVERTED = "converted", "Converti en demande"


class ActivityKind(models.TextChoices):
    """ADM-003, COM-004. `status_change` et `assignment` sont écrits par le système uniquement."""

    CALL = "call", "Appel"
    WHATSAPP = "whatsapp", "WhatsApp"
    SMS = "sms", "SMS"
    EMAIL = "email", "E-mail"
    MEETING = "meeting", "Rendez-vous"
    NOTE = "note", "Note"
    STATUS_CHANGE = "status_change", "Changement de statut"
    ASSIGNMENT = "assignment", "Attribution"


MANUAL_ACTIVITY_KINDS = frozenset(
    {ActivityKind.CALL, ActivityKind.WHATSAPP, ActivityKind.SMS, ActivityKind.EMAIL, ActivityKind.MEETING,
     ActivityKind.NOTE}
)  # fmt: skip
