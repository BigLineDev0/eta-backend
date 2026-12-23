"""Dossiers apprenants et inscriptions (REGLES_METIER §3).

- Une inscription naît `pending` (conversion d'une demande, ou création par l'administration).
- La confirmation est une action humaine explicite : jamais déclenchée par un paiement.
- Chaque changement de statut ou de promotion est inscrit dans l'historique ; les opérations
  sensibles (§9) sont aussi journalisées, dans la même transaction.
"""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.accounts import services as accounts
from apps.accounts.emails import send_invitation
from apps.admissions.choices import LeadStatus
from apps.admissions.models import Lead
from apps.cohorts.choices import CohortStatus, SessionStatus
from apps.communications import events
from apps.finance.services import generate_schedule
from common.audit import record_audit
from common.exceptions import Conflict
from common.mail import after_commit
from common.sequences import next_reference
from common.transitions import require_status

from . import emails
from .choices import CANCELLABLE_STATUSES, SEAT_STATUSES, ChangeField, EnrollmentStatus
from .models import Enrollment, EnrollmentStatusChange, StudentDocument, StudentProfile

E = EnrollmentStatus

# Sessions où l'on peut encore inscrire ou confirmer (pas de brouillon, de session terminée ou archivée).
ENROLLABLE_SESSION_STATUSES = frozenset({SessionStatus.PUBLISHED, SessionStatus.IN_PROGRESS})
USER_FIELDS = ("first_name", "last_name", "phone")
PROFILE_FIELDS = ("city", "situation", "level")
FROZEN_FIELDS = (
    "registration_fee", "monthly_fee", "installments_count", "first_installment_date",
    "registration_fee_due", "partial_payment_allowed", "other_fees",
)  # fmt: skip


def _plain(value):
    if value is None or isinstance(value, bool | int | list | dict | str):
        return value
    return str(value)


def _author(actor):
    return actor if getattr(actor, "is_authenticated", False) else None


def _require_reason(reason, message):
    reason = (reason or "").strip()
    if not reason:
        raise ValidationError({"reason": message})
    return reason


def _record_change(enrollment, *, actor, field, before, after, reason=""):
    return EnrollmentStatusChange.objects.create(
        enrollment=enrollment,
        field=field,
        from_value=str(before or ""),
        to_value=str(after or ""),
        reason=reason,
        author=_author(actor),
    )


def _set_status(enrollment, *, actor, status, reason="", extra_fields=()):
    before = enrollment.status
    enrollment.status = status
    enrollment.save(update_fields=["status", "updated_at", *extra_fields])
    _record_change(
        enrollment, actor=actor, field=ChangeField.STATUS, before=before, after=status, reason=reason
    )
    return before


# --- Dossiers ---


def ensure_profile(user, *, lead=None):
    """Retrouve le dossier d'un compte apprenant ou le crée ; complète les champs vides depuis la demande."""
    profile = StudentProfile.objects.filter(user=user).first()
    if profile is None:
        profile = StudentProfile(user=user, reference=next_reference("APP", "student"))
    if lead is not None:
        profile.situation = profile.situation or lead.situation
        profile.level = profile.level or lead.level
        profile.origin_lead = profile.origin_lead or lead
    profile.full_clean()
    profile.save()
    if lead is not None:
        # Les pièces de la candidature suivent l'apprenant (ADM-007 : sans ressaisie).
        StudentDocument.objects.filter(lead=lead, student__isnull=True).update(student=profile)
    return profile


@transaction.atomic
def create_student(*, actor, data, request=None):
    """Création manuelle d'un dossier (hors conversion) : compte sans mot de passe, invitation envoyée."""
    user = accounts.create_student_account(
        actor=actor,
        email=data["email"],
        first_name=data["first_name"],
        last_name=data["last_name"],
        phone=data.get("phone", ""),
        request=request,
    )
    profile = ensure_profile(user)
    for field in PROFILE_FIELDS:
        if field in data:
            setattr(profile, field, data[field])
    profile.full_clean()
    profile.save()
    transaction.on_commit(lambda: send_invitation(user))
    return profile


@transaction.atomic
def update_student(*, actor, profile, data):
    user = profile.user
    user_changed = [f for f in USER_FIELDS if f in data and getattr(user, f) != data[f]]
    for field in user_changed:
        setattr(user, field, data[field])
    if user_changed:
        user.full_clean(exclude=["password"])
        user.save(update_fields=[*user_changed, "updated_at"])
    profile_changed = [
        f for f in (*PROFILE_FIELDS, "internal_note") if f in data and getattr(profile, f) != data[f]
    ]
    for field in profile_changed:
        setattr(profile, field, data[field])
    if profile_changed:
        profile.full_clean()
        profile.save(update_fields=[*profile_changed, "updated_at"])
    return profile


# --- Capacité (FOR-008) ---


def seats_taken(*, session=None, cohort=None, exclude=None) -> int:
    queryset = Enrollment.objects.filter(status__in=SEAT_STATUSES)
    queryset = queryset.filter(cohort=cohort) if cohort is not None else queryset.filter(session=session)
    if exclude is not None:
        queryset = queryset.exclude(pk=exclude.pk)
    return queryset.count()


def check_capacity(*, actor, target, label, force=False, reason="", exclude=None):
    """Capacité atteinte : refus (409), sauf dépassement forcé par la fonction admin, avec un motif."""
    if target.capacity is None:
        return
    kwargs = {"cohort": target} if label == "promotion" else {"session": target}
    taken = seats_taken(exclude=exclude, **kwargs)
    if taken < target.capacity:
        return
    if not force:
        raise Conflict(
            f"Capacité de la {label} atteinte ({taken}/{target.capacity}). "
            "Seule la fonction admin peut la dépasser, avec un motif.",
            code="capacity_reached",
        )
    if not actor.has_capability("capacity.override"):
        raise PermissionDenied("Seule la fonction admin peut dépasser la capacité.")
    reason = _require_reason(reason, "Motif obligatoire pour dépasser la capacité.")
    record_audit(
        actor=actor,
        action="capacity.override",
        target=target,
        before={"seats_taken": taken, "capacity": target.capacity},
        reason=reason,
    )


def _signal_free_seat(enrollment, *, actor):
    """Liste d'attente (ADM-010) : prévient l'équipe quand une session complète retrouve une place."""
    session = enrollment.session
    if session.capacity is None or session.status not in ENROLLABLE_SESSION_STATUSES:
        return
    if seats_taken(session=session) != session.capacity - 1:
        return
    waiting = list(
        Lead.objects.filter(status=LeadStatus.WAITING)
        .filter(Q(preferred_session=session) | Q(preferred_session__isnull=True, course_id=session.course_id))
        .select_related("owner")
        .order_by("created_at", "pk")
    )
    if waiting:
        events.seat_available(session, waiting=waiting, actor=actor)


# --- Inscriptions ---


def _validate_cohort(enrollment_session, cohort):
    if cohort.session_id != enrollment_session.pk:
        raise ValidationError({"cohort": "Ce groupe n'appartient pas à la session de l'inscription."})
    if cohort.status != CohortStatus.ACTIVE:
        raise Conflict("Cette session est clôturée.", code="cohort_not_active")


@transaction.atomic
def create_enrollment(*, actor, student, session, cohort=None, force_capacity=False, reason=""):
    """Inscription `pending` (conversion ou création par l'administration). Ne confirme rien."""
    if session.status not in ENROLLABLE_SESSION_STATUSES:
        raise Conflict(
            f"Session « {session.get_status_display()} » : inscription impossible.", code="invalid_transition"
        )
    if Enrollment.objects.filter(student=student, session=session).exclude(status=E.CANCELLED).exists():
        raise Conflict("Cet apprenant est déjà inscrit à cette session.", code="already_enrolled")
    check_capacity(actor=actor, target=session, label="session", force=force_capacity, reason=reason)
    if cohort is None:
        # Une session = une promotion : l'inscription rejoint d'office le groupe de la session.
        cohort = session.cohorts.filter(status=CohortStatus.ACTIVE).first()
    if cohort is not None:
        _validate_cohort(session, cohort)
        check_capacity(actor=actor, target=cohort, label="promotion", force=force_capacity, reason=reason)
    enrollment = Enrollment.objects.create(
        student=student, session=session, cohort=cohort, status=E.PENDING, created_by=_author(actor)
    )
    _record_change(enrollment, actor=actor, field=ChangeField.STATUS, before="", after=E.PENDING)
    if cohort is not None:
        _record_change(enrollment, actor=actor, field=ChangeField.COHORT, before="", after=cohort.name)
    return enrollment


MAX_GROUP_ENROLLMENT = 50


@transaction.atomic
def enroll_students(*, actor, session, students, force_capacity=False, reason="", request=None):
    """Inscrit et confirme plusieurs apprenants déjà enregistrés sur une session (décision du 23/12/2026).

    Tout ou rien : si un apprenant ne peut pas être inscrit (déjà inscrit, capacité atteinte, session
    fermée), aucune inscription n'est créée et le message nomme l'apprenant concerné. Chaque inscription
    est confirmée comme d'habitude (conditions figées, échéancier, e-mail de confirmation). Aucun paiement
    n'intervient.
    """
    unique = list({student.pk: student for student in students}.values())
    if not unique:
        raise ValidationError({"students": "Choisissez au moins un apprenant."})
    if len(unique) > MAX_GROUP_ENROLLMENT:
        raise ValidationError({"students": f"{MAX_GROUP_ENROLLMENT} apprenants au plus par envoi."})
    enrollments = []
    for student in unique:
        try:
            enrollment = create_enrollment(
                actor=actor, student=student, session=session, force_capacity=force_capacity, reason=reason
            )
        except Conflict as exc:
            name = student.user.get_full_name() or student.reference
            raise Conflict(
                f"{name} : {exc.detail}", code=getattr(exc.detail, "code", None), extra=exc.extra
            ) from exc
        enrollments.append(confirm(actor=actor, enrollment=enrollment, request=request))
    record_audit(
        actor=actor,
        action="session.enroll_students",
        target=session,
        after={"enrollments": [item.pk for item in enrollments], "forced": bool(force_capacity)},
        reason=(reason or "").strip(),
        request=request,
    )
    return enrollments


@transaction.atomic
def assign_cohort(*, actor, enrollment, cohort, reason="", force_capacity=False):
    """Affectation à une promotion de la même session (ADM-008) ; un changement exige un motif."""
    require_status(enrollment, CANCELLABLE_STATUSES, action="affecter à une promotion")
    if enrollment.cohort_id == cohort.pk:
        raise Conflict("L'inscription est déjà dans cette session.", code="already_assigned")
    _validate_cohort(enrollment.session, cohort)
    previous = enrollment.cohort
    reason = (reason or "").strip()
    if previous is not None:
        reason = _require_reason(reason, "Motif obligatoire pour changer de groupe.")
    check_capacity(
        actor=actor, target=cohort, label="promotion", force=force_capacity, reason=reason, exclude=enrollment
    )
    enrollment.cohort = cohort
    enrollment.save(update_fields=["cohort", "updated_at"])
    _record_change(
        enrollment,
        actor=actor,
        field=ChangeField.COHORT,
        before=previous.name if previous else "",
        after=cohort.name,
        reason=reason,
    )
    if previous is not None:
        record_audit(
            actor=actor,
            action="enrollment.cohort.change",
            target=enrollment,
            before={"cohort": previous.pk},
            after={"cohort": cohort.pk},
            reason=reason,
        )
    return enrollment


def _check_terms(session):
    """Les conditions doivent être renseignées pour figer l'inscription et générer l'échéancier."""
    errors = []
    if session.registration_fee is None:
        errors.append("les frais d'inscription")
    if session.monthly_fee is None:
        errors.append("la mensualité")
    elif session.monthly_fee and not session.installments_count:
        errors.append("le nombre de mensualités")
    if errors:
        raise ValidationError(
            f"Conditions commerciales de la session incomplètes : renseignez {', '.join(errors)}."
        )


@transaction.atomic
def confirm(*, actor, enrollment, request=None):
    """Confirmation (§3.1) : conditions figées, échéancier généré, compte réactivé s'il le faut."""
    require_status(enrollment, {E.PENDING}, action="confirmer")
    session = enrollment.session
    if session.status not in ENROLLABLE_SESSION_STATUSES:
        raise Conflict(
            f"Session « {session.get_status_display()} » : confirmation impossible.",
            code="invalid_transition",
        )
    _check_terms(session)
    for field in FROZEN_FIELDS:
        setattr(enrollment, field, getattr(session, field))
    enrollment.confirmed_at, enrollment.confirmed_by = timezone.now(), actor
    _set_status(
        enrollment,
        actor=actor,
        status=E.CONFIRMED,
        extra_fields=[*FROZEN_FIELDS, "confirmed_at", "confirmed_by"],
    )
    installments = generate_schedule(enrollment)
    user = enrollment.student.user
    if not user.is_active:
        accounts.reactivate(
            actor=actor,
            user=user,
            reason=f"Confirmation de l'inscription n° {enrollment.pk}",
            request=request,
        )
    record_audit(
        actor=actor,
        action="enrollment.confirm",
        target=enrollment,
        before={"status": E.PENDING},
        after={
            "status": E.CONFIRMED,
            **{field: _plain(getattr(enrollment, field)) for field in FROZEN_FIELDS},
            "installments": len(installments),
        },
        request=request,
    )
    after_commit(lambda: emails.send_enrollment_confirmed(enrollment))
    return enrollment


@transaction.atomic
def suspend(*, actor, enrollment, reason):
    reason = _require_reason(reason, "Motif obligatoire pour suspendre une inscription.")
    require_status(enrollment, {E.CONFIRMED}, action="suspendre")
    _set_status(enrollment, actor=actor, status=E.SUSPENDED, reason=reason)
    record_audit(
        actor=actor,
        action="enrollment.suspend",
        target=enrollment,
        before={"status": E.CONFIRMED},
        after={"status": E.SUSPENDED},
        reason=reason,
    )
    return enrollment


@transaction.atomic
def resume(*, actor, enrollment, reason=""):
    require_status(enrollment, {E.SUSPENDED}, action="reprendre")
    _set_status(enrollment, actor=actor, status=E.CONFIRMED, reason=(reason or "").strip())
    return enrollment


@transaction.atomic
def complete(*, actor, enrollment, reason):
    """Parcours terminé : posé par la clôture de la promotion (parcours G), qui journalise l'ensemble."""
    require_status(enrollment, {E.CONFIRMED}, action="terminer le parcours")
    _set_status(enrollment, actor=actor, status=E.COMPLETED, reason=reason)
    return enrollment


@transaction.atomic
def cancel(*, actor, enrollment, reason):
    """Annulation avant le démarrage de la session (§3.1). Après : interruption, par le module de suivi.

    Les échéances déjà générées ne sont pas annulées automatiquement : la fonction finances décide.
    """
    reason = _require_reason(reason, "Motif obligatoire pour annuler une inscription.")
    require_status(enrollment, CANCELLABLE_STATUSES, action="annuler")
    if enrollment.session.has_started:
        raise Conflict(
            "La session a démarré : une interruption se confirme depuis le suivi des apprenants.",
            code="session_started",
        )
    enrollment.ended_at = timezone.localdate()
    before = _set_status(
        enrollment, actor=actor, status=E.CANCELLED, reason=reason, extra_fields=["ended_at"]
    )
    record_audit(
        actor=actor,
        action="enrollment.cancel",
        target=enrollment,
        before={"status": before},
        after={"status": E.CANCELLED},
        reason=reason,
    )
    _signal_free_seat(enrollment, actor=actor)
    return enrollment


# --- Suivi du décrochage (appelé par le module `retention`) ---


def set_participation(*, actor, enrollment, value, reason=""):
    """Statut de participation (CDC §10.3), historisé. Ne change jamais le statut de l'inscription."""
    before = enrollment.participation_status
    if before == value:
        return enrollment
    enrollment.participation_status = value
    enrollment.save(update_fields=["participation_status", "updated_at"])
    _record_change(
        enrollment,
        actor=actor,
        field=ChangeField.PARTICIPATION_STATUS,
        before=before,
        after=value,
        reason=reason,
    )
    return enrollment


def withdraw(*, actor, enrollment, reason_category, reason_label):
    """Interruption confirmée (REGLES_METIER §7.4), appelée par la confirmation d'abandon du module de suivi.

    Les échéances futures ne sont pas annulées : la fonction finances décide (remise motivée).
    """
    require_status(enrollment, {E.CONFIRMED, E.SUSPENDED}, action="confirmer l'interruption")
    enrollment.ended_at = timezone.localdate()
    enrollment.end_reason = reason_category
    before = _set_status(
        enrollment,
        actor=actor,
        status=E.WITHDRAWN,
        reason=reason_label,
        extra_fields=["ended_at", "end_reason"],
    )
    record_audit(
        actor=actor,
        action="enrollment.withdraw",
        target=enrollment,
        before={"status": before},
        after={"status": E.WITHDRAWN},
        reason=reason_label,
    )
    _signal_free_seat(enrollment, actor=actor)
    return enrollment


# --- Documents du dossier (ADM-005, APP-006) ---


@transaction.atomic
def add_document(*, actor, kind, title, upload, student=None, lead=None, shared=False, request=None):
    if bool(student) == bool(lead):
        raise ValidationError({"student": "Indiquez un dossier apprenant ou une demande, pas les deux."})
    document = StudentDocument.objects.create(
        student=student,
        lead=lead,
        kind=kind,
        title=title,
        file=upload,
        file_size=upload.size,
        shared_with_student=shared,
        uploaded_by=_author(actor),
    )
    record_audit(
        actor=actor,
        action="document.add",
        target=document,
        after={"title": title, "kind": kind, "owner": str(student or lead)},
        request=request,
    )
    return document


@transaction.atomic
def share_document(*, document, shared):
    document.shared_with_student = shared
    document.save(update_fields=["shared_with_student"])
    return document


@transaction.atomic
def remove_document(*, actor, document, reason, request=None):
    """Retrait motivé : le document n'est plus proposé, son fichier et la trace sont conservés."""
    reason = _require_reason(reason, "Indiquez le motif du retrait.")
    document.removed_at = timezone.now()
    document.save(update_fields=["removed_at"])
    record_audit(
        actor=actor,
        action="document.remove",
        target=document,
        before={"title": document.title, "file": document.file.name},
        reason=reason,
        request=request,
    )
