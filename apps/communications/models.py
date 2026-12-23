"""Annonces, notifications (COM-001 à COM-003, ESP-005, PLN-005) et messagerie apprenant–formateur
(COM-006, décision du 23/12/2026).

Aucun envoi externe : les notifications restent dans la plateforme (Q17), sauf copie e-mail réglée
par l'administration.
"""

from django.conf import settings
from django.db import models

from common.models import TimeStampedModel

from .choices import AnnouncementStatus, Audience, NotificationKind


class Announcement(TimeStampedModel):
    """Annonce générale (`cohort` nul) ou destinée à une promotion. Un brouillon n'est visible que de son
    auteur ; la publication notifie les destinataires. Une annonce publiée reste modifiable (`edited_at`)."""

    cohort = models.ForeignKey(
        "cohorts.Cohort",
        verbose_name="promotion",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="announcements",
        help_text="Vide : annonce générale.",
    )
    title = models.CharField("titre", max_length=120)
    body = models.TextField("message", max_length=5000)
    audience = models.CharField(
        "destinataires", max_length=12, choices=Audience.choices, default=Audience.STUDENTS
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name="auteur", on_delete=models.PROTECT, related_name="+"
    )
    status = models.CharField(
        "statut", max_length=12, choices=AnnouncementStatus.choices, default=AnnouncementStatus.DRAFT
    )
    published_at = models.DateTimeField("publiée le", null=True, blank=True, db_index=True)
    edited_at = models.DateTimeField("modifiée après publication le", null=True, blank=True)

    class Meta:
        verbose_name = "annonce"
        verbose_name_plural = "annonces"
        ordering = [models.F("published_at").desc(nulls_first=True), "-pk"]

    def __str__(self):
        return self.title


class Notification(models.Model):
    """Notification personnelle. Seul son destinataire la consulte et la marque comme lue."""

    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="destinataire",
        on_delete=models.CASCADE,
        related_name="notifications",
    )
    kind = models.CharField("type", max_length=24, choices=NotificationKind.choices)
    title = models.CharField("titre", max_length=160)
    body = models.TextField("texte", blank=True)
    link = models.CharField("lien dans la plateforme", max_length=200, blank=True)
    target_type = models.CharField("type d'objet", max_length=32, blank=True)
    target_id = models.PositiveBigIntegerField("identifiant de l'objet", null=True, blank=True)
    created_at = models.DateTimeField("créée le", auto_now_add=True, db_index=True)
    read_at = models.DateTimeField("lue le", null=True, blank=True)

    class Meta:
        verbose_name = "notification"
        verbose_name_plural = "notifications"
        ordering = ["-created_at", "-pk"]
        indexes = [models.Index(fields=["recipient", "read_at"], name="notification_unread_idx")]

    def __str__(self):
        return f"{self.get_kind_display()} — {self.recipient}"


class Conversation(models.Model):
    """Fil privé entre un apprenant et un formateur de sa session (COM-006). Seuls ses deux
    participants le lisent ; la pédagogie n'y accède que s'il a été signalé. Rien n'est supprimé."""

    cohort = models.ForeignKey(
        "cohorts.Cohort", verbose_name="session", on_delete=models.PROTECT, related_name="conversations"
    )
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name="apprenant", on_delete=models.PROTECT, related_name="+"
    )
    trainer = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name="formateur", on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField("ouverte le", auto_now_add=True)
    last_message_at = models.DateTimeField("dernier message le", null=True, blank=True, db_index=True)
    reported_at = models.DateTimeField("signalée le", null=True, blank=True)
    reported_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="signalée par",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )
    report_reason = models.TextField("motif du signalement", blank=True)
    resolved_at = models.DateTimeField("signalement traité le", null=True, blank=True)
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="traité par",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )

    class Meta:
        verbose_name = "conversation"
        verbose_name_plural = "conversations"
        ordering = [models.F("last_message_at").desc(nulls_last=True), "-pk"]
        constraints = [
            models.UniqueConstraint(fields=["cohort", "student", "trainer"], name="unique_conversation"),
        ]

    def __str__(self):
        return f"{self.student} ↔ {self.trainer} ({self.cohort})"

    def other(self, user):
        return self.trainer if user.pk == self.student_id else self.student


class Message(models.Model):
    """Message texte d'une conversation ; ni modifiable ni supprimable."""

    conversation = models.ForeignKey(
        Conversation, verbose_name="conversation", on_delete=models.PROTECT, related_name="messages"
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name="auteur", on_delete=models.PROTECT, related_name="+"
    )
    body = models.TextField("texte")
    created_at = models.DateTimeField("envoyé le", auto_now_add=True)
    read_at = models.DateTimeField("lu le", null=True, blank=True)

    class Meta:
        verbose_name = "message"
        verbose_name_plural = "messages"
        ordering = ["created_at", "pk"]
        indexes = [models.Index(fields=["conversation", "read_at"], name="message_unread_idx")]

    def __str__(self):
        return f"{self.author} : {self.body[:40]}"
