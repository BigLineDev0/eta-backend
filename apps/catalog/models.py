"""Catalogue : catégories, formations, programme et critères d'attestation (MODELE_DONNEES §4)."""

from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models

from common.choices import DeliveryMode
from common.fields import AmountField
from common.models import TimeStampedModel

from .choices import CourseFormat, CourseLevel, ProposalStatus, PublicationStatus


def validate_text_list(value):
    if not isinstance(value, list) or not all(isinstance(item, str) and item.strip() for item in value):
        raise ValidationError("Liste de textes non vides attendue.")


def validate_delivery_modes(value):
    if not isinstance(value, list) or not value:
        raise ValidationError("Indiquez au moins une modalité.")
    unknown = set(value) - set(DeliveryMode.values)
    if unknown or len(set(value)) != len(value):
        raise ValidationError(f"Modalités attendues : {', '.join(DeliveryMode.values)}, sans doublon.")


class Category(models.Model):
    """Filière du catalogue (brochure 2026-2027 : six filières). Les textes de présentation alimentent la
    page publique de la filière ; ils restent vides pour les anciennes catégories."""

    slug = models.SlugField("identifiant", unique=True)
    label = models.CharField("libellé", max_length=100)
    order = models.PositiveSmallIntegerField("ordre", default=0)
    code = models.CharField(
        "code de filière",
        max_length=6,
        blank=True,
        validators=[RegexValidator(r"^[A-Z]{2,6}$", "2 à 6 lettres majuscules, par exemple WEB.")],
        help_text="Numérote les attestations de la filière : ETA-WEB-2027-0001.",
    )
    icon = models.CharField("pictogramme", max_length=40, blank=True, help_text="Nom d'icône Lucide.")
    intro = models.TextField("présentation", max_length=1500, blank=True)
    objective = models.CharField("objectif", max_length=300, blank=True)
    audience = models.JSONField("pour qui", default=list, blank=True, validators=[validate_text_list])
    admission = models.JSONField("admission", default=list, blank=True, validators=[validate_text_list])
    outcomes = models.JSONField("débouchés", default=list, blank=True, validators=[validate_text_list])
    paths = models.JSONField(
        "parcours conseillés",
        default=list,
        blank=True,
        help_text="Liste de { title, steps } : les étapes reprennent l'intitulé des formations.",
    )
    tools = models.JSONField(
        "outils et technologies", default=list, blank=True, validators=[validate_text_list]
    )
    note = models.CharField(
        "mention", max_length=300, blank=True, help_text="Par exemple une règle propre à la filière."
    )

    class Meta:
        verbose_name = "filière"
        verbose_name_plural = "filières"
        ordering = ["order", "label"]
        constraints = [
            models.UniqueConstraint(
                fields=["code"], condition=~models.Q(code=""), name="category_code_unique_when_set"
            ),
        ]

    def __str__(self):
        return self.label


class Course(TimeStampedModel):
    """Offre de formation. Les tarifs sont des références publiques, modifiables ; les conditions
    réellement appliquées sont celles de chaque session, figées à la confirmation d'une inscription."""

    slug = models.SlugField("adresse publique", unique=True, max_length=120)
    code = models.CharField(
        "code",
        max_length=16,
        unique=True,
        validators=[
            RegexValidator(
                r"^[A-Z0-9]+(-[A-Z0-9]+)*$",
                "Lettres majuscules, chiffres et tirets, par exemple ETA-WEB-I01.",
            )
        ],
        help_text="Référence de la formation (ETA-WEB-I01). Les attestations sont numérotées par filière ; "
        "sans code de filière, par ce code.",
    )
    title = models.CharField("intitulé", max_length=160)
    category = models.ForeignKey(
        Category, verbose_name="catégorie", on_delete=models.PROTECT, related_name="courses"
    )
    summary = models.TextField("résumé", blank=True)
    description = models.TextField("description", blank=True)
    icon = models.CharField(
        "pictogramme", max_length=40, blank=True, help_text="Nom d'icône Lucide (code, monitor…)."
    )
    format = models.CharField("format", max_length=16, choices=CourseFormat.choices, blank=True)
    level = models.CharField("niveau", max_length=24, choices=CourseLevel.choices, blank=True)
    hours = models.PositiveSmallIntegerField(
        "volume horaire", null=True, blank=True, validators=[MinValueValidator(1), MaxValueValidator(2000)]
    )
    duration_label = models.CharField(
        "durée", max_length=80, blank=True, help_text="Par exemple « 3 à 4 mois »."
    )
    delivery_modes = models.JSONField("modalités", default=list, validators=[validate_delivery_modes])
    objectives = models.JSONField("objectifs", default=list, blank=True, validators=[validate_text_list])
    skills = models.JSONField("compétences visées", default=list, blank=True, validators=[validate_text_list])
    audience = models.JSONField("public visé", default=list, blank=True, validators=[validate_text_list])
    prerequisites = models.JSONField("prérequis", default=list, blank=True, validators=[validate_text_list])
    outcomes = models.JSONField("débouchés", default=list, blank=True, validators=[validate_text_list])
    image = models.ImageField("visuel", upload_to="catalog/courses/", blank=True)
    image_alt = models.CharField("texte alternatif du visuel", max_length=200, blank=True)
    image_position = models.CharField(
        "cadrage du visuel",
        max_length=40,
        blank=True,
        help_text="Valeur CSS object-position, par exemple « center 30% ».",
    )
    featured = models.BooleanField("mise en avant sur l'accueil", default=False)
    order = models.PositiveSmallIntegerField("ordre d'affichage", default=0)
    reference_registration_fee = AmountField(
        "frais d'inscription de référence (FCFA)",
        null=True,
        blank=True,
        help_text="Vide : « Tarif communiqué sur demande ».",
    )
    reference_monthly_fee = AmountField("mensualité de référence (FCFA)", null=True, blank=True)
    publication_status = models.CharField(
        "publication", max_length=16, choices=PublicationStatus.choices, default=PublicationStatus.DRAFT
    )
    published_at = models.DateTimeField("publiée le", null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="créée par",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )

    class Meta:
        verbose_name = "formation"
        verbose_name_plural = "formations"
        ordering = ["order", "title"]
        indexes = [models.Index(fields=["publication_status", "order"], name="course_status_order_idx")]
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(reference_registration_fee__isnull=True, reference_monthly_fee__isnull=True)
                    | models.Q(reference_registration_fee__isnull=False, reference_monthly_fee__isnull=False)
                ),
                name="course_reference_fees_together",
                violation_error_message="Renseignez les deux tarifs de référence, ou aucun.",
            ),
        ]

    def __str__(self):
        return self.title

    @property
    def is_public(self) -> bool:
        return self.publication_status == PublicationStatus.PUBLISHED

    @property
    def has_reference_pricing(self) -> bool:
        return self.reference_registration_fee is not None and self.reference_monthly_fee is not None


class Module(models.Model):
    """Module du programme. Les séquences et leçons sont regroupées dans `topics` au MVP."""

    course = models.ForeignKey(
        Course, verbose_name="formation", on_delete=models.CASCADE, related_name="modules"
    )
    order = models.PositiveSmallIntegerField("ordre")
    title = models.CharField("intitulé", max_length=160)
    summary = models.TextField("résumé", blank=True)
    topics = models.JSONField("notions abordées", default=list, blank=True, validators=[validate_text_list])
    duration_label = models.CharField("durée", max_length=80, blank=True)

    class Meta:
        verbose_name = "module"
        verbose_name_plural = "modules du programme"
        ordering = ["course", "order"]
        constraints = [models.UniqueConstraint(fields=["course", "order"], name="unique_module_order")]

    def __str__(self):
        return f"{self.order}. {self.title}"


class CertificationCriteria(TimeStampedModel):
    """Conditions d'obtention de l'attestation (ATT-001). La validation humaine est toujours exigée.

    Aucun seuil n'est fixé par défaut : ils sont à définir par l'académie pour chaque formation.
    """

    course = models.OneToOneField(
        Course, verbose_name="formation", on_delete=models.CASCADE, related_name="certification_criteria"
    )
    min_attendance_rate = models.DecimalField(
        "taux d'assiduité minimal",
        max_digits=3,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0")), MaxValueValidator(Decimal("1"))],
        help_text="Entre 0 et 1 (0,80 = 80 %). Vide : pas de seuil.",
    )
    require_mandatory_assignments = models.BooleanField("devoirs obligatoires rendus", default=True)
    min_average = models.DecimalField(
        "moyenne minimale (sur 20)",
        max_digits=4,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0")), MaxValueValidator(Decimal("20"))],
    )
    require_program_completion = models.BooleanField("programme terminé", default=True)
    document_label = models.CharField(
        "intitulé du document",
        max_length=80,
        default="Attestation de réussite",
        help_text="Titre de l'attestation de réussite. Charte §20.2 : ni « diplôme » ni « certification ».",
    )

    class Meta:
        verbose_name = "critères d'attestation"
        verbose_name_plural = "critères d'attestation"

    def __str__(self):
        return f"Critères — {self.course}"

    def clean(self):
        super().clean()
        label = self.document_label.lower()
        if "diplôme" in label or "diplome" in label or "certification" in label:
            raise ValidationError({"document_label": "N'employez ni « diplôme » ni « certification »."})


class CourseProposal(TimeStampedModel):
    """Modification du contenu d'une formation proposée par un formateur qui l'enseigne.

    Rien ne change sur la formation tant que le responsable ou l'administrateur n'a pas accepté :
    le formateur propose, il ne publie pas (décision du 17/12/2026). `changes` contient les champs de la
    fiche (`fields`) et les modules (`modules`, avec `id` pour un module existant, sans `id` pour un
    nouveau) ; `original`, les valeurs au moment de la proposition, pour détecter un conflit.
    """

    course = models.ForeignKey(
        Course, verbose_name="formation", on_delete=models.PROTECT, related_name="proposals"
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name="auteur", on_delete=models.PROTECT, related_name="+"
    )
    status = models.CharField(
        "statut", max_length=12, choices=ProposalStatus.choices, default=ProposalStatus.PENDING
    )
    message = models.TextField("message pour la relecture", max_length=2000, blank=True)
    changes = models.JSONField("modifications proposées", default=dict)
    original = models.JSONField("valeurs d'origine", default=dict)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="relue par",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    reviewed_at = models.DateTimeField("relue le", null=True, blank=True)
    review_note = models.TextField("réponse", max_length=2000, blank=True)

    class Meta:
        verbose_name = "proposition de contenu"
        verbose_name_plural = "propositions de contenu"
        ordering = ["-created_at", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["course", "author"],
                condition=models.Q(status="pending"),
                name="one_pending_proposal_per_author",
            )
        ]

    def __str__(self):
        return f"{self.course} · {self.author}"
