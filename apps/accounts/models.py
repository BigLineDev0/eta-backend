"""Comptes utilisateurs et profil formateur (MODELE_DONNEES §3)."""

from django.conf import settings
from django.contrib.auth.models import AbstractBaseUser, PermissionsMixin
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models
from django.utils import timezone
from django.utils.functional import cached_property

from common.models import TimeStampedModel

from .choices import Role, StaffFunction, TrainerStatus, UserKind
from .managers import UserManager
from .rights import capabilities_for

# Page d'arrivée de chaque espace dans le frontend (frontend/src/config/routes.js).
HOME_LEARNER = "/espace/apprenant"
HOME_TRAINER = "/espace/formateur"
HOME_TEAM = "/espace/equipe"
HOME_STEERING = "/espace/equipe/pilotage"

phone_validator = RegexValidator(
    regex=r"^\+?[0-9][0-9 .-]{6,18}[0-9]$",
    message="Numéro invalide. Exemple : +221 77 000 00 00.",
)


class User(AbstractBaseUser, PermissionsMixin, TimeStampedModel):
    """Utilisateur de la plateforme.

    - `kind` fixe l'espace (apprenant, formateur, équipe) ; il n'est jamais modifiable par
      l'utilisateur lui-même.
    - Les fonctions du personnel sont les groupes Django `pedagogy`, `finance`, `admin`,
      `direction` (cumulables, réservés à `kind = staff`).
    - `is_staff` / `is_superuser` ne donnent accès qu'à l'administration technique Django.
    """

    email = models.EmailField("adresse e-mail", unique=True)
    first_name = models.CharField("prénom", max_length=150)
    last_name = models.CharField("nom", max_length=150)
    phone = models.CharField("téléphone", max_length=32, blank=True, validators=[phone_validator])
    photo = models.ImageField("photo", upload_to="accounts/photos/", blank=True)
    kind = models.CharField("type de compte", max_length=16, choices=UserKind.choices)

    is_active = models.BooleanField(
        "compte actif",
        default=True,
        help_text="Décocher pour désactiver le compte au lieu de le supprimer.",
    )
    is_staff = models.BooleanField(
        "accès à l'administration technique",
        default=False,
        help_text="Réservé à l'administration technique de la plateforme.",
    )
    must_set_password = models.BooleanField(
        "mot de passe à définir",
        default=False,
        help_text="Vrai tant que l'utilisateur n'a pas défini son mot de passe via le lien d'invitation.",
    )
    deactivated_at = models.DateTimeField("désactivé le", null=True, blank=True)
    deactivated_by = models.ForeignKey(
        "self",
        verbose_name="désactivé par",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )

    objects = UserManager()

    USERNAME_FIELD = "email"
    EMAIL_FIELD = "email"
    REQUIRED_FIELDS = ["first_name", "last_name"]

    class Meta:
        verbose_name = "utilisateur"
        verbose_name_plural = "utilisateurs"
        ordering = ["last_name", "first_name"]
        indexes = [models.Index(fields=["kind", "is_active"], name="user_kind_active_idx")]

    def __str__(self):
        return self.get_full_name() or self.email

    def clean(self):
        super().clean()
        self.email = self.__class__.objects.normalize_email(self.email).lower()
        if self.email:
            duplicate = self.__class__.objects.filter(email__iexact=self.email).exclude(pk=self.pk)
            if duplicate.exists():
                raise ValidationError({"email": "Un compte existe déjà avec cette adresse e-mail."})

    def save(self, *args, **kwargs):
        if self.email:
            self.email = self.email.strip().lower()
        super().save(*args, **kwargs)

    def get_full_name(self):
        return f"{self.first_name} {self.last_name}".strip()

    def get_short_name(self):
        return self.first_name

    @property
    def functions(self) -> list[str]:
        """Codes des fonctions du personnel détenues (vide pour un apprenant ou un formateur)."""
        if self.kind != UserKind.STAFF:
            return []
        codes = set(StaffFunction.values)
        return sorted(name for name in self.groups.values_list("name", flat=True) if name in codes)

    def has_function(self, code: str) -> bool:
        return code in self.functions

    @property
    def role(self) -> str | None:
        """Rôle de la plateforme (`Role`), déduit du type de compte et des blocs de droits.

        Un compte de l'équipe sans aucun bloc n'a pas de rôle : il n'ouvre aucun module.
        """
        if self.kind == UserKind.STUDENT:
            return Role.STUDENT
        if self.kind == UserKind.TRAINER:
            return Role.TRAINER
        functions = self.functions
        if StaffFunction.ADMIN in functions:
            return Role.ADMIN
        return Role.MANAGER if functions else None

    @cached_property
    def capabilities(self) -> frozenset[str]:
        """Droits d'équipe calculés à partir des fonctions (voir `rights.py`)."""
        return capabilities_for(self.functions) if self.is_active else frozenset()

    def has_capability(self, code: str) -> bool:
        return code in self.capabilities

    def invalidate_rights_cache(self):
        self.__dict__.pop("capabilities", None)

    @property
    def home(self) -> str:
        """Page d'arrivée après connexion. L'administrateur (direction) arrive sur la vue globale."""
        if self.kind == UserKind.STUDENT:
            return HOME_LEARNER
        if self.kind == UserKind.TRAINER:
            return HOME_TRAINER
        if self.role == Role.ADMIN:
            return HOME_STEERING
        return HOME_TEAM

    def mark_deactivated(self, by=None):
        self.is_active = False
        self.deactivated_at = timezone.now()
        self.deactivated_by = by


class TrainerProfileQuerySet(models.QuerySet):
    def current(self):
        """Profils des comptes encore formateurs (un profil reste, inactif, après un changement de rôle)."""
        return self.filter(user__kind=UserKind.TRAINER)


class TrainerProfile(TimeStampedModel):
    """Informations propres aux formateurs (FOR-006)."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        verbose_name="formateur",
        on_delete=models.CASCADE,
        related_name="trainer_profile",
        limit_choices_to={"kind": UserKind.TRAINER},
    )
    specialties = models.CharField(
        "spécialités", max_length=255, blank=True, help_text="Séparées par des virgules."
    )
    skills = models.TextField("compétences", blank=True)
    bio = models.TextField("présentation", blank=True)
    availability_note = models.TextField(
        "disponibilités", blank=True, help_text="Déclaratif : aucun moteur d'agenda à ce stade."
    )
    status = models.CharField(
        "statut", max_length=16, choices=TrainerStatus.choices, default=TrainerStatus.ACTIVE
    )

    objects = TrainerProfileQuerySet.as_manager()

    class Meta:
        verbose_name = "profil formateur"
        verbose_name_plural = "profils formateurs"

    def __str__(self):
        return f"Profil formateur — {self.user}"

    def clean(self):
        super().clean()
        if self.user_id and self.user.kind != UserKind.TRAINER and self.status == TrainerStatus.ACTIVE:
            raise ValidationError({"user": "Ce compte n'est pas un compte formateur."})
