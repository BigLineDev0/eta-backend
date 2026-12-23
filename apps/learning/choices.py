"""Énumérations des ressources, devoirs et notes (REGLES_METIER §8.1, MODELE_DONNEES §10)."""

from django.db import models


class ResourceKind(models.TextChoices):
    DOCUMENT = "document", "Document"
    LINK = "link", "Lien"
    VIDEO = "video", "Vidéo"
    EXERCISE = "exercise", "Exercice"


class AssignmentKind(models.TextChoices):
    """PED-005 : quiz, exercices, devoirs, projets et évaluations finales."""

    QUIZ = "quiz", "Quiz"
    EXERCISE = "exercise", "Exercice"
    HOMEWORK = "homework", "Devoir"
    PROJECT = "project", "Projet"
    FINAL = "final", "Évaluation finale"


class SubmissionMode(models.TextChoices):
    LINK = "link", "Lien"
    FILE = "file", "Fichier"
    LINK_OR_FILE = "link_or_file", "Lien ou fichier"
    QUIZ = "quiz", "Quiz en ligne"
    NONE = "none", "Sans rendu (évaluation en séance)"


class AssignmentStatus(models.TextChoices):
    DRAFT = "draft", "Brouillon"
    PUBLISHED = "published", "Publié"
    CLOSED = "closed", "Clos"


class RubricLevel(models.TextChoices):
    """Niveaux de la grille d'évaluation (PED-010), repris de l'écran de correction du prototype."""

    INSUFFICIENT = "insufficient", "Insuffisant"
    DEVELOPING = "developing", "En cours d'acquisition"
    ACQUIRED = "acquired", "Acquis"
    MASTERED = "mastered", "Maîtrisé"


class WorkStatus(models.TextChoices):
    """État d'un devoir pour un apprenant, calculé (jamais stocké)."""

    TODO = "todo", "À rendre"
    MISSING = "missing", "Non rendu"
    SUBMITTED = "submitted", "Rendu, en correction"
    GRADED = "graded", "Corrigé"


# Inscriptions attendues pour un devoir (comme pour l'appel, lot 4) : elles peuvent déposer un rendu.
EXPECTED_ENROLLMENT_STATUSES = ("confirmed", "suspended")
