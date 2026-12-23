"""Séances d'une promotion (MODELE_DONNEES §8, REGLES_METIER §6.1).

Le statut ne s'écrit que par les services : annulation et report (motivés, journalisés), et
passage à « tenue » lors de la saisie de l'appel.
"""

from django.conf import settings
from django.db import models
from django.db.models import Q

from common.choices import DeliveryMode
from common.models import TimeStampedModel

from .choices import SeanceStatus


class Seance(TimeStampedModel):
    cohort = models.ForeignKey(
        "cohorts.Cohort", verbose_name="promotion", on_delete=models.PROTECT, related_name="seances"
    )
    trainer = models.ForeignKey(
        "accounts.TrainerProfile",
        verbose_name="formateur",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="seances",
    )
    module = models.ForeignKey(
        "catalog.Module",
        verbose_name="module",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )
    title = models.CharField("titre", max_length=160, blank=True)
    description = models.TextField("description", blank=True)
    starts_at = models.DateTimeField("début", db_index=True)
    ends_at = models.DateTimeField("fin")
    delivery_mode = models.CharField("modalité", max_length=16, choices=DeliveryMode.choices)
    room = models.ForeignKey(
        "cohorts.Room",
        verbose_name="salle",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="seances",
    )
    online_url = models.URLField("lien de la classe en ligne", blank=True)
    status = models.CharField(
        "statut", max_length=12, choices=SeanceStatus.choices, default=SeanceStatus.PLANNED, db_index=True
    )
    change_reason = models.TextField("motif d'annulation ou de report", blank=True)
    postponed_to = models.OneToOneField(
        "self",
        verbose_name="reportée au",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="postponed_from",
    )
    attendance_taken_at = models.DateTimeField("appel saisi le", null=True, blank=True)
    attendance_taken_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="appel saisi par",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="planifiée par",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )

    class Meta:
        verbose_name = "séance"
        verbose_name_plural = "séances"
        ordering = ["starts_at", "pk"]
        constraints = [
            models.CheckConstraint(
                condition=Q(ends_at__gt=models.F("starts_at")),
                name="seance_end_after_start",
                violation_error_message="La fin de la séance doit suivre son début.",
            ),
        ]

    def __str__(self):
        label = self.title or (self.module.title if self.module_id else "Séance")
        return f"{self.cohort} — {label} — {self.starts_at:%d/%m/%Y %H:%M}"
