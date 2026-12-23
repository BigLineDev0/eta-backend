"""Sessions et leur groupe d'apprenants (REGLES_METIER §3.2, §3.3, §9).

Une session = une promotion (décision du 22/12/2026) : la promotion (`Cohort`) est créée avec la session,
porte son libellé et disparaît avec un brouillon supprimé. L'organisation (salle, jours, horaires) se
saisit avec la session.
"""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import ProtectedError
from django.utils import timezone

from apps.catalog.choices import ModuleProgress
from common.audit import record_audit
from common.exceptions import Conflict
from common.transitions import require_status

from .choices import STARTED_STATUSES, CohortStatus, SessionStatus, TrainerRole
from .models import Cohort, CohortModule, CohortTrainer, Session

S = SessionStatus

GENERAL_FIELDS = ("label", "delivery_mode", "capacity", "registration_open")
DATE_FIELDS = ("start_date", "end_date")
COMMERCIAL_FIELDS = (
    "registration_fee", "monthly_fee", "installments_count", "first_installment_date",
    "registration_fee_due", "partial_payment_allowed", "other_fees",
)  # fmt: skip
SESSION_FIELDS = GENERAL_FIELDS + DATE_FIELDS + COMMERCIAL_FIELDS
# Organisation de la session, portée par sa promotion.
ORGANISATION_FIELDS = ("short_name", "room", "weekdays", "start_time", "end_time")


def _plain(value):
    if value is None or isinstance(value, bool | int | list | dict | str):
        return value
    return str(value)


def _save(obj):
    obj.full_clean()
    obj.save()
    return obj


# --- Sessions ---


@transaction.atomic
def create_session(*, actor, course, data):
    session = Session(course=course, created_by=actor, status=S.DRAFT)
    # Conditions commerciales préremplies depuis les tarifs de référence de la formation (FOR-004).
    session.registration_fee = course.reference_registration_fee
    session.monthly_fee = course.reference_monthly_fee
    for field in SESSION_FIELDS:
        if field in data:
            setattr(session, field, data[field])
    _save(session)
    create_cohort(actor=actor, session=session, data=data)
    return session


def _update_organisation(*, actor, session, data):
    """Libellé et organisation suivent la session ; une promotion clôturée n'est plus modifiée."""
    cohort = session.cohorts.first()
    if cohort is None:
        create_cohort(actor=actor, session=session, data=data)
        return
    if cohort.status != CohortStatus.ACTIVE:
        if any(field in data for field in ORGANISATION_FIELDS):
            raise Conflict(
                "Cette session est clôturée : son organisation ne change plus.", code="cohort_closed"
            )
        return
    changed = False
    if cohort.name != session.label[:120]:
        cohort.name, changed = session.label[:120], True
    for field in ORGANISATION_FIELDS:
        if field in data and getattr(cohort, field) != data[field]:
            setattr(cohort, field, data[field])
            changed = True
    if changed:
        _save(cohort)


@transaction.atomic
def update_session(*, actor, session, data, reason=""):
    """Après publication, dates et conditions sont journalisées ; après démarrage, le motif est obligatoire.

    Les inscriptions déjà confirmées gardent les conditions qui y ont été copiées.
    """
    require_status(session, {S.DRAFT, S.PUBLISHED, S.SUSPENDED, S.IN_PROGRESS}, action="modifier")
    changed = {f: getattr(session, f) for f in SESSION_FIELDS if f in data and getattr(session, f) != data[f]}
    if not changed:
        _update_organisation(actor=actor, session=session, data=data)
        return session
    sensitive = [f for f in changed if f in DATE_FIELDS + COMMERCIAL_FIELDS]
    if sensitive and session.has_started and not reason.strip():
        raise ValidationError(
            {"reason": "Motif obligatoire pour modifier les dates ou les conditions d'une session démarrée."}
        )
    for field in changed:
        setattr(session, field, data[field])
    _save(session)
    _update_organisation(actor=actor, session=session, data=data)
    if sensitive and session.status != S.DRAFT:
        record_audit(
            actor=actor,
            action="session.terms.change",
            target=session,
            before={f: _plain(changed[f]) for f in sensitive},
            after={f: _plain(getattr(session, f)) for f in sensitive},
            reason=reason,
        )
    return session


def _transition(*, actor, session, allowed, target, action, reason="", extra=None):
    require_status(session, allowed, action=action)
    before = session.status
    session.status = target
    fields = ["status", "updated_at"]
    for key, value in (extra or {}).items():
        setattr(session, key, value)
        fields.append(key)
    session.save(update_fields=fields)
    record_audit(
        actor=actor,
        action=f"session.{action}",
        target=session,
        before={"status": before},
        after={"status": target},
        reason=reason,
    )
    return session


@transaction.atomic
def publish_session(*, actor, session):
    return _transition(
        actor=actor, session=session, allowed={S.DRAFT, S.SUSPENDED}, target=S.PUBLISHED, action="publish"
    )


@transaction.atomic
def suspend_session(*, actor, session, reason):
    if not (reason or "").strip():
        raise ValidationError({"reason": "Motif obligatoire pour suspendre une session."})
    return _transition(
        actor=actor,
        session=session,
        allowed={S.PUBLISHED},
        target=S.SUSPENDED,
        action="suspend",
        reason=reason.strip(),
        extra={"registration_open": False},
    )


@transaction.atomic
def start_session(*, actor, session):
    return _transition(
        actor=actor,
        session=session,
        allowed={S.PUBLISHED},
        target=S.IN_PROGRESS,
        action="start",
        extra={"registration_open": False},
    )


@transaction.atomic
def close_session(*, actor, session, reason=""):
    if session.cohorts.filter(status=CohortStatus.ACTIVE).exists():
        raise Conflict("Clôturez d'abord la session : des contrôles restent à faire.", code="active_cohorts")
    return _transition(
        actor=actor, session=session, allowed={S.IN_PROGRESS}, target=S.CLOSED, action="close", reason=reason
    )


@transaction.atomic
def archive_session(*, actor, session, reason=""):
    return _transition(
        actor=actor, session=session, allowed={S.CLOSED}, target=S.ARCHIVED, action="archive", reason=reason
    )


@transaction.atomic
def delete_draft_session(*, actor, session):
    """CDC §8.2 : une session démarrée ne se supprime jamais ; seul un brouillon vide le peut.

    Sa promotion part avec elle, sauf si des séances, inscriptions ou contenus y sont déjà rattachés.
    """
    if session.status in STARTED_STATUSES:
        raise Conflict("Une session démarrée ne peut pas être supprimée.", code="session_started")
    require_status(session, {S.DRAFT}, action="supprimer")
    if session.enrollments.exists():
        raise Conflict("Cette session a des inscriptions.", code="has_enrollments")
    trainers = sorted(
        {a.trainer.user.get_full_name() for c in session.cohorts.all() for a in c.assignments.all()}
    )
    try:
        with transaction.atomic():
            for cohort in session.cohorts.all():
                cohort.delete()
    except ProtectedError as error:
        raise Conflict(
            "Des séances ou des contenus sont déjà rattachés à cette session : elle ne peut plus être "
            "supprimée.",
            code="has_cohorts",
        ) from error
    record_audit(
        actor=actor,
        action="session.delete",
        target=session,
        before={"label": session.label, "trainers": trainers},
    )
    session.delete()


# --- Promotion (groupe d'apprenants de la session) ---

COHORT_FIELDS = ("name", *ORGANISATION_FIELDS)


@transaction.atomic
def create_cohort(*, actor, session, data):
    """Appelé par `create_session` : une seule promotion par session, au libellé de la session."""
    require_status(session, {S.DRAFT, S.PUBLISHED, S.SUSPENDED, S.IN_PROGRESS}, action="organiser")
    if session.cohorts.exists():
        raise Conflict("Cette session a déjà son groupe d'apprenants.", code="cohort_exists")
    cohort = Cohort(session=session, name=session.label[:120])
    for field in COHORT_FIELDS:
        if field in data:
            setattr(cohort, field, data[field])
    _save(cohort)
    # Une ligne d'avancement par module du programme, à l'état « prévu ».
    CohortModule.objects.bulk_create(
        CohortModule(cohort=cohort, module=module) for module in session.course.modules.all()
    )
    return cohort


@transaction.atomic
def update_cohort(*, actor, cohort, data):
    """Organisation seule : le nom suit le libellé de la session."""
    require_status(cohort, {CohortStatus.ACTIVE}, action="modifier")
    for field in ORGANISATION_FIELDS:
        if field in data:
            setattr(cohort, field, data[field])
    return _save(cohort)


@transaction.atomic
def assign_trainer(*, actor, cohort, trainer, role, start_date):
    require_status(cohort, {CohortStatus.ACTIVE}, action="affecter un formateur")
    if trainer.status != "active" or not trainer.user.is_active:
        raise ValidationError({"trainer": "Ce formateur n'est pas actif."})
    # Chevauchement avec la nouvelle affectation (sans fin) : celles qui courent encore à sa date de début.
    # Un formateur principal qui termine aujourd'hui peut ainsi être remplacé dès demain.
    active = cohort.assignments.active(on=start_date)
    if active.filter(trainer=trainer).exists():
        raise Conflict("Ce formateur est déjà affecté à cette session.", code="already_assigned")
    if role == TrainerRole.LEAD and active.filter(role=TrainerRole.LEAD).exists():
        raise Conflict("Cette session a déjà un formateur principal en cours.", code="lead_exists")
    assignment = CohortTrainer(cohort=cohort, trainer=trainer, role=role, start_date=start_date)
    _save(assignment)
    record_audit(
        actor=actor,
        action="cohort.trainer.assign",
        target=cohort,
        after={"trainer": trainer.user.get_full_name(), "role": role, "start_date": str(start_date)},
    )
    return assignment


@transaction.atomic
def end_assignment(*, actor, assignment, end_date=None):
    if assignment.end_date is not None and assignment.end_date <= timezone.localdate():
        raise Conflict("Cette affectation est déjà terminée.", code="already_ended")
    end_date = end_date or timezone.localdate()
    if end_date < assignment.start_date:
        raise ValidationError({"end_date": "La fin ne peut pas précéder le début de l'affectation."})
    assignment.end_date = end_date
    assignment.save(update_fields=["end_date", "updated_at"])
    record_audit(
        actor=actor,
        action="cohort.trainer.end",
        target=assignment.cohort,
        after={"trainer": assignment.trainer.user.get_full_name(), "end_date": str(end_date)},
    )
    return assignment


@transaction.atomic
def set_module_progress(*, actor, progress, status):
    require_status(progress.cohort, {CohortStatus.ACTIVE}, action="mettre à jour l'avancement")
    today = timezone.localdate()
    progress.status = status
    if status == ModuleProgress.PLANNED:
        progress.started_at = progress.done_at = None
    elif status == ModuleProgress.IN_PROGRESS:
        progress.started_at = progress.started_at or today
        progress.done_at = None
    else:
        progress.started_at = progress.started_at or today
        progress.done_at = today
    progress.save(update_fields=["status", "started_at", "done_at"])
    return progress
