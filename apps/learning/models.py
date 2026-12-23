"""Ressources, devoirs, rendus et notes (MODELE_DONNEES §10, REGLES_METIER §8.1).

Les fichiers (supports, rendus) sont privés : ils n'ont pas d'URL et ne sont transmis que par une vue
qui vérifie l'inscription ou l'affectation (PED-002).
"""

from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q

from common.models import TimeStampedModel
from common.storage import private_storage

from .choices import AssignmentKind, AssignmentStatus, ResourceKind, SubmissionMode


def _user_fk(verbose_name, **extra):
    return models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=verbose_name,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        **extra,
    )


def validate_rubric(value):
    """Grille : liste de critères `{label, points?}`, libellés uniques et non vides (PED-010)."""
    if not isinstance(value, list):
        raise ValidationError("La grille doit être une liste de critères.")
    labels = set()
    for criterion in value:
        if not isinstance(criterion, dict) or set(criterion) - {"label", "points"}:
            raise ValidationError(
                "Chaque critère comporte un libellé (`label`) et, au besoin, un barème (`points`)."
            )
        label = criterion.get("label")
        if not isinstance(label, str) or not label.strip():
            raise ValidationError("Chaque critère doit avoir un libellé.")
        if label.strip() in labels:
            raise ValidationError(f"Le critère « {label.strip()} » apparaît deux fois.")
        labels.add(label.strip())
        points = criterion.get("points")
        if points is not None and (
            isinstance(points, bool) or not isinstance(points, int | float) or points <= 0
        ):
            raise ValidationError("Le barème d'un critère est un nombre positif.")


def validate_quiz_choices(value):
    """Réponses proposées : `[{text, correct}]`, au moins deux, textes distincts, au moins une juste."""
    if not isinstance(value, list) or not 2 <= len(value) <= 8:
        raise ValidationError("Proposez de 2 à 8 réponses.")
    texts = set()
    for choice in value:
        if not isinstance(choice, dict) or set(choice) != {"text", "correct"}:
            raise ValidationError("Chaque réponse comporte un texte (`text`) et sa justesse (`correct`).")
        text = choice["text"]
        if not isinstance(text, str) or not text.strip() or not isinstance(choice["correct"], bool):
            raise ValidationError("Chaque réponse comporte un texte (`text`) et sa justesse (`correct`).")
        if text.strip() in texts:
            raise ValidationError(f"La réponse « {text.strip()} » apparaît deux fois.")
        texts.add(text.strip())
    if not any(choice["correct"] for choice in value):
        raise ValidationError("Indiquez au moins une bonne réponse.")


class Resource(TimeStampedModel):
    """Support pédagogique d'une formation (toutes ses promotions) ou d'une promotion (PED-001)."""

    course = models.ForeignKey(
        "catalog.Course",
        verbose_name="formation",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="resources",
        help_text="Ressource commune à toutes les promotions de la formation.",
    )
    cohort = models.ForeignKey(
        "cohorts.Cohort",
        verbose_name="promotion",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="resources",
        help_text="Ressource propre à une promotion.",
    )
    module = models.ForeignKey(
        "catalog.Module",
        verbose_name="module",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="resources",
    )
    seance = models.ForeignKey(
        "schedules.Seance",
        verbose_name="séance",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="resources",
    )
    title = models.CharField("titre", max_length=200)
    description = models.TextField("description", blank=True)
    kind = models.CharField("type", max_length=16, choices=ResourceKind.choices)
    file = models.FileField(
        "fichier", upload_to="learning/resources/%Y/%m/", storage=private_storage, blank=True, max_length=255
    )
    url = models.URLField("lien", blank=True, max_length=500)
    file_size = models.PositiveIntegerField("taille (octets)", null=True, blank=True)
    file_type = models.CharField("format", max_length=16, blank=True)
    is_published = models.BooleanField("publiée", default=False)
    published_at = models.DateTimeField("publiée le", null=True, blank=True)
    author = _user_fk("auteur")

    class Meta:
        verbose_name = "ressource"
        verbose_name_plural = "ressources"
        ordering = ["module__order", "title", "pk"]
        constraints = [
            models.CheckConstraint(
                condition=(Q(course__isnull=False) & Q(cohort__isnull=True))
                | (Q(course__isnull=True) & Q(cohort__isnull=False)),
                name="resource_course_xor_cohort",
                violation_error_message="Une ressource appartient à une formation ou à une session.",
            ),
            models.CheckConstraint(
                condition=(Q(file="") & ~Q(url="")) | (~Q(file="") & Q(url="")),
                name="resource_file_xor_url",
                violation_error_message="Une ressource est un fichier ou un lien.",
            ),
        ]

    def __str__(self):
        return self.title


class Assignment(TimeStampedModel):
    """Devoir ou évaluation d'une promotion (PED-005)."""

    cohort = models.ForeignKey(
        "cohorts.Cohort",
        verbose_name="promotion",
        on_delete=models.PROTECT,
        related_name="learning_assignments",
    )
    module = models.ForeignKey(
        "catalog.Module",
        verbose_name="module",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="learning_assignments",
    )
    title = models.CharField("titre", max_length=200)
    instructions = models.TextField("consignes", blank=True)
    kind = models.CharField("type", max_length=16, choices=AssignmentKind.choices)
    due_at = models.DateTimeField("échéance")
    max_score = models.DecimalField(
        "note maximale",
        max_digits=5,
        decimal_places=2,
        default=Decimal("20"),
        validators=[MinValueValidator(Decimal("1"))],
    )
    submission_mode = models.CharField(
        "mode de rendu", max_length=16, choices=SubmissionMode.choices, default=SubmissionMode.LINK_OR_FILE
    )
    rubric = models.JSONField("grille d'évaluation", default=list, blank=True, validators=[validate_rubric])
    is_mandatory = models.BooleanField(
        "obligatoire", default=False, help_text="Pris en compte pour l'éligibilité à l'attestation."
    )
    status = models.CharField(
        "statut", max_length=16, choices=AssignmentStatus.choices, default=AssignmentStatus.DRAFT
    )
    published_at = models.DateTimeField("publié le", null=True, blank=True)
    closed_at = models.DateTimeField("clos le", null=True, blank=True)
    author = _user_fk("auteur")

    class Meta:
        verbose_name = "devoir"
        verbose_name_plural = "devoirs et évaluations"
        ordering = ["due_at", "pk"]
        constraints = [
            models.CheckConstraint(condition=Q(max_score__gt=0), name="assignment_max_score_positive"),
        ]
        indexes = [models.Index(fields=["cohort", "status"], name="assignment_cohort_status_idx")]

    def __str__(self):
        return self.title


class QuizQuestion(models.Model):
    """Question d'un quiz en ligne (PED-005). Les bonnes réponses ne sont jamais envoyées à l'apprenant
    avant la correction ; plusieurs réponses justes sont possibles."""

    assignment = models.ForeignKey(
        Assignment, verbose_name="devoir", on_delete=models.CASCADE, related_name="questions"
    )
    order = models.PositiveSmallIntegerField("ordre")
    text = models.TextField("question")
    choices = models.JSONField("réponses proposées", validators=[validate_quiz_choices])
    points = models.DecimalField(
        "points",
        max_digits=5,
        decimal_places=2,
        default=Decimal("1"),
        validators=[MinValueValidator(Decimal("0.25"))],
    )
    explanation = models.TextField("explication", blank=True, help_text="Affichée avec la correction.")

    class Meta:
        verbose_name = "question de quiz"
        verbose_name_plural = "questions de quiz"
        ordering = ["assignment", "order"]
        constraints = [
            models.UniqueConstraint(fields=["assignment", "order"], name="unique_quiz_question_order"),
            models.CheckConstraint(condition=Q(points__gt=0), name="quiz_question_points_positive"),
        ]

    def __str__(self):
        return f"{self.order}. {self.text[:60]}"

    @property
    def correct_choices(self) -> list[int]:
        return [index for index, choice in enumerate(self.choices) if choice["correct"]]


class BankQuestion(TimeStampedModel):
    """Banque de questions d'une formation (PED-008, décision du 23/12/2026) : rangée par thème,
    partagée entre les formateurs de la formation et visible de la pédagogie. Une question reprise dans
    un quiz y est copiée : modifier la banque ne change pas un quiz déjà passé."""

    course = models.ForeignKey(
        "catalog.Course", verbose_name="formation", on_delete=models.PROTECT, related_name="bank_questions"
    )
    theme = models.CharField("thème", max_length=80, help_text="Par exemple « HTML », « Sécurité ».")
    text = models.TextField("question")
    choices = models.JSONField("réponses proposées", validators=[validate_quiz_choices])
    points = models.DecimalField(
        "points",
        max_digits=5,
        decimal_places=2,
        default=Decimal("1"),
        validators=[MinValueValidator(Decimal("0.25"))],
    )
    explanation = models.TextField("explication", blank=True)
    author = _user_fk("auteur")

    class Meta:
        verbose_name = "question de la banque"
        verbose_name_plural = "banque de questions"
        ordering = ["course", "theme", "pk"]
        indexes = [models.Index(fields=["course", "theme"], name="bank_question_course_theme")]
        constraints = [
            models.CheckConstraint(condition=Q(points__gt=0), name="bank_question_points_positive"),
        ]

    def __str__(self):
        return f"[{self.theme}] {self.text[:60]}"


class Submission(models.Model):
    """Rendu d'un apprenant (PED-006). Un seul par devoir et par inscription ; un nouveau dépôt le
    remplace tant qu'il n'est pas noté (l'ancien est décrit dans le journal d'audit)."""

    assignment = models.ForeignKey(
        Assignment, verbose_name="devoir", on_delete=models.PROTECT, related_name="submissions"
    )
    enrollment = models.ForeignKey(
        "students.Enrollment",
        verbose_name="inscription",
        on_delete=models.PROTECT,
        related_name="submissions",
    )
    link = models.URLField("lien", blank=True, max_length=500)
    file = models.FileField(
        "fichier",
        upload_to="learning/submissions/%Y/%m/",
        storage=private_storage,
        blank=True,
        max_length=255,
    )
    file_size = models.PositiveIntegerField("taille (octets)", null=True, blank=True)
    comment = models.TextField("message au formateur", blank=True)
    submitted_at = models.DateTimeField(
        "déposé le", null=True, blank=True, help_text="Vide pour une évaluation sans rendu, notée en séance."
    )
    is_late = models.BooleanField("en retard", default=False)
    answers = models.JSONField(
        "réponses au quiz",
        default=list,
        blank=True,
        help_text="Une entrée par question : `{question, choices, correct}` (rang des réponses cochées).",
    )
    created_at = models.DateTimeField("créé le", auto_now_add=True)
    updated_at = models.DateTimeField("modifié le", auto_now=True)

    class Meta:
        verbose_name = "rendu"
        verbose_name_plural = "rendus"
        ordering = ["assignment", "submitted_at", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["assignment", "enrollment"], name="unique_submission"),
        ]

    def __str__(self):
        return f"{self.assignment} — {self.enrollment}"


class Grade(models.Model):
    """Note d'un rendu (PED-007), visible de l'apprenant une fois publiée."""

    submission = models.OneToOneField(
        Submission, verbose_name="rendu", on_delete=models.PROTECT, related_name="grade"
    )
    score = models.DecimalField(
        "note", max_digits=5, decimal_places=2, validators=[MinValueValidator(Decimal("0"))]
    )
    rubric_levels = models.JSONField("niveaux de la grille", default=list, blank=True)
    feedback = models.TextField("retour à l'apprenant", blank=True)
    graded_by = _user_fk("noté par")
    graded_at = models.DateTimeField("noté le")
    published_at = models.DateTimeField("publiée le", null=True, blank=True)

    class Meta:
        verbose_name = "note"
        verbose_name_plural = "notes"
        constraints = [models.CheckConstraint(condition=Q(score__gte=0), name="grade_score_not_negative")]

    def __str__(self):
        return f"{self.submission} : {self.score}"


class GradeChange(models.Model):
    """Historique des modifications d'une note (PED-011) ; motif obligatoire après publication."""

    grade = models.ForeignKey(Grade, verbose_name="note", on_delete=models.PROTECT, related_name="changes")
    from_score = models.DecimalField("note avant", max_digits=5, decimal_places=2)
    to_score = models.DecimalField("note après", max_digits=5, decimal_places=2)
    from_feedback = models.TextField("retour avant", blank=True)
    after_publication = models.BooleanField("après publication", default=False)
    reason = models.TextField("motif", blank=True)
    author = _user_fk("auteur")
    created_at = models.DateTimeField("modifiée le", auto_now_add=True)

    class Meta:
        verbose_name = "modification d'une note"
        verbose_name_plural = "historique des notes"
        ordering = ["-created_at", "-pk"]

    def __str__(self):
        return f"{self.grade} : {self.from_score} → {self.to_score}"


class LessonCompletion(models.Model):
    """Leçon marquée comme étudiée par l'apprenant (PED-004). Repère personnel : sans effet sur les
    résultats, l'avancement de la promotion ni l'attestation."""

    enrollment = models.ForeignKey(
        "students.Enrollment",
        verbose_name="inscription",
        on_delete=models.CASCADE,
        related_name="lesson_completions",
    )
    module = models.ForeignKey(
        "catalog.Module",
        verbose_name="module",
        on_delete=models.CASCADE,
        related_name="lesson_completions",
    )
    topic = models.CharField("leçon", max_length=500, help_text="Intitulé au programme du module.")
    completed_at = models.DateTimeField("étudiée le", auto_now_add=True)

    class Meta:
        verbose_name = "leçon étudiée"
        verbose_name_plural = "leçons étudiées"
        constraints = [
            models.UniqueConstraint(
                fields=["enrollment", "module", "topic"], name="unique_lesson_completion"
            ),
        ]

    def __str__(self):
        return f"{self.enrollment} — {self.topic}"
