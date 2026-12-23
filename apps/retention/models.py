"""Suivi du décrochage : règles de signal, alertes, chronologie et plan d'accompagnement
(MODELE_DONNEES §12, REGLES_METIER §7).

Une alerte est une aide au suivi, jamais une sanction : elle ne change jamais seule le statut de
l'inscription. Seul l'abandon confirmé par la pédagogie, motivé, passe l'inscription en `withdrawn`.
"""

from django.conf import settings
from django.db import models
from django.db.models import Q

from common.models import TimeStampedModel

from .choices import (
    CLOSED_STATES,
    ActionStatus,
    ActionType,
    AlertOrigin,
    AlertState,
    DropoutReason,
    EventKind,
    RuleCode,
    RuleLevel,
)


def _user_fk(verbose_name, **extra):
    return models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=verbose_name,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        **extra,
    )


class AlertRule(TimeStampedModel):
    """Règle de signal (DEC-002). Inactive tant que la pédagogie n'a pas validé ses seuils (CDC §10.6)."""

    code = models.CharField("code", max_length=32, choices=RuleCode.choices, unique=True)
    label = models.CharField("libellé", max_length=160)
    description = models.TextField("description", blank=True)
    params = models.JSONField("paramètres", default=dict, blank=True)
    level = models.CharField("niveau produit", max_length=8, choices=RuleLevel.choices)
    is_active = models.BooleanField("active", default=False)
    updated_by = _user_fk("modifiée par")

    class Meta:
        verbose_name = "règle de suivi"
        verbose_name_plural = "règles de suivi"
        ordering = ["pk"]

    def __str__(self):
        return self.label


class Alert(TimeStampedModel):
    """Alerte de décrochage d'une inscription (DEC-001 à 009). Une seule non clôturée par inscription."""

    enrollment = models.ForeignKey(
        "students.Enrollment", verbose_name="inscription", on_delete=models.PROTECT, related_name="alerts"
    )
    origin = models.CharField("origine", max_length=16, choices=AlertOrigin.choices)
    state = models.CharField("état", max_length=24, choices=AlertState.choices, db_index=True)
    facts = models.JSONField(
        "faits observés", default=list, blank=True, help_text="Signaux : règle, période, valeurs (DEC-003)."
    )
    owner = _user_fk("responsable désigné")
    opened_at = models.DateTimeField("ouverte le")
    opened_by = _user_fk("ouverte par")
    closed_at = models.DateTimeField("clôturée le", null=True, blank=True)
    closing_summary = models.TextField("bilan de clôture", blank=True)
    closure_reason = models.CharField(
        "motif d'interruption", max_length=32, choices=DropoutReason.choices, blank=True
    )
    reason_comment = models.TextField(
        "commentaire confidentiel", blank=True, help_text="Réservé à la fonction pédagogie (CDC §10.5)."
    )

    class Meta:
        verbose_name = "alerte de décrochage"
        verbose_name_plural = "alertes de décrochage"
        ordering = ["-opened_at", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["enrollment"],
                condition=~Q(state__in=CLOSED_STATES),
                name="one_open_alert_per_enrollment",
                violation_error_message="Une alerte est déjà ouverte pour cette inscription.",
            ),
        ]

    def __str__(self):
        return f"{self.enrollment} — {self.get_state_display()}"

    @property
    def is_open(self) -> bool:
        return self.state not in CLOSED_STATES


class AlertEvent(models.Model):
    """Chronologie d'une alerte. Jamais modifiée ni supprimée."""

    alert = models.ForeignKey(Alert, verbose_name="alerte", on_delete=models.PROTECT, related_name="events")
    kind = models.CharField("type", max_length=24, choices=EventKind.choices)
    payload = models.JSONField("données", default=dict, blank=True)
    text = models.TextField("texte", blank=True)
    author = _user_fk("auteur")
    created_at = models.DateTimeField("le", auto_now_add=True)

    class Meta:
        verbose_name = "événement d'une alerte"
        verbose_name_plural = "chronologie des alertes"
        ordering = ["created_at", "pk"]

    def __str__(self):
        return f"{self.alert_id} — {self.get_kind_display()}"


class SupportAction(TimeStampedModel):
    """Action du plan d'accompagnement (DEC-007) : action, responsable, échéance, statut."""

    alert = models.ForeignKey(Alert, verbose_name="alerte", on_delete=models.PROTECT, related_name="actions")
    action_type = models.CharField("type d'action", max_length=24, choices=ActionType.choices)
    description = models.TextField("description")
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name="responsable", on_delete=models.PROTECT, related_name="+"
    )
    due_date = models.DateField("échéance")
    status = models.CharField(
        "statut", max_length=12, choices=ActionStatus.choices, default=ActionStatus.PLANNED
    )
    outcome = models.TextField("résultat", blank=True)
    created_by = _user_fk("créée par")

    class Meta:
        verbose_name = "action d'accompagnement"
        verbose_name_plural = "plans d'accompagnement"
        ordering = ["due_date", "pk"]

    def __str__(self):
        return f"{self.get_action_type_display()} — {self.due_date}"
