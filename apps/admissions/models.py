"""Messages de contact, demandes (prospects) et historique des échanges (MODELE_DONNEES §6).

Les statuts ne se modifient que par les services (`services.py`), qui appliquent les transitions
de REGLES_METIER §2 et écrivent l'historique : l'API et l'administration n'écrivent jamais
directement le champ `status`.
"""

import re

from django.conf import settings
from django.db import models
from django.db.models import Q

from common.choices import DeliveryMode
from common.models import TimeStampedModel

from .choices import (
    ActivityKind,
    ContactStatus,
    ContactSubject,
    LeadSource,
    LeadStatus,
    LearnerLevel,
    LearnerSituation,
    OriginChannel,
)


def phone_key(phone: str) -> str:
    """Clé de comparaison d'un numéro (repérage des doublons) : chiffres seuls, sans indicatif +221.

    « +221 77 123 45 67 », « 00221771234567 » et « 77.123.45.67 » donnent la même clé.
    """
    digits = re.sub(r"\D", "", phone or "")
    if digits.startswith("00"):
        digits = digits[2:]
    if digits.startswith("221") and len(digits) == 12:
        digits = digits[3:]
    return digits


class ContactMessage(TimeStampedModel):
    """Message reçu par le formulaire Contact du site."""

    full_name = models.CharField("nom complet", max_length=120)
    email = models.EmailField("e-mail")
    phone = models.CharField("téléphone", max_length=30, blank=True)
    subject = models.CharField("objet", max_length=20, choices=ContactSubject.choices)
    message = models.TextField("message", max_length=2000)
    consent_at = models.DateTimeField("consentement donné le")
    consent_version = models.CharField("version du texte de consentement", max_length=40)
    status = models.CharField(
        "statut", max_length=12, choices=ContactStatus.choices, default=ContactStatus.NEW, db_index=True
    )
    handled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="traité par",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )
    handled_at = models.DateTimeField("traité le", null=True, blank=True)
    lead = models.OneToOneField(
        "admissions.Lead",
        verbose_name="demande créée",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="contact_message",
    )

    class Meta:
        verbose_name = "message de contact"
        verbose_name_plural = "messages de contact"
        ordering = ["-created_at", "-pk"]

    def __str__(self):
        return f"{self.full_name} — {self.get_subject_display()}"


class Lead(TimeStampedModel):
    """Demande d'information ou préinscription (ADM-001 à 010)."""

    reference = models.CharField("référence", max_length=20, unique=True, editable=False)
    source = models.CharField("origine", max_length=24, choices=LeadSource.choices)
    origin_channel = models.CharField(
        "canal d'acquisition", max_length=20, choices=OriginChannel.choices, blank=True
    )
    first_name = models.CharField("prénom", max_length=60)
    last_name = models.CharField("nom", max_length=60, blank=True)
    email = models.EmailField("e-mail", blank=True)
    phone = models.CharField("téléphone", max_length=30, blank=True)
    phone_key = models.CharField(max_length=20, blank=True, db_index=True, editable=False)
    course = models.ForeignKey(
        "catalog.Course",
        verbose_name="formation visée",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="leads",
    )
    preferred_session = models.ForeignKey(
        "cohorts.Session",
        verbose_name="session souhaitée",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="leads",
    )
    preferred_mode = models.CharField(
        "modalité souhaitée", max_length=12, choices=DeliveryMode.choices, blank=True
    )
    situation = models.CharField("situation", max_length=20, choices=LearnerSituation.choices, blank=True)
    level = models.CharField("niveau", max_length=12, choices=LearnerLevel.choices, blank=True)
    message = models.TextField("message", max_length=2000, blank=True)
    consent_at = models.DateTimeField("consentement donné le", null=True, blank=True)
    consent_version = models.CharField("version du texte de consentement", max_length=40, blank=True)
    status = models.CharField(
        "statut", max_length=16, choices=LeadStatus.choices, default=LeadStatus.NEW, db_index=True
    )
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="responsable du suivi",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="owned_leads",
    )
    next_follow_up_at = models.DateTimeField("prochaine relance", null=True, blank=True)
    decision_comment = models.TextField("commentaire de décision", blank=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="décision prise par",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )
    decided_at = models.DateTimeField("décision prise le", null=True, blank=True)
    cancel_reason = models.TextField("motif d'annulation", blank=True)
    possible_duplicate_of = models.ForeignKey(
        "self",
        verbose_name="doublon possible de",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="possible_duplicates",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="saisie par",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )
    enrollment = models.OneToOneField(
        "students.Enrollment",
        verbose_name="inscription créée",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="origin_lead",
    )

    class Meta:
        verbose_name = "demande"
        verbose_name_plural = "demandes"
        ordering = ["-created_at", "-pk"]
        indexes = [models.Index(fields=["email"])]
        constraints = [
            models.CheckConstraint(
                condition=~Q(email="") | ~Q(phone=""),
                name="lead_has_contact",
                violation_error_message="Indiquez au moins une adresse e-mail ou un numéro de téléphone.",
            ),
        ]

    def __str__(self):
        return f"{self.reference} — {self.full_name}"

    @property
    def full_name(self):
        return f"{self.first_name} {self.last_name}".strip()

    def save(self, *args, **kwargs):
        self.phone_key = phone_key(self.phone)
        if self.email:
            self.email = self.email.strip().lower()
        super().save(*args, **kwargs)


class LeadActivity(models.Model):
    """Échange avec le prospect ou événement de suivi (ADM-003, ADM-009). Jamais modifié ni supprimé."""

    lead = models.ForeignKey(
        Lead, verbose_name="demande", on_delete=models.PROTECT, related_name="activities"
    )
    kind = models.CharField("type", max_length=16, choices=ActivityKind.choices)
    outcome = models.CharField("résultat", max_length=160, blank=True)
    text = models.TextField("compte rendu", max_length=2000, blank=True)
    occurred_at = models.DateTimeField("date de l'échange")
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="auteur",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )
    from_status = models.CharField("statut précédent", max_length=16, choices=LeadStatus.choices, blank=True)
    to_status = models.CharField("nouveau statut", max_length=16, choices=LeadStatus.choices, blank=True)
    created_at = models.DateTimeField("enregistré le", auto_now_add=True)

    class Meta:
        verbose_name = "activité de suivi"
        verbose_name_plural = "activités de suivi"
        ordering = ["-occurred_at", "-pk"]

    def __str__(self):
        return f"{self.get_kind_display()} — {self.lead.reference}"
