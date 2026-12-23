"""Sessions, promotions, salles et affectations des formateurs (MODELE_DONNEES §5)."""

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils import timezone

from apps.catalog.choices import ModuleProgress
from common.choices import DeliveryMode
from common.fields import AmountField
from common.models import TimeStampedModel

from .choices import STARTED_STATUSES, CohortStatus, RegistrationFeeDue, SessionStatus, TrainerRole


def validate_weekdays(value):
    if not isinstance(value, list) or any(not isinstance(day, int) or not 0 <= day <= 6 for day in value):
        raise ValidationError("Jours attendus : entiers de 0 (lundi) à 6 (dimanche).")
    if len(set(value)) != len(value):
        raise ValidationError("Chaque jour ne doit apparaître qu'une fois.")


def validate_other_fees(value):
    if not isinstance(value, list):
        raise ValidationError("Liste attendue.")
    for item in value:
        amount = item.get("amount") if isinstance(item, dict) else None
        if (
            not isinstance(item, dict)
            or set(item) != {"label", "amount"}
            or not str(item["label"]).strip()
            or not isinstance(amount, int)
            or amount < 0
        ):
            raise ValidationError("Chaque frais : {« label » : texte, « amount » : entier positif en FCFA}.")


class Room(TimeStampedModel):
    name = models.CharField("nom", max_length=80, unique=True)
    capacity = models.PositiveSmallIntegerField("capacité", null=True, blank=True)
    is_active = models.BooleanField("disponible", default=True)

    class Meta:
        verbose_name = "salle"
        verbose_name_plural = "salles"
        ordering = ["name"]

    def __str__(self):
        return self.name


class Session(TimeStampedModel):
    """Occurrence datée d'une formation, avec ses conditions commerciales (FOR-004, FOR-005)."""

    course = models.ForeignKey(
        "catalog.Course", verbose_name="formation", on_delete=models.PROTECT, related_name="sessions"
    )
    label = models.CharField("libellé", max_length=120, help_text="Par exemple « Session d'automne 2026 ».")
    start_date = models.DateField("début")
    end_date = models.DateField("fin")
    delivery_mode = models.CharField("modalité", max_length=16, choices=DeliveryMode.choices)
    capacity = models.PositiveSmallIntegerField("capacité", null=True, blank=True)
    status = models.CharField(
        "statut", max_length=16, choices=SessionStatus.choices, default=SessionStatus.DRAFT
    )
    registration_open = models.BooleanField("préinscriptions ouvertes", default=False)

    # Conditions commerciales : préremplies depuis la formation, figées dans chaque inscription confirmée.
    registration_fee = AmountField("frais d'inscription (FCFA)", null=True, blank=True)
    monthly_fee = AmountField("mensualité (FCFA)", null=True, blank=True)
    installments_count = models.PositiveSmallIntegerField("nombre de mensualités", null=True, blank=True)
    first_installment_date = models.DateField("première mensualité", null=True, blank=True)
    registration_fee_due = models.CharField(
        "échéance des frais d'inscription",
        max_length=16,
        choices=RegistrationFeeDue.choices,
        default=RegistrationFeeDue.ON_CONFIRMATION,
    )
    partial_payment_allowed = models.BooleanField("paiements partiels acceptés", default=True)
    other_fees = models.JSONField("autres frais", default=list, blank=True, validators=[validate_other_fees])

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="créée par",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )

    class Meta:
        verbose_name = "session"
        verbose_name_plural = "sessions"
        ordering = ["-start_date", "course__title"]
        indexes = [models.Index(fields=["status", "registration_open"], name="session_open_idx")]
        constraints = [
            models.CheckConstraint(
                condition=Q(end_date__gte=models.F("start_date")),
                name="session_end_after_start",
                violation_error_message="La date de fin doit suivre la date de début.",
            ),
        ]

    def __str__(self):
        return f"{self.course} — {self.label}"

    @property
    def has_started(self) -> bool:
        return self.status in STARTED_STATUSES

    @property
    def is_open_for_registration(self) -> bool:
        return self.status == SessionStatus.PUBLISHED and self.registration_open and self.course.is_public

    def clean(self):
        super().clean()
        errors = {}
        if self.start_date and self.end_date and self.end_date < self.start_date:
            errors["end_date"] = "La date de fin doit suivre la date de début."
        if self.course_id and self.delivery_mode and self.delivery_mode not in self.course.delivery_modes:
            errors["delivery_mode"] = "Cette modalité n'est pas proposée pour cette formation."
        if self.installments_count and not self.first_installment_date:
            errors["first_installment_date"] = "Indiquez la date de la première mensualité."
        if errors:
            raise ValidationError(errors)


class Cohort(TimeStampedModel):
    """Groupe d'apprenants d'une session : exactement un par session (décision du 22/12/2026).

    Créé avec la session, il porte l'organisation (salle, rythme, formateurs, avancement) et sert de
    rattachement aux séances, devoirs, notes, annonces et attestations. L'interface dit « session ».
    """

    session = models.ForeignKey(
        Session, verbose_name="session", on_delete=models.PROTECT, related_name="cohorts"
    )
    name = models.CharField(
        "nom", max_length=120, help_text="Par exemple « Développement Web · Promotion B »."
    )
    short_name = models.CharField(
        "nom court", max_length=40, blank=True, help_text="Par exemple « Dev Web B »."
    )
    room = models.ForeignKey(
        Room,
        verbose_name="salle habituelle",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="cohorts",
    )
    weekdays = models.JSONField("jours habituels", default=list, blank=True, validators=[validate_weekdays])
    start_time = models.TimeField("heure de début", null=True, blank=True)
    end_time = models.TimeField("heure de fin", null=True, blank=True)
    capacity = models.PositiveSmallIntegerField("capacité", null=True, blank=True)
    status = models.CharField(
        "statut", max_length=16, choices=CohortStatus.choices, default=CohortStatus.ACTIVE
    )
    closed_at = models.DateTimeField("clôturée le", null=True, blank=True)
    closed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="clôturée par",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )

    class Meta:
        verbose_name = "promotion"
        verbose_name_plural = "promotions"
        ordering = ["-session__start_date", "name"]
        constraints = [
            models.UniqueConstraint(fields=["session", "name"], name="unique_cohort_name_per_session"),
            models.UniqueConstraint(
                fields=["session"],
                name="one_cohort_per_session",
                violation_error_message="Cette session a déjà son groupe d'apprenants.",
            ),
            models.CheckConstraint(
                condition=Q(start_time__isnull=True)
                | Q(end_time__isnull=True)
                | Q(end_time__gt=models.F("start_time")),
                name="cohort_end_time_after_start",
                violation_error_message="L'heure de fin doit suivre l'heure de début.",
            ),
        ]

    def __str__(self):
        return self.name

    def clean(self):
        super().clean()
        if self.start_time and self.end_time and self.end_time <= self.start_time:
            raise ValidationError({"end_time": "L'heure de fin doit suivre l'heure de début."})


class CohortTrainerQuerySet(models.QuerySet):
    def active(self, on=None):
        """Affectations en cours ou à venir (sans fin, ou finissant après la date donnée)."""
        on = on or timezone.localdate()
        return self.filter(Q(end_date__isnull=True) | Q(end_date__gte=on))


class CohortTrainer(TimeStampedModel):
    """Affectation d'un formateur à une promotion (FOR-007)."""

    cohort = models.ForeignKey(
        Cohort, verbose_name="promotion", on_delete=models.CASCADE, related_name="assignments"
    )
    trainer = models.ForeignKey(
        "accounts.TrainerProfile",
        verbose_name="formateur",
        on_delete=models.PROTECT,
        related_name="assignments",
    )
    role = models.CharField("rôle", max_length=16, choices=TrainerRole.choices, default=TrainerRole.LEAD)
    start_date = models.DateField("début")
    end_date = models.DateField("fin", null=True, blank=True)

    objects = CohortTrainerQuerySet.as_manager()

    class Meta:
        verbose_name = "affectation d'un formateur"
        verbose_name_plural = "affectations des formateurs"
        ordering = ["cohort", "role", "start_date"]
        constraints = [
            # Un seul formateur principal en cours par promotion (REGLES_METIER §3.3).
            models.UniqueConstraint(
                fields=["cohort"],
                condition=Q(role=TrainerRole.LEAD, end_date__isnull=True),
                name="one_open_lead_per_cohort",
                violation_error_message="Cette session a déjà un formateur principal en cours.",
            ),
            models.CheckConstraint(
                condition=Q(end_date__isnull=True) | Q(end_date__gte=models.F("start_date")),
                name="assignment_end_after_start",
            ),
        ]

    def __str__(self):
        return f"{self.trainer.user} — {self.cohort} ({self.get_role_display()})"


class CohortModule(models.Model):
    """Avancement d'un module du programme dans une promotion."""

    cohort = models.ForeignKey(
        Cohort, verbose_name="promotion", on_delete=models.CASCADE, related_name="module_progress"
    )
    module = models.ForeignKey(
        "catalog.Module", verbose_name="module", on_delete=models.PROTECT, related_name="cohort_progress"
    )
    status = models.CharField(
        "état", max_length=16, choices=ModuleProgress.choices, default=ModuleProgress.PLANNED
    )
    started_at = models.DateField("commencé le", null=True, blank=True)
    done_at = models.DateField("terminé le", null=True, blank=True)

    class Meta:
        verbose_name = "avancement d'un module"
        verbose_name_plural = "avancement du programme"
        ordering = ["cohort", "module__order"]
        constraints = [models.UniqueConstraint(fields=["cohort", "module"], name="unique_cohort_module")]

    def __str__(self):
        return f"{self.cohort} — {self.module} : {self.get_status_display()}"
