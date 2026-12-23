"""Présences et corrections (MODELE_DONNEES §9, REGLES_METIER §6.2)."""

from django.conf import settings
from django.db import models

from .choices import AttendanceStatus


class Attendance(models.Model):
    """Une présence par apprenant et par séance : une nouvelle saisie la met à jour."""

    seance = models.ForeignKey(
        "schedules.Seance", verbose_name="séance", on_delete=models.PROTECT, related_name="attendances"
    )
    enrollment = models.ForeignKey(
        "students.Enrollment",
        verbose_name="inscription",
        on_delete=models.PROTECT,
        related_name="attendances",
    )
    status = models.CharField("présence", max_length=10, choices=AttendanceStatus.choices)
    comment = models.CharField("commentaire", max_length=500, blank=True)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name="saisie par", on_delete=models.PROTECT, related_name="+"
    )
    recorded_at = models.DateTimeField("saisie le", auto_now_add=True)
    updated_at = models.DateTimeField("modifiée le", auto_now=True)

    class Meta:
        verbose_name = "présence"
        verbose_name_plural = "présences"
        ordering = ["seance__starts_at", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["seance", "enrollment"], name="unique_attendance_per_seance"),
        ]

    def __str__(self):
        return f"{self.enrollment} — {self.seance} : {self.get_status_display()}"


class AttendanceChange(models.Model):
    """Correction d'une présence déjà saisie (PLN-009). Jamais modifiée ni supprimée."""

    attendance = models.ForeignKey(
        Attendance, verbose_name="présence", on_delete=models.PROTECT, related_name="changes"
    )
    from_status = models.CharField("ancien statut", max_length=10, choices=AttendanceStatus.choices)
    to_status = models.CharField("nouveau statut", max_length=10, choices=AttendanceStatus.choices)
    from_comment = models.CharField("ancien commentaire", max_length=500, blank=True)
    to_comment = models.CharField("nouveau commentaire", max_length=500, blank=True)
    reason = models.TextField("motif", blank=True)
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name="auteur", on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField("le", auto_now_add=True)

    class Meta:
        verbose_name = "correction de présence"
        verbose_name_plural = "corrections de présence"
        ordering = ["-created_at", "-pk"]

    def __str__(self):
        return f"{self.attendance} : {self.from_status} → {self.to_status}"
