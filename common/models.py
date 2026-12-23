"""Modèles transverses : horodatage, journal d'audit, numérotation, paramètres (MODELE_DONNEES §2)."""

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models

from .choices import EmailKind


class TimeStampedModel(models.Model):
    """Base abstraite : date de création et de dernière modification."""

    created_at = models.DateTimeField("créé le", auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField("modifié le", auto_now=True)

    class Meta:
        abstract = True


# --- Journal d'audit ---------------------------------------------------------------


class ImmutableRecordError(Exception):
    """Levée lors d'une tentative de modification ou de suppression d'une entrée du journal."""


class AuditLogQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ImmutableRecordError("Le journal d'audit ne peut pas être modifié.")

    def delete(self):
        raise ImmutableRecordError("Le journal d'audit ne peut pas être supprimé.")


class AuditSource(models.TextChoices):
    WEB = "web", "Application web"
    ADMIN = "admin", "Administration Django"
    COMMAND = "command", "Commande planifiée"
    # « assistant » sera ajouté avec le futur assistant IA (ARCHITECTURE_TECHNIQUE §10).


class AuditLog(models.Model):
    """Trace d'une opération sensible (REGLES_METIER §9). Écrite une fois, jamais modifiée."""

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="auteur",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="audit_entries",
        help_text="Vide pour une action du système (commande planifiée).",
    )
    source = models.CharField("origine", max_length=16, choices=AuditSource.choices)
    action = models.CharField("action", max_length=64, help_text="Code stable, par exemple payment.cancel.")
    target_type = models.CharField("type d'objet", max_length=64, blank=True)
    target_id = models.PositiveBigIntegerField("identifiant de l'objet", null=True, blank=True)
    target_label = models.CharField("objet", max_length=255, blank=True)
    before = models.JSONField("avant", null=True, blank=True)
    after = models.JSONField("après", null=True, blank=True)
    reason = models.TextField("motif", blank=True)
    ip_address = models.GenericIPAddressField("adresse IP", null=True, blank=True)
    created_at = models.DateTimeField("date", auto_now_add=True)

    objects = AuditLogQuerySet.as_manager()

    class Meta:
        verbose_name = "entrée du journal d'audit"
        verbose_name_plural = "journal d'audit"
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["target_type", "target_id"], name="audit_target_idx"),
            models.Index(fields=["actor", "created_at"], name="audit_actor_idx"),
        ]

    def __str__(self):
        return f"{self.created_at:%Y-%m-%d %H:%M} · {self.action} · {self.target_label}"

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise ImmutableRecordError("Le journal d'audit ne peut pas être modifié.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ImmutableRecordError("Le journal d'audit ne peut pas être supprimé.")


# --- Numérotation -------------------------------------------------------------------


class DocumentSequence(models.Model):
    """Compteur annuel des références lisibles (DEM-2026-0001, REC-2026-00001…).

    Ne pas utiliser directement : passer par `common.sequences.next_number`.
    """

    name = models.CharField("séquence", max_length=64)
    year = models.PositiveSmallIntegerField("année")
    last_value = models.PositiveIntegerField("dernière valeur", default=0)

    class Meta:
        verbose_name = "séquence de numérotation"
        verbose_name_plural = "séquences de numérotation"
        constraints = [
            models.UniqueConstraint(fields=["name", "year"], name="unique_sequence_per_year"),
        ]

    def __str__(self):
        return f"{self.name} {self.year} : {self.last_value}"


# --- Paramètres de l'académie ----------------------------------------------------------


class AcademySettings(TimeStampedModel):
    """Paramètres modifiables par l'administration (une seule ligne, identifiant 1).

    Les coordonnées restent vides tant qu'elles n'ont pas été communiquées : elles ne sont
    jamais inventées.
    """

    SINGLETON_ID = 1

    due_soon_days = models.PositiveSmallIntegerField(
        "délai « à régler bientôt » (jours)",
        default=10,
        help_text="Une échéance passe à « À régler bientôt » ce nombre de jours avant sa date.",
    )
    payment_verification_required = models.BooleanField(
        "vérification des paiements par une seconde personne",
        default=False,
        help_text="Si activé, un paiement saisi reste « À vérifier » jusqu'à sa validation.",
    )
    max_upload_mb = models.PositiveSmallIntegerField(
        "taille maximale d'un fichier (Mo)",
        default=10,
        validators=[MinValueValidator(1)],
    )
    official_email = models.EmailField("e-mail officiel", blank=True)
    official_phone = models.CharField("téléphone officiel", max_length=32, blank=True)
    secondary_phone = models.CharField("second téléphone", max_length=32, blank=True)
    address = models.TextField("adresse", blank=True)
    # Site public (WEB-001) : horaires, réseaux sociaux et vidéo de présentation. Vides : non affichés.
    opening_hours = models.CharField("horaires d'accueil", max_length=80, blank=True)
    facebook_url = models.URLField("page Facebook", blank=True)
    instagram_url = models.URLField("compte Instagram", blank=True)
    whatsapp_url = models.URLField("lien WhatsApp", blank=True)
    youtube_url = models.URLField("chaîne YouTube", blank=True)
    presentation_video_id = models.CharField(
        "vidéo de présentation (identifiant YouTube)",
        max_length=11,
        blank=True,
        validators=[RegexValidator(r"^[A-Za-z0-9_-]{11}$", "Identifiant YouTube de 11 caractères.")],
    )
    # Canaux d'envoi (COM-005) : e-mails automatiques choisis par l'administration.
    email_lead_acknowledgment = models.BooleanField(
        "accusé de réception des préinscriptions",
        default=True,
        help_text="Le candidat reçoit le numéro de sa demande. Ce n'est pas une admission.",
    )
    lead_alert_email = models.EmailField(
        "adresse prévenue des nouvelles préinscriptions",
        blank=True,
        help_text="Vide : aucun e-mail à l'équipe, la demande reste visible dans la plateforme.",
    )
    email_admission_decisions = models.BooleanField(
        "e-mail des décisions d'admission",
        default=True,
        help_text="Acceptée, en liste d'attente ou non retenue. Le commentaire interne n'est jamais repris.",
    )
    email_enrollment_updates = models.BooleanField(
        "e-mail d'inscription enregistrée et confirmée", default=True
    )
    email_notification_kinds = models.JSONField(
        "notifications aussi envoyées par e-mail",
        default=list,
        blank=True,
        help_text="Types de notifications de la plateforme copiés par e-mail à leur destinataire.",
    )
    # Rappels de paiement automatiques et envoi des documents (décision du 23/12/2026).
    payment_reminders_enabled = models.BooleanField(
        "rappels de paiement automatiques",
        default=True,
        help_text="Un rappel avant chaque échéance, puis un second en cas de retard (e-mail et espace "
        "apprenant), une seule fois chacun.",
    )
    reminder_days_before = models.PositiveSmallIntegerField(
        "premier rappel : jours avant l'échéance",
        default=3,
        validators=[MinValueValidator(1), MaxValueValidator(30)],
    )
    overdue_reminder_days = models.PositiveSmallIntegerField(
        "second rappel : jours de retard",
        default=5,
        validators=[MinValueValidator(1), MaxValueValidator(60)],
    )
    email_receipts = models.BooleanField(
        "envoi automatique des reçus",
        default=True,
        help_text="Le reçu (PDF) part par e-mail à l'apprenant dès que le paiement est validé.",
    )
    email_certificates = models.BooleanField(
        "envoi automatique des attestations",
        default=True,
        help_text="L'attestation (PDF) part par e-mail à l'apprenant dès sa délivrance.",
    )
    reminders_last_run_at = models.DateTimeField(
        "dernier passage des rappels", null=True, blank=True, editable=False
    )

    class Meta:
        verbose_name = "paramètres de l'académie"
        verbose_name_plural = "paramètres de l'académie"
        constraints = [
            models.CheckConstraint(condition=models.Q(id=1), name="academy_settings_singleton"),
        ]

    def __str__(self):
        return "Paramètres de l'académie"

    def save(self, *args, **kwargs):
        self.pk = self.SINGLETON_ID
        if self.created_at is None:
            # Nouvelle instance enregistrée par-dessus la ligne existante : on garde sa date de création.
            existing = type(self).objects.filter(pk=self.pk).values_list("created_at", flat=True).first()
            if existing is not None:
                self.created_at = existing
                self._state.adding = False
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ImmutableRecordError("Les paramètres de l'académie ne peuvent pas être supprimés.")

    @classmethod
    def load(cls):
        """Renvoie les paramètres, créés avec les valeurs par défaut au premier appel."""
        obj, _ = cls.objects.get_or_create(pk=cls.SINGLETON_ID)
        return obj


# --- Journal des e-mails (COM-005) -----------------------------------------------------


class EmailLog(models.Model):
    """Trace de chaque e-mail tenté : nature, destinataire, résultat. Le contenu n'est pas conservé
    (il peut contenir un lien personnel d'activation ou de mot de passe)."""

    kind = models.CharField("nature", max_length=24, choices=EmailKind.choices)
    to = models.EmailField("destinataire")
    subject = models.CharField("objet", max_length=200)
    delivery = models.CharField("résultat", max_length=16)
    error = models.CharField("erreur", max_length=200, blank=True)
    target_type = models.CharField("type d'objet", max_length=32, blank=True)
    target_id = models.PositiveBigIntegerField("identifiant de l'objet", null=True, blank=True)
    created_at = models.DateTimeField("tenté le", auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = "e-mail envoyé"
        verbose_name_plural = "journal des e-mails"
        ordering = ["-created_at", "-pk"]
        indexes = [models.Index(fields=["target_type", "target_id"], name="emaillog_target_idx")]

    def __str__(self):
        return f"{self.get_kind_display()} — {self.to}"
