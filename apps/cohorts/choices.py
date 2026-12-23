from django.db import models


class SessionStatus(models.TextChoices):
    """REGLES_METIER §3.2 : draft → published ⇄ suspended ; published → in_progress → closed → archived."""

    DRAFT = "draft", "Brouillon"
    PUBLISHED = "published", "Publiée"
    SUSPENDED = "suspended", "Suspendue"
    IN_PROGRESS = "in_progress", "En cours"
    CLOSED = "closed", "Terminée"
    ARCHIVED = "archived", "Archivée"


# Une session démarrée (ou au-delà) ne peut plus être supprimée (CDC §8.2).
STARTED_STATUSES = {SessionStatus.IN_PROGRESS, SessionStatus.CLOSED, SessionStatus.ARCHIVED}


class RegistrationFeeDue(models.TextChoices):
    BEFORE_START = "before_start", "Avant le démarrage"
    ON_CONFIRMATION = "on_confirmation", "À la confirmation de l'inscription"


class CohortStatus(models.TextChoices):
    ACTIVE = "active", "Active"
    CLOSED = "closed", "Clôturée"
    ARCHIVED = "archived", "Archivée"


class TrainerRole(models.TextChoices):
    LEAD = "lead", "Formateur principal"
    ASSISTANT = "assistant", "Formateur assistant"
