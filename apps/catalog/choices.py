from django.db import models


class PublicationStatus(models.TextChoices):
    """Cycle de publication d'une formation (FOR-010). Seul `published` est visible du public."""

    DRAFT = "draft", "Brouillon"
    IN_REVIEW = "in_review", "En relecture"
    PUBLISHED = "published", "Publiée"
    SUSPENDED = "suspended", "Suspendue"
    ARCHIVED = "archived", "Archivée"


class ModuleProgress(models.TextChoices):
    PLANNED = "planned", "Prévu"
    IN_PROGRESS = "in_progress", "En cours"
    DONE = "done", "Terminé"


class ProposalStatus(models.TextChoices):
    """Proposition de contenu d'un formateur : relue par le responsable ou l'administrateur."""

    PENDING = "pending", "À relire"
    ACCEPTED = "accepted", "Acceptée"
    REJECTED = "rejected", "Refusée"
    WITHDRAWN = "withdrawn", "Retirée"


class CourseFormat(models.TextChoices):
    """Les cinq formats de la brochure 2026-2027 (durées indicatives, 6 à 9 h de cours par semaine).
    La lettre sert dans le code d'une formation : ETA-WEB-I01."""

    MODULE = "module", "Module de compétence"
    INITIATION = "initiation", "Initiation"
    PROFESSIONAL = "professional", "Formation professionnelle"
    SPECIALIZED = "specialized", "Formation spécialisée"
    ADVANCED = "advanced", "Parcours approfondi"


class CourseLevel(models.TextChoices):
    """Niveau d'entrée d'une formation, tel que la brochure l'indique (souvent une plage)."""

    BEGINNER_COMPLETE = "beginner_complete", "Débutant complet"
    BEGINNER = "beginner", "Débutant"
    BEGINNER_INTERMEDIATE = "beginner_intermediate", "Débutant à intermédiaire"
    INTERMEDIATE = "intermediate", "Intermédiaire"
    INTERMEDIATE_ADVANCED = "intermediate_advanced", "Intermédiaire à avancé"
    ADVANCED = "advanced", "Avancé"
    BEGINNER_ADVANCED = "beginner_advanced", "Débutant à avancé"


# Filtre public « niveau » : une formation convient à chaque niveau de sa plage.
LEVEL_FILTER = {
    "beginner": {"beginner_complete", "beginner", "beginner_intermediate", "beginner_advanced"},
    "intermediate": {"beginner_intermediate", "intermediate", "intermediate_advanced", "beginner_advanced"},
    "advanced": {"intermediate_advanced", "advanced", "beginner_advanced"},
}
