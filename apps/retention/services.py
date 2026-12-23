"""Règles du suivi du décrochage (REGLES_METIER §7, §9).

Une alerte ne change jamais seule le statut de l'inscription : seul l'abandon confirmé par la
pédagogie, avec au moins une tentative de contact et un motif, passe l'inscription en `withdrawn`.
Chaque changement d'état met à jour le statut de participation (§7.3), historisé et journalisé.
"""

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.cohorts.models import CohortTrainer
from apps.communications import events
from apps.students import services as students
from common.audit import record_audit
from common.exceptions import Conflict

from .choices import (
    CLOSED_STATES,
    PARTICIPATION_FOR_STATE,
    TRANSITIONS,
    ActionStatus,
    AlertOrigin,
    AlertState,
    DropoutReason,
    EventKind,
    ReportedSignal,
    RuleLevel,
)
from .models import Alert, AlertEvent, AlertRule, SupportAction
from .rules import validate_params

S = AlertState
DROPOUT_SUMMARY = (
    "Abandon confirmé par la pédagogie après tentative de contact ; motif consigné dans le suivi."
)
# Inscriptions suivies : parcours en cours (les règles ne regardent que `confirmed`, §7.2).
FOLLOWED_ENROLLMENT_STATUSES = ("confirmed", "suspended")


def _event(alert, kind, *, author=None, text="", **payload):
    return AlertEvent.objects.create(
        alert=alert,
        kind=kind,
        payload=payload,
        text=text,
        author=author if getattr(author, "pk", None) else None,
    )


def _require_open(alert):
    if alert.state in CLOSED_STATES:
        raise Conflict("Cette alerte est clôturée.", code="alert_closed")


def _lock(alert):
    return Alert.objects.select_for_update().select_related("enrollment").get(pk=alert.pk)


def _apply_state(alert, state, *, actor, reason="", request=None, audit=True):
    before = alert.state
    alert.state = state
    fields = ["state", "updated_at"]
    if state in CLOSED_STATES:
        alert.closed_at = timezone.now()
        fields.append("closed_at")
    alert.save(update_fields=fields)
    _event(alert, EventKind.STATE_CHANGE, author=actor, text=reason, from_state=before, to_state=state)
    students.set_participation(
        actor=actor, enrollment=alert.enrollment, value=PARTICIPATION_FOR_STATE[state], reason=reason
    )
    if audit:
        record_audit(
            actor=actor,
            action="alert.transition",
            target=alert,
            before={"state": before},
            after={"state": state},
            reason=reason,
            request=request,
        )
    return alert


def _open_alert(enrollment):
    return (
        Alert.objects.select_for_update()
        .filter(enrollment=enrollment)
        .exclude(state__in=CLOSED_STATES)
        .first()
    )


def _create(enrollment, *, origin, state, facts, actor=None):
    try:
        with transaction.atomic():
            alert = Alert.objects.create(
                enrollment=enrollment,
                origin=origin,
                state=state,
                facts=facts,
                opened_at=timezone.now(),
                opened_by=actor if getattr(actor, "pk", None) else None,
            )
    except IntegrityError as error:
        raise Conflict(
            "Une alerte vient d'être ouverte pour cette inscription.", code="alert_exists"
        ) from error
    students.set_participation(actor=actor, enrollment=enrollment, value=PARTICIPATION_FOR_STATE[state])
    return alert


# --- Détection automatique (DEC-001 à 003) ---


@transaction.atomic
def record_signals(*, enrollment, facts):
    """Ajoute les faits nouveaux à l'alerte ouverte, ou ouvre une alerte (`watch`, ou `to_handle` si une
    règle de niveau « alerte » a produit un fait). Un fait déjà connu (même empreinte, alerte ouverte ou
    clôturée) est ignoré. Renvoie l'alerte concernée, ou `None` si rien n'est nouveau."""
    known = {
        fact.get("fingerprint")
        for alert_facts in Alert.objects.filter(enrollment=enrollment).values_list("facts", flat=True)
        for fact in alert_facts
    }
    new = [fact for fact in facts if fact["fingerprint"] not in known]
    if not new:
        return None
    alert = _open_alert(enrollment)
    if alert is None:
        state = S.TO_HANDLE if any(f["level"] == RuleLevel.ALERT for f in new) else S.WATCH
        alert = _create(enrollment, origin=AlertOrigin.RULE, state=state, facts=new)
        if state == S.TO_HANDLE:
            events.alert_to_handle(alert, actor=None)
    else:
        alert.facts = [*alert.facts, *new]
        alert.save(update_fields=["facts", "updated_at"])
    for fact in new:
        _event(
            alert, EventKind.SIGNAL, text=fact["label"], rule=fact["rule"], fingerprint=fact["fingerprint"]
        )
    return alert


# --- Signalement par le formateur ou l'équipe (ESP-006) ---


@transaction.atomic
def report(*, actor, enrollment, signals, comment, request=None):
    """Crée une alerte « à traiter », ou complète l'alerte ouverte (une alerte « à surveiller » passe alors
    « à traiter »)."""
    enrollment = type(enrollment).objects.select_for_update().get(pk=enrollment.pk)
    if enrollment.status not in FOLLOWED_ENROLLMENT_STATUSES:
        raise Conflict(
            "Seul un parcours en cours peut faire l'objet d'un signalement.", code="enrollment_not_active"
        )
    origin = AlertOrigin.TRAINER_REPORT if actor.kind == "trainer" else AlertOrigin.STAFF
    now = timezone.now()
    fact = {
        "rule": None,
        "label": "Signalement"
        + (" du formateur" if origin == AlertOrigin.TRAINER_REPORT else " de l'équipe"),
        "level": RuleLevel.ALERT,
        "observed_at": now.isoformat(),
        "period": None,
        "values": {"signals": list(signals), "labels": [ReportedSignal(s).label for s in signals]},
        "fingerprint": f"report:{actor.pk}:{now.isoformat()}",
        "reported_by": actor.get_full_name(),
    }
    alert = _open_alert(enrollment)
    if alert is None:
        alert = _create(enrollment, origin=origin, state=S.TO_HANDLE, facts=[fact], actor=actor)
        _event(alert, EventKind.SIGNAL, author=actor, text=comment, signals=list(signals))
        events.alert_to_handle(alert, actor=actor)
        return alert, True
    alert.facts = [*alert.facts, fact]
    alert.save(update_fields=["facts", "updated_at"])
    _event(alert, EventKind.SIGNAL, author=actor, text=comment, signals=list(signals))
    if alert.state == S.WATCH:
        _apply_state(alert, S.TO_HANDLE, actor=actor, reason="Signalement : " + comment, request=request)
        events.alert_to_handle(alert, actor=actor)
    return alert, False


# --- Avis, contacts, observations (DEC-004, DEC-005) ---


@transaction.atomic
def add_opinion(*, actor, alert, opinion, comment):
    """Le formateur confirme, nuance ou conteste. Une contestation ne clôt pas l'alerte."""
    alert = _lock(alert)
    _require_open(alert)
    return _event(alert, EventKind.TRAINER_OPINION, author=actor, text=comment, opinion=opinion)


@transaction.atomic
def add_contact(*, actor, alert, channel, result, comment="", occurred_at=None):
    alert = _lock(alert)
    _require_open(alert)
    occurred_at = occurred_at or timezone.now()
    if occurred_at > timezone.now():
        raise ValidationError(
            {"occurred_at": "Une tentative de contact ne peut pas être datée dans le futur."}
        )
    return _event(
        alert,
        EventKind.CONTACT_ATTEMPT,
        author=actor,
        text=comment,
        channel=channel,
        result=result,
        occurred_at=occurred_at.isoformat(),
    )


@transaction.atomic
def add_note(*, actor, alert, text):
    alert = _lock(alert)
    _require_open(alert)
    return _event(alert, EventKind.NOTE, author=actor, text=text)


# --- Responsable et plan d'accompagnement (DEC-007) ---


def check_owner(owner, alert):
    """Responsable : membre de la pédagogie, ou formateur affecté à la promotion de l'apprenant."""
    if not owner.is_active:
        raise ValidationError({"owner": "Ce compte est désactivé."})
    if owner.kind == "staff" and owner.has_capability("alert.act"):
        return owner
    if (
        owner.kind == "trainer"
        and CohortTrainer.objects.active()
        .filter(trainer__user=owner, cohort=alert.enrollment.cohort_id)
        .exists()
    ):
        return owner
    raise ValidationError(
        {"owner": "Le responsable doit être de l'équipe pédagogique ou formateur de la session."}
    )


@transaction.atomic
def assign(*, actor, alert, owner):
    alert = _lock(alert)
    _require_open(alert)
    check_owner(owner, alert)
    before = alert.owner_id
    alert.owner = owner
    alert.save(update_fields=["owner", "updated_at"])
    _event(
        alert,
        EventKind.OWNER_CHANGE,
        author=actor,
        text=owner.get_full_name(),
        from_owner=before,
        to_owner=owner.pk,
    )
    if before != owner.pk:
        events.alert_assigned(alert, actor=actor)
    return alert


@transaction.atomic
def add_action(*, actor, alert, data):
    alert = _lock(alert)
    _require_open(alert)
    check_owner(data["owner"], alert)
    action = SupportAction.objects.create(alert=alert, created_by=actor, **data)
    events.action_assigned(action, actor=actor)
    return action


ACTION_TRANSITIONS = {ActionStatus.PLANNED: {ActionStatus.DONE, ActionStatus.CANCELLED}}


@transaction.atomic
def update_action(*, actor, action, data):
    action = SupportAction.objects.select_for_update().select_related("alert").get(pk=action.pk)
    status = data.get("status", action.status)
    if status != action.status and status not in ACTION_TRANSITIONS.get(action.status, set()):
        raise Conflict(
            f"Action « {action.get_status_display()} » : elle ne peut plus changer de statut.",
            code="invalid_transition",
        )
    for field, value in data.items():
        setattr(action, field, value)
    action.save()
    return action


# --- Transitions et clôture (§7.3) ---


@transaction.atomic
def transition(*, actor, alert, state, reason="", request=None):
    alert = _lock(alert)
    if state not in TRANSITIONS.get(alert.state, set()):
        raise Conflict(
            f"Passage de « {alert.get_state_display()} » à « {S(state).label} » impossible.",
            code="invalid_transition",
        )
    reason = (reason or "").strip()
    if state in CLOSED_STATES and not reason:
        raise ValidationError({"reason": "Le bilan est obligatoire pour clôturer une alerte."})
    if state == S.SUPPORT and not alert.actions.filter(status=ActionStatus.PLANNED).exists():
        raise Conflict(
            "Planifiez d'abord au moins une action d'accompagnement (action, responsable, échéance).",
            code="no_planned_action",
        )
    if state in CLOSED_STATES:
        alert.closing_summary = reason
        alert.save(update_fields=["closing_summary", "updated_at"])
    return _apply_state(alert, state, actor=actor, reason=reason, request=request)


@transaction.atomic
def confirm_dropout(*, actor, alert, reason_category, comment="", request=None):
    """Abandon confirmé (§7.4) : pédagogie seulement, alerte en « interruption à confirmer », au moins une
    tentative de contact. L'inscription passe en `withdrawn` ; les échéances ne sont pas touchées."""
    alert = _lock(alert)
    if alert.state != S.INTERRUPTION_TO_CONFIRM:
        raise Conflict(
            "L'abandon se confirme depuis une alerte « Interruption à confirmer ».", code="invalid_transition"
        )
    if not alert.events.filter(kind=EventKind.CONTACT_ATTEMPT).exists():
        raise Conflict(
            "Enregistrez d'abord au moins une tentative de contact avec l'apprenant.",
            code="no_contact_attempt",
        )
    DropoutReason(reason_category)  # catégorie contrôlée (DEC-006)
    alert.closure_reason = reason_category
    alert.reason_comment = (comment or "").strip()
    alert.closing_summary = DROPOUT_SUMMARY
    alert.save(update_fields=["closure_reason", "reason_comment", "closing_summary", "updated_at"])
    # Le motif est réservé à la pédagogie (matrice §1.2) : ni la catégorie ni le commentaire ne sont
    # écrits dans la chronologie, l'historique de l'inscription ou le journal d'audit, lisibles par d'autres.
    _event(alert, EventKind.REASON_RECORDED, author=actor, category=reason_category)
    _apply_state(alert, S.DROPOUT_CONFIRMED, actor=actor, reason=DROPOUT_SUMMARY, request=request)
    students.withdraw(
        actor=actor,
        enrollment=alert.enrollment,
        reason_category=reason_category,
        reason_label=DROPOUT_SUMMARY,
    )
    return alert


# --- Règles (DEC-002) ---


@transaction.atomic
def update_rule(*, actor, rule, data, request=None):
    rule = AlertRule.objects.select_for_update().get(pk=rule.pk)
    before = {"is_active": rule.is_active, "params": rule.params, "level": rule.level}
    if "params" in data:
        data["params"] = validate_params(rule.code, data["params"])
    for field, value in data.items():
        setattr(rule, field, value)
    rule.updated_by = actor
    rule.save()
    after = {"is_active": rule.is_active, "params": rule.params, "level": rule.level}
    if before != after:
        record_audit(
            actor=actor,
            action="retention_rule.update",
            target=rule,
            before=before,
            after=after,
            request=request,
        )
    return rule
