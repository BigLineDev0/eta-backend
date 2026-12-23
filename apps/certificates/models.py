"""Attestations de formation (MODELE_DONNEES §13, REGLES_METIER §8.2).

Une attestation n'est jamais délivrée automatiquement : la pédagogie la valide, après examen des
critères de la formation, avec une dérogation motivée si un critère manque. Les informations
imprimées (titulaire, formation, période) et les critères constatés sont figés à la délivrance.
Une attestation n'est jamais supprimée : la révocation, motivée, la laisse vérifiable.
"""

from django.conf import settings
from django.db import models

from common.models import TimeStampedModel

from .choices import CertificateKind, CertificateStatus


class Certificate(TimeStampedModel):
    enrollment = models.OneToOneField(
        "students.Enrollment",
        verbose_name="inscription",
        on_delete=models.PROTECT,
        related_name="certificate",
    )
    number = models.CharField("numéro", max_length=32, unique=True)
    verification_code = models.CharField(
        "code de vérification",
        max_length=16,
        unique=True,
        help_text="Aléatoire : le numéro séquentiel seul ne permet pas la vérification publique.",
    )
    holder_name = models.CharField("titulaire", max_length=310)
    holder_short_name = models.CharField("titulaire (abrégé)", max_length=160)
    course_title = models.CharField("formation", max_length=160)
    kind = models.CharField(
        "modèle", max_length=16, choices=CertificateKind.choices, default=CertificateKind.ACHIEVEMENT
    )
    document_label = models.CharField("intitulé du document", max_length=80)
    period_start = models.DateField("début de la période")
    period_end = models.DateField("fin de la période")
    mention = models.CharField("mention", max_length=120, blank=True)
    status = models.CharField(
        "statut", max_length=10, choices=CertificateStatus.choices, default=CertificateStatus.ISSUED
    )
    issued_at = models.DateTimeField("délivrée le")
    issued_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name="délivrée par", on_delete=models.PROTECT, related_name="+"
    )
    criteria_snapshot = models.JSONField("critères constatés", default=dict)
    waiver_reason = models.TextField("motif de la dérogation", blank=True)
    revoked_at = models.DateTimeField("révoquée le", null=True, blank=True)
    revoked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="révoquée par",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )
    revoke_reason = models.TextField("motif de la révocation", blank=True)

    class Meta:
        verbose_name = "attestation"
        verbose_name_plural = "attestations"
        ordering = ["-issued_at", "-pk"]

    def __str__(self):
        return f"{self.number} — {self.holder_name}"
