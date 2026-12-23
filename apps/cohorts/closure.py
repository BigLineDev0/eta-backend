"""Clôture et archivage d'une promotion (parcours G, PIL-007, REGLES_METIER §3.3).

La clôture est refusée tant que la vie de la promotion n'est pas terminée :

- bloquant : appels de séances passées non saisis, séances encore prévues, inscriptions en attente de
  confirmation ;
- levable par une dérogation motivée : rendus déposés sans note publiée.

À la clôture, les inscriptions confirmées passent en « parcours terminé » (historisé) ; les inscriptions
suspendues restent suspendues. Rien n'est supprimé : la promotion reste consultable, puis archivable.
"""

from dataclasses import dataclass, field

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.learning.models import Submission
from apps.schedules.choices import ACTIVE_STATUSES, SeanceStatus
from apps.schedules.models import Seance
from apps.students import services as student_services
from apps.students.choices import EnrollmentStatus
from common.audit import record_audit
from common.exceptions import Conflict
from common.transitions import require_status

from . import services as session_services
from .choices import CohortStatus, SessionStatus

E = EnrollmentStatus


@dataclass
class ClosureCheck:
    """État des éléments à régler avant la clôture d'une promotion."""

    cohort: object
    pending_roll_calls: list = field(default_factory=list)
    upcoming_seances: list = field(default_factory=list)
    pending_enrollments: list = field(default_factory=list)
    ungraded_submissions: list = field(default_factory=list)
    to_complete: int = 0
    suspended: int = 0

    @property
    def is_active(self):
        return self.cohort.status == CohortStatus.ACTIVE

    @property
    def blocking(self):
        return bool(self.pending_roll_calls or self.upcoming_seances or self.pending_enrollments)

    @property
    def waiver_required(self):
        return bool(self.ungraded_submissions)

    @property
    def can_close(self):
        return self.is_active and not self.blocking

    def counts(self):
        return {
            "pending_roll_calls": len(self.pending_roll_calls),
            "upcoming_seances": len(self.upcoming_seances),
            "pending_enrollments": len(self.pending_enrollments),
            "ungraded_submissions": len(self.ungraded_submissions),
        }


def closure_check(cohort, *, now=None) -> ClosureCheck:
    now = now or timezone.now()
    seances = Seance.objects.filter(cohort=cohort).select_related("module").order_by("starts_at", "pk")
    enrollments = cohort.enrollments.select_related("student__user").order_by("pk")
    return ClosureCheck(
        cohort=cohort,
        # Même définition que les tableaux de bord : séance commencée, ni annulée ni reportée, sans appel.
        pending_roll_calls=list(
            seances.filter(status__in=ACTIVE_STATUSES, starts_at__lte=now, attendance_taken_at__isnull=True)
        ),
        upcoming_seances=list(seances.filter(status=SeanceStatus.PLANNED, starts_at__gt=now)),
        pending_enrollments=list(enrollments.filter(status=E.PENDING)),
        # Même définition que la file de correction : rendu déposé dont la note n'est pas publiée.
        ungraded_submissions=list(
            Submission.objects.filter(assignment__cohort=cohort, submitted_at__isnull=False)
            .exclude(enrollment__status=E.CANCELLED)
            .exclude(grade__published_at__isnull=False)
            .select_related("assignment", "enrollment__student__user")
            .order_by("submitted_at", "pk")
        ),
        to_complete=enrollments.filter(status=E.CONFIRMED).count(),
        suspended=enrollments.filter(status=E.SUSPENDED).count(),
    )


@transaction.atomic
def close_cohort(*, actor, cohort, waiver_reason="", now=None):
    """Clôture la promotion ou lève `Conflict` (409 `closure_blocked`) avec les éléments en attente."""
    cohort = type(cohort).objects.select_for_update().get(pk=cohort.pk)
    require_status(cohort, {CohortStatus.ACTIVE}, action="clôturer")
    now = now or timezone.now()
    check = closure_check(cohort, now=now)
    waiver_reason = (waiver_reason or "").strip()
    if check.blocking:
        raise Conflict(
            "La session ne peut pas encore être clôturée : des éléments restent à régler.",
            code="closure_blocked",
            extra={"pending": check.counts()},
        )
    if check.waiver_required and not waiver_reason:
        raise ValidationError(
            {
                "waiver_reason": (
                    f"{len(check.ungraded_submissions)} rendu(s) sans note publiée : "
                    "corrigez-les ou indiquez le motif de la dérogation."
                )
            }
        )

    completed = []
    for enrollment in cohort.enrollments.filter(status=E.CONFIRMED).order_by("pk"):
        student_services.complete(actor=actor, enrollment=enrollment, reason="Clôture de la session")
        completed.append(enrollment.pk)

    cohort.status = CohortStatus.CLOSED
    cohort.closed_at = now
    cohort.closed_by = actor
    cohort.save(update_fields=["status", "closed_at", "closed_by", "updated_at"])
    record_audit(
        actor=actor,
        action="cohort.close",
        target=cohort,
        before={"status": CohortStatus.ACTIVE},
        after={
            "status": CohortStatus.CLOSED,
            "completed_enrollments": completed,
            "ungraded_submissions": [s.pk for s in check.ungraded_submissions],
        },
        reason=waiver_reason,
    )
    # Une session = une promotion : la session en cours se termine avec elle.
    session = cohort.session
    if session.status == SessionStatus.IN_PROGRESS:
        session_services.close_session(actor=actor, session=session, reason=waiver_reason)
    return cohort


@transaction.atomic
def archive_cohort(*, actor, cohort, reason=""):
    """Archive une promotion clôturée ; ses données restent consultables."""
    require_status(cohort, {CohortStatus.CLOSED}, action="archiver")
    cohort.status = CohortStatus.ARCHIVED
    cohort.save(update_fields=["status", "updated_at"])
    record_audit(
        actor=actor,
        action="cohort.archive",
        target=cohort,
        before={"status": CohortStatus.CLOSED},
        after={"status": CohortStatus.ARCHIVED},
        reason=(reason or "").strip(),
    )
    session = cohort.session
    if session.status == SessionStatus.CLOSED:
        session_services.archive_session(actor=actor, session=session, reason=(reason or "").strip())
    return cohort
