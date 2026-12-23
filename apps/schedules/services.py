"""Planification des séances (REGLES_METIER §6.1, PLN-001 à PLN-005).

- Contrôles bloquants (409 `overlap`) : même promotion ou même formateur sur un créneau qui se
  chevauche, parmi les séances prévues ou tenues.
- Contrôle non bloquant : conflit de salle, renvoyé comme avertissement.
- Annulation et report : motif obligatoire, journal d'audit.
- Notifications (PLN-005) : apprenants de la promotion et formateurs concernés, pour une séance à venir
  (`communications.events`).
"""

import datetime

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.cohorts.choices import CohortStatus, TrainerRole
from apps.cohorts.models import CohortTrainer
from apps.communications import events
from common.audit import record_audit
from common.exceptions import Conflict
from common.transitions import require_status

from .choices import ACTIVE_STATUSES, SeanceStatus
from .models import Seance

S = SeanceStatus

EDITABLE_FIELDS = (
    "trainer", "module", "title", "description", "starts_at", "ends_at", "delivery_mode", "room",
    "online_url",
)  # fmt: skip
MAX_GENERATION_DAYS = 366


def _author(actor):
    return actor if getattr(actor, "is_authenticated", False) else None


def default_trainer(cohort):
    """Formateur principal en cours de la promotion (MODELE_DONNEES §8)."""
    assignment = (
        CohortTrainer.objects.active()
        .filter(cohort=cohort, role=TrainerRole.LEAD)
        .select_related("trainer")
        .first()
    )
    return assignment.trainer if assignment else None


def _overlapping(seance):
    queryset = Seance.objects.filter(
        status__in=ACTIVE_STATUSES, starts_at__lt=seance.ends_at, ends_at__gt=seance.starts_at
    )
    return queryset.exclude(pk=seance.pk) if seance.pk else queryset


def check_slot(seance):
    """Refuse les chevauchements bloquants ; renvoie les avertissements (conflit de salle)."""
    overlapping = _overlapping(seance)
    if overlapping.filter(cohort=seance.cohort).exists():
        raise Conflict("Une autre séance de cette session occupe déjà ce créneau.", code="overlap")
    if seance.trainer_id and overlapping.filter(trainer=seance.trainer).exists():
        raise Conflict("Le formateur a déjà une séance sur ce créneau.", code="overlap")
    warnings = []
    if seance.room_id:
        for other in overlapping.filter(room=seance.room).select_related("cohort"):
            warnings.append(
                f"Salle « {seance.room} » déjà réservée par « {other.cohort} » "
                f"de {timezone.localtime(other.starts_at):%H:%M} à {timezone.localtime(other.ends_at):%H:%M}."
            )
    return warnings


def _validate(seance):
    errors = {}
    cohort = seance.cohort
    if seance.module_id and seance.module.course_id != cohort.session.course_id:
        errors["module"] = "Ce module n'appartient pas à la formation de la session."
    if seance.trainer_id and not (
        CohortTrainer.objects.active().filter(cohort=cohort, trainer=seance.trainer).exists()
    ):
        errors["trainer"] = "Ce formateur n'est pas affecté à cette session."
    if seance.room_id and not seance.room.is_active:
        errors["room"] = "Cette salle n'est plus disponible."
    if seance.delivery_mode and seance.delivery_mode not in cohort.session.course.delivery_modes:
        errors["delivery_mode"] = "Cette modalité n'est pas proposée pour la formation."
    if errors:
        raise ValidationError(errors)
    seance.full_clean()


def _require_open_cohort(cohort):
    if cohort.status != CohortStatus.ACTIVE:
        raise Conflict("Cette session est clôturée.", code="cohort_not_active")


@transaction.atomic
def create_seance(*, actor, cohort, data):
    _require_open_cohort(cohort)
    seance = Seance(cohort=cohort, created_by=_author(actor), status=S.PLANNED)
    for field in EDITABLE_FIELDS:
        if field in data:
            setattr(seance, field, data[field])
    if "trainer" not in data:
        seance.trainer = default_trainer(cohort)
    if not seance.delivery_mode:
        seance.delivery_mode = cohort.session.delivery_mode
    if "room" not in data and cohort.room_id and seance.delivery_mode != "en-ligne":
        seance.room = cohort.room
    _validate(seance)
    warnings = check_slot(seance)
    seance.save()
    events.seance_scheduled(seance, actor=actor)
    return seance, warnings


@transaction.atomic
def update_seance(*, actor, seance, data):
    """Modification d'une séance à venir (prévue, pas encore commencée)."""
    require_status(seance, {S.PLANNED}, action="modifier")
    if seance.starts_at <= timezone.now():
        raise Conflict("Une séance commencée ou passée ne se modifie plus.", code="seance_started")
    before = {field: getattr(seance, field) for field in events.NOTIFIED_SEANCE_FIELDS}
    before["trainer"] = seance.trainer
    for field in EDITABLE_FIELDS:
        if field in data:
            setattr(seance, field, data[field])
    _validate(seance)
    warnings = check_slot(seance)
    seance.save()
    events.seance_changed(seance, before=before, actor=actor)
    return seance, warnings


def _require_reason(reason, message):
    reason = (reason or "").strip()
    if not reason:
        raise ValidationError({"reason": message})
    return reason


def _require_cancellable(seance, action):
    require_status(seance, {S.PLANNED}, action=action)
    if seance.attendance_taken_at:
        raise Conflict("L'appel de cette séance a été saisi.", code="attendance_taken")


@transaction.atomic
def cancel_seance(*, actor, seance, reason):
    reason = _require_reason(reason, "Motif obligatoire pour annuler une séance.")
    _require_cancellable(seance, "annuler")
    seance.status, seance.change_reason = S.CANCELLED, reason
    seance.save(update_fields=["status", "change_reason", "updated_at"])
    record_audit(
        actor=actor,
        action="seance.cancel",
        target=seance,
        before={"status": S.PLANNED},
        after={"status": S.CANCELLED},
        reason=reason,
    )
    events.seance_cancelled(seance, actor=actor)
    return seance


@transaction.atomic
def postpone_seance(*, actor, seance, starts_at, ends_at, reason):
    """Report : la séance passe en « reportée » et une nouvelle séance liée est créée (PLN-005)."""
    reason = _require_reason(reason, "Motif obligatoire pour reporter une séance.")
    _require_cancellable(seance, "reporter")
    seance.status, seance.change_reason = S.POSTPONED, reason
    seance.save(update_fields=["status", "change_reason", "updated_at"])
    replacement = Seance(
        cohort=seance.cohort,
        trainer=seance.trainer,
        module=seance.module,
        title=seance.title,
        description=seance.description,
        delivery_mode=seance.delivery_mode,
        room=seance.room,
        online_url=seance.online_url,
        starts_at=starts_at,
        ends_at=ends_at,
        created_by=_author(actor),
    )
    _validate(replacement)
    warnings = check_slot(replacement)
    replacement.save()
    seance.postponed_to = replacement
    seance.save(update_fields=["postponed_to", "updated_at"])
    record_audit(
        actor=actor,
        action="seance.postpone",
        target=seance,
        before={"starts_at": seance.starts_at.isoformat()},
        after={"starts_at": starts_at.isoformat(), "seance": replacement.pk},
        reason=reason,
    )
    events.seance_postponed(seance, replacement, actor=actor)
    return replacement, warnings


def plan_from_rhythm(*, cohort, start, end):
    """Créneaux du rythme habituel de la promotion entre deux dates incluses (aide au remplissage).

    Renvoie `(créneaux à créer, créneaux écartés avec leur raison)`.
    """
    errors = {}
    if not cohort.weekdays or not cohort.start_time or not cohort.end_time:
        errors["cohort"] = "Renseignez d'abord le rythme de la session (jours, heure de début et de fin)."
    if end < start:
        errors["to"] = "La date de fin doit suivre la date de début."
    elif (end - start).days > MAX_GENERATION_DAYS:
        errors["to"] = f"Période limitée à {MAX_GENERATION_DAYS} jours."
    if errors:
        raise ValidationError(errors)
    session = cohort.session
    trainer = default_trainer(cohort)
    planned, skipped = [], []
    day = max(start, session.start_date)
    while day <= min(end, session.end_date):
        if day.weekday() in cohort.weekdays:
            seance = Seance(
                cohort=cohort,
                trainer=trainer,
                starts_at=timezone.make_aware(datetime.datetime.combine(day, cohort.start_time)),
                ends_at=timezone.make_aware(datetime.datetime.combine(day, cohort.end_time)),
                delivery_mode=session.delivery_mode,
                room=cohort.room if session.delivery_mode != "en-ligne" else None,
                status=S.PLANNED,
            )
            try:
                seance.warnings = check_slot(seance)
                planned.append(seance)
            except Conflict as exc:
                skipped.append((seance, str(exc.detail)))
        day += datetime.timedelta(days=1)
    return planned, skipped


@transaction.atomic
def generate_seances(*, actor, cohort, start, end, dry_run=False):
    _require_open_cohort(cohort)
    planned, skipped = plan_from_rhythm(cohort=cohort, start=start, end=end)
    if not dry_run:
        for seance in planned:
            seance.created_by = _author(actor)
            seance.full_clean()
            seance.save()
        events.seances_generated(cohort, planned, actor=actor)
    return planned, skipped
