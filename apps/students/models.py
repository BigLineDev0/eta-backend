"""Dossiers apprenants, inscriptions et historique des changements (MODELE_DONNEES §7).

Les statuts ne s'écrivent que par les services (`services.py`), qui appliquent les règles de
REGLES_METIER §3 et tiennent l'historique (`EnrollmentStatusChange`) et le journal d'audit.
Nom, e-mail et téléphone ne sont pas dupliqués : ils restent dans le compte (`User`).
"""

from django.conf import settings
from django.db import models
from django.db.models import Q

from apps.admissions.choices import LearnerLevel, LearnerSituation
from common.fields import AmountField
from common.models import TimeStampedModel
from common.storage import private_storage

from .choices import SEAT_STATUSES, ChangeField, DocumentKind, EnrollmentStatus, ParticipationStatus


class StudentProfile(TimeStampedModel):
    """Dossier apprenant (APP-001)."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        verbose_name="compte",
        on_delete=models.PROTECT,
        related_name="student_profile",
    )
    reference = models.CharField("référence", max_length=20, unique=True, editable=False)
    city = models.CharField("ville", max_length=80, blank=True)
    situation = models.CharField("situation", max_length=20, choices=LearnerSituation.choices, blank=True)
    level = models.CharField("niveau", max_length=12, choices=LearnerLevel.choices, blank=True)
    origin_lead = models.ForeignKey(
        "admissions.Lead",
        verbose_name="demande d'origine",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    internal_note = models.TextField(
        "note interne", blank=True, help_text="Visible des seules fonctions pédagogie et finances."
    )

    class Meta:
        verbose_name = "dossier apprenant"
        verbose_name_plural = "dossiers apprenants"
        ordering = ["user__last_name", "user__first_name", "pk"]

    def __str__(self):
        return f"{self.reference} — {self.user.get_full_name()}"


class Enrollment(TimeStampedModel):
    """Inscription d'un apprenant à une session, avec ses conditions figées à la confirmation."""

    SEAT_STATUSES = SEAT_STATUSES

    student = models.ForeignKey(
        StudentProfile, verbose_name="apprenant", on_delete=models.PROTECT, related_name="enrollments"
    )
    session = models.ForeignKey(
        "cohorts.Session", verbose_name="session", on_delete=models.PROTECT, related_name="enrollments"
    )
    cohort = models.ForeignKey(
        "cohorts.Cohort",
        verbose_name="promotion",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="enrollments",
    )
    status = models.CharField(
        "statut",
        max_length=12,
        choices=EnrollmentStatus.choices,
        default=EnrollmentStatus.PENDING,
        db_index=True,
    )
    participation_status = models.CharField(
        "participation",
        max_length=24,
        choices=ParticipationStatus.choices,
        default=ParticipationStatus.NORMAL,
        db_index=True,
    )

    # Conditions figées à la confirmation (CDC §7.1) : copiées de la session, jamais recalculées.
    registration_fee = AmountField("frais d'inscription (FCFA)", null=True, blank=True)
    monthly_fee = AmountField("mensualité (FCFA)", null=True, blank=True)
    installments_count = models.PositiveSmallIntegerField("nombre de mensualités", null=True, blank=True)
    first_installment_date = models.DateField("première mensualité", null=True, blank=True)
    registration_fee_due = models.CharField("échéance des frais d'inscription", max_length=16, blank=True)
    partial_payment_allowed = models.BooleanField("paiements partiels acceptés", null=True, blank=True)
    other_fees = models.JSONField("autres frais", default=list, blank=True)
    # Réduction (FIN-002) : accordée par le module finances.
    discount_amount = AmountField("réduction (FCFA)", default=0)
    discount_reason = models.TextField("motif de la réduction", blank=True)

    confirmed_at = models.DateTimeField("confirmée le", null=True, blank=True)
    confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="confirmée par",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )
    ended_at = models.DateField("fin le", null=True, blank=True)
    # Motif de fin (liste du CDC §10.5) : renseigné par le module de suivi lors d'un abandon confirmé.
    end_reason = models.CharField("motif de fin", max_length=40, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="créée par",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )

    class Meta:
        verbose_name = "inscription"
        verbose_name_plural = "inscriptions"
        ordering = ["-created_at", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["student", "session"],
                condition=~Q(status=EnrollmentStatus.CANCELLED),
                name="unique_live_enrollment_per_session",
                violation_error_message="Cet apprenant est déjà inscrit à cette session.",
            ),
        ]

    def __str__(self):
        return f"{self.student.user.get_full_name()} — {self.session}"


class EnrollmentStatusChange(models.Model):
    """Historique des changements d'une inscription (ADM-009). Jamais modifié ni supprimé."""

    enrollment = models.ForeignKey(
        Enrollment, verbose_name="inscription", on_delete=models.PROTECT, related_name="changes"
    )
    field = models.CharField("champ", max_length=24, choices=ChangeField.choices)
    from_value = models.CharField("ancienne valeur", max_length=120, blank=True)
    to_value = models.CharField("nouvelle valeur", max_length=120, blank=True)
    reason = models.TextField("motif", blank=True)
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="auteur",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )
    created_at = models.DateTimeField("le", auto_now_add=True)

    class Meta:
        verbose_name = "changement d'inscription"
        verbose_name_plural = "changements d'inscription"
        ordering = ["-created_at", "-pk"]

    def __str__(self):
        return f"{self.get_field_display()} : {self.from_value} → {self.to_value}"


class StudentDocument(models.Model):
    """Pièce d'une candidature, puis du dossier apprenant une fois la demande convertie (ADM-005, APP-006).

    Fichier privé, transmis par une vue qui vérifie les droits. Un document retiré disparaît des écrans ;
    le fichier, l'auteur et le motif du retrait restent enregistrés.
    """

    student = models.ForeignKey(
        StudentProfile,
        verbose_name="dossier apprenant",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="documents",
    )
    lead = models.ForeignKey(
        "admissions.Lead",
        verbose_name="demande",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="documents",
    )
    kind = models.CharField("type", max_length=16, choices=DocumentKind.choices)
    title = models.CharField("intitulé", max_length=160)
    file = models.FileField(
        "fichier", upload_to="students/documents/%Y/%m/", storage=private_storage, max_length=255
    )
    file_size = models.PositiveIntegerField("taille (octets)")
    shared_with_student = models.BooleanField(
        "visible de l'apprenant", default=False, help_text="L'apprenant peut le consulter et le télécharger."
    )
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="ajouté par",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )
    created_at = models.DateTimeField("ajouté le", auto_now_add=True)
    removed_at = models.DateTimeField("retiré le", null=True, blank=True)

    class Meta:
        verbose_name = "document du dossier"
        verbose_name_plural = "documents des dossiers"
        ordering = ["-created_at", "-pk"]
        constraints = [
            models.CheckConstraint(
                condition=Q(student__isnull=False) | Q(lead__isnull=False),
                name="document_has_owner",
                violation_error_message="Un document appartient à une demande ou à un dossier.",
            ),
        ]

    def __str__(self):
        return self.title
