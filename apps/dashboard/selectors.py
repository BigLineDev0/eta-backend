"""Indicateurs des tableaux de bord (CDC §14, REGLES_METIER §10). Lecture seule, aucun modèle.

Chaque calcul réutilise les sélecteurs des modules métier (assiduité, résultats, finances, suivi,
attestations) : une seule formule par indicateur dans tout le projet. Une valeur non calculable vaut
`None` (jamais 0), une liste sans donnée est vide.
"""

import datetime
from decimal import Decimal

from django.db.models import Count, Max, OuterRef, Q, Subquery
from django.utils import timezone

from apps.admissions.choices import MANUAL_ACTIVITY_KINDS, LeadStatus, OriginChannel
from apps.admissions.models import Lead, LeadActivity
from apps.attendance.models import Attendance
from apps.attendance.services import attendance_summary
from apps.catalog.models import Module
from apps.certificates.choices import CertificateStatus, EligibilityState
from apps.certificates.models import Certificate
from apps.certificates.selectors import cohort_eligibility
from apps.cohorts.choices import CohortStatus, SessionStatus, TrainerRole
from apps.cohorts.models import Cohort, CohortTrainer, Session
from apps.finance import selectors as finance
from apps.finance.choices import PaymentStatus
from apps.finance.models import Payment, PaymentReminder
from apps.learning.models import Submission
from apps.learning.selectors import cohort_results
from apps.retention.choices import CLOSED_STATES, AlertState, EventKind
from apps.retention.models import Alert, AlertEvent
from apps.retention.selectors import dropout_reasons
from apps.schedules.choices import ACTIVE_STATUSES, SeanceStatus
from apps.schedules.models import Seance
from apps.students.choices import EnrollmentStatus as E
from apps.students.models import Enrollment
from common.scopes import enrollment_scope

S = LeadStatus
# Étapes du parcours d'admission : une demande « atteint » une étape si son statut actuel ou un
# statut qu'elle a eu en fait partie (l'historique des statuts est dans `LeadActivity`).
FUNNEL = (
    ("received", None),
    ("contacted", {S.IN_DISCUSSION, S.PRE_REGISTERED, S.ACCEPTED, S.WAITING, S.REFUSED, S.CONVERTED}),
    ("pre_registered", {S.PRE_REGISTERED, S.ACCEPTED, S.WAITING, S.REFUSED, S.CONVERTED}),
    ("accepted", {S.ACCEPTED, S.CONVERTED}),
    ("converted", {S.CONVERTED}),
)
# Inscriptions « commencées » : cohorte de calcul du taux d'abandon.
STARTED_ENROLLMENTS = (E.CONFIRMED, E.SUSPENDED, E.COMPLETED, E.WITHDRAWN)
# Apprenants évaluables pour le taux de réussite d'une promotion clôturée (hors interruption).
EVALUABLE_ENROLLMENTS = (E.CONFIRMED, E.SUSPENDED, E.COMPLETED)
FINISHED_COHORTS = (CohortStatus.CLOSED, CohortStatus.ARCHIVED)
MONTHS = 6


def ratio(numerator, denominator):
    return round(numerator / denominator, 4) if denominator else None


def cohort_scope(*, course=None, session=None, cohort=None) -> Q:
    q = Q()
    if course:
        q &= Q(session__course=course)
    if session:
        q &= Q(session=session)
    if cohort:
        q &= Q(pk=cohort.pk)
    return q


def _in_period(field, start, end) -> Q:
    q = Q(**{f"{field}__lte": end})
    if start:
        q &= Q(**{f"{field}__gte": start})
    return q


def meta(start, end, scope) -> dict:
    return {
        "period": {"from": start, "to": end},
        "scope": {key: (value.pk if value else None) for key, value in scope.items()},
    }


# --- Briques communes ---


def lead_trainer(cohort) -> str | None:
    assignment = (
        CohortTrainer.objects.active()
        .filter(cohort=cohort, role=TrainerRole.LEAD)
        .select_related("trainer__user")
        .first()
    )
    return assignment.trainer.user.get_full_name() if assignment else None


def attendance_rate(attendances, start=None, end=None):
    """Taux §6.3 sur les séances tenues de la période (toutes si `start` et `end` sont nuls)."""
    if end:
        attendances = attendances.filter(seance__starts_at__date__lte=end)
    if start:
        attendances = attendances.filter(seance__starts_at__date__gte=start)
    summary = attendance_summary(attendances)
    return summary["rate"], summary["counts"]


def cohort_overview(cohort, *, start=None, end=None, now=None) -> dict:
    """Ligne « promotion » des tableaux de bord : effectif, assiduité, résultats, programme."""
    results = cohort_results(cohort, now=now, with_students=False)
    rate, _ = attendance_rate(Attendance.objects.filter(seance__cohort=cohort), start, end)
    progress = dict(cohort.module_progress.order_by().values_list("status").annotate(n=Count("pk")))
    return {
        "id": cohort.pk,
        "name": cohort.name,
        "short_name": cohort.short_name,
        "course": cohort.session.course,
        "lead_trainer": lead_trainer(cohort),
        "students_count": Enrollment.objects.filter(
            cohort=cohort, status__in=Enrollment.SEAT_STATUSES
        ).count(),
        "attendance_rate": rate,
        "average": results["average"],
        "completion_rate": results["completion_rate"],
        "modules_done": progress.get("done", 0),
        "modules_total": Module.objects.filter(course=cohort.session.course_id).count(),
        "open_alerts": Alert.objects.filter(enrollment__cohort=cohort)
        .exclude(state__in=CLOSED_STATES)
        .count(),
    }


def pending_roll_calls(seances, now=None):
    """Séances commencées, ni annulées ni reportées, dont l'appel n'est pas saisi."""
    now = now or timezone.now()
    return (
        seances.filter(status__in=ACTIVE_STATUSES, starts_at__lte=now, attendance_taken_at__isnull=True)
        .select_related("cohort", "trainer__user", "module")
        .order_by("starts_at")
    )


def submissions_to_grade(submissions):
    """Rendus déposés dont la note n'est pas publiée (brouillons compris), comme `submissions/to-grade/`."""
    return submissions.filter(submitted_at__isnull=False).exclude(grade__published_at__isnull=False)


# --- Direction (PIL-001) ---


def leads_block(*, start, end, course=None) -> dict:
    """Demandes reçues sur la période, prise en charge, conversion, parcours et origines.

    Les demandes n'ont qu'une formation visée : seul le filtre `course` s'applique.
    Exclues : les demandes annulées comme doublons (annulées et signalées en doublon).
    """
    leads = Lead.objects.filter(_in_period("created_at__date", start, end))
    if course:
        leads = leads.filter(course=course)
    leads = leads.exclude(status=S.CANCELLED, possible_duplicate_of__isnull=False)
    rows = list(leads.values("pk", "status", "owner_id", "origin_channel"))
    ids = [row["pk"] for row in rows]
    reached = {row["pk"]: {row["status"]} for row in rows}
    for lead_id, status in (
        LeadActivity.objects.filter(lead__in=ids).exclude(to_status="").values_list("lead_id", "to_status")
    ):
        reached[lead_id].add(status)
    handled_ids = set(
        LeadActivity.objects.filter(lead__in=ids, kind__in=MANUAL_ACTIVITY_KINDS).values_list(
            "lead_id", flat=True
        )
    )
    received = len(rows)
    funnel = []
    for code, statuses in FUNNEL:
        count = received if statuses is None else sum(1 for pk in ids if reached[pk] & statuses)
        funnel.append({"step": code, "count": count})
    contacted = funnel[1]["count"]
    converted = funnel[-1]["count"]
    origins = {}
    for row in rows:
        origins[row["origin_channel"]] = origins.get(row["origin_channel"], 0) + 1
    handled = sum(1 for row in rows if row["owner_id"] and row["pk"] in handled_ids)
    return {
        "received": received,
        "handled_rate": ratio(handled, received),
        "conversion_rate": ratio(converted, contacted),
        "funnel": funnel,
        "by_origin": [
            {"channel": channel.value, "label": channel.label, "count": origins.get(channel.value, 0)}
            for channel in OriginChannel
            if origins.get(channel.value)
        ],
    }


def headcount_block(*, start, end, scope) -> dict:
    enrollments = Enrollment.objects.filter(enrollment_scope(**scope))
    in_training = enrollments.filter(status=E.CONFIRMED, cohort__status=CohortStatus.ACTIVE)
    by_course = (
        in_training.values("session__course", "session__course__code", "session__course__title")
        .annotate(n=Count("pk"))
        .order_by("-n", "session__course__title")
    )
    sessions = Session.objects.filter(status=SessionStatus.IN_PROGRESS)
    if scope["course"]:
        sessions = sessions.filter(course=scope["course"])
    if scope["session"]:
        sessions = sessions.filter(pk=scope["session"].pk)
    if scope["cohort"]:
        sessions = sessions.filter(pk=scope["cohort"].session_id)
    return {
        "in_training": in_training.count(),
        "started_total": enrollments.filter(status__in=STARTED_ENROLLMENTS).count(),
        "confirmed_in_period": enrollments.filter(
            confirmed_at__isnull=False, **_period_kwargs("confirmed_at__date", start, end)
        ).count(),
        "active_sessions": sessions.count(),
        "by_course": [
            {
                "course": {
                    "id": row["session__course"],
                    "code": row["session__course__code"],
                    "title": row["session__course__title"],
                },
                "in_training": row["n"],
            }
            for row in by_course
        ],  # fmt: skip
    }


def _period_kwargs(field, start, end) -> dict:
    kwargs = {f"{field}__lte": end}
    if start:
        kwargs[f"{field}__gte"] = start
    return kwargs


def attendance_block(*, start, end, scope) -> dict:
    """Taux de présence de la période sur le périmètre, et par promotion en cours."""
    rate, counts = attendance_rate(
        Attendance.objects.filter(enrollment_scope("enrollment__", **scope)), start, end
    )
    cohorts = Cohort.objects.filter(cohort_scope(**scope), status=CohortStatus.ACTIVE).select_related(
        "session__course"
    )
    by_cohort = []
    for cohort in cohorts.order_by("session__start_date", "name"):
        cohort_rate, _ = attendance_rate(Attendance.objects.filter(seance__cohort=cohort), start, end)
        ref = {"id": cohort.pk, "name": cohort.name, "short_name": cohort.short_name}
        by_cohort.append({"cohort": ref, "rate": cohort_rate})
    return {"rate": rate, "counts": counts, "by_cohort": by_cohort}


def success_block(*, scope) -> dict:
    """Taux de réussite : éligibles (ou attestation délivrée) / évaluables des promotions clôturées.

    Indépendant de la période : il porte sur les promotions clôturées du périmètre.
    """
    cohorts = Cohort.objects.filter(cohort_scope(**scope), status__in=FINISHED_COHORTS).select_related(
        "session__course"
    )
    evaluated = succeeded = 0
    for cohort in cohorts:
        for row in cohort_eligibility(cohort)["rows"]:
            if row["enrollment_status"] not in EVALUABLE_ENROLLMENTS:
                continue
            evaluated += 1
            if row["all_met"] or row["state"] == EligibilityState.ISSUED:
                succeeded += 1
    return {
        "cohorts": cohorts.count(),
        "evaluated": evaluated,
        "succeeded": succeeded,
        "rate": ratio(succeeded, evaluated),
    }


def dropout_block(*, start, end, scope) -> dict:
    enrollments = Enrollment.objects.filter(enrollment_scope(**scope))
    started = enrollments.filter(status__in=STARTED_ENROLLMENTS).count()
    withdrawn = enrollments.filter(status=E.WITHDRAWN)
    reasons = dropout_reasons(start=start, end=end, **scope)
    return {
        "confirmed_in_period": withdrawn.filter(
            ended_at__isnull=False, **_period_kwargs("ended_at", start, end)
        ).count(),
        "withdrawn_total": withdrawn.count(),
        "rate": ratio(withdrawn.count(), started),
        "reasons": [row for row in reasons["reasons"] if row["count"]],
    }


def alerts_block(*, start, end, scope) -> dict:
    """Alertes en cours par état et « retour après intervention » (stabilisées / passées par
    l'accompagnement puis clôturées sur la période)."""
    alerts = Alert.objects.filter(enrollment_scope("enrollment__", **scope))
    open_by_state = dict(
        alerts.exclude(state__in=CLOSED_STATES).order_by().values_list("state").annotate(n=Count("pk"))
    )
    closed = alerts.filter(closed_at__isnull=False, **_period_kwargs("closed_at__date", start, end))
    supported_ids = set(
        AlertEvent.objects.filter(
            alert__in=closed, kind=EventKind.STATE_CHANGE, payload__to_state=AlertState.SUPPORT
        ).values_list("alert_id", flat=True)
    )
    stabilized = closed.filter(pk__in=supported_ids, state=AlertState.STABILIZED).count()
    return {
        "open": sum(open_by_state.values()),
        "open_by_state": open_by_state,
        "closed_in_period": closed.count(),
        "return_rate": ratio(stabilized, len(supported_ids)),
    }


def monthly_finance(*, end, scope) -> list[dict]:
    """Attendu et encaissé des six derniers mois jusqu'à `end` (mois en cours arrêté à `end`)."""
    months = []
    year, month = end.year, end.month
    for _ in range(MONTHS):
        first = datetime.date(year, month, 1)
        last = (first + datetime.timedelta(days=32)).replace(day=1) - datetime.timedelta(days=1)
        data = finance.summary(start=first, end=min(last, end), **scope)
        months.append(
            {"month": first.strftime("%Y-%m"), "expected": data["expected"], "collected": data["collected"]}
        )
        year, month = (year, month - 1) if month > 1 else (year - 1, 12)
    return list(reversed(months))


def direction(*, start, end, course=None, session=None, cohort=None) -> dict:
    scope = {"course": course, "session": session, "cohort": cohort}
    issued = Certificate.objects.filter(
        enrollment_scope("enrollment__", **scope),
        status=CertificateStatus.ISSUED,
        **_period_kwargs("issued_at__date", start, end),
    )
    return {
        **meta(start, end, scope),
        "headcount": headcount_block(start=start, end=end, scope=scope),
        "leads": leads_block(start=start, end=end, course=course),
        "attendance": attendance_block(start=start, end=end, scope=scope),
        "success": success_block(scope=scope),
        "dropouts": dropout_block(start=start, end=end, scope=scope),
        "alerts": alerts_block(start=start, end=end, scope=scope),
        "certificates_issued": issued.count(),
        "finance": finance.summary(start=start, end=end, **scope),
        "monthly": monthly_finance(end=end, scope=scope),
    }


# --- Pédagogie (PIL-002) ---


def pedagogy(*, start, end, course=None, session=None, cohort=None, now=None) -> dict:
    now = now or timezone.now()
    scope = {"course": course, "session": session, "cohort": cohort}
    cohorts = Cohort.objects.filter(cohort_scope(**scope)).select_related("session__course")
    seances = Seance.objects.filter(cohort__in=cohorts)
    today = timezone.localdate()
    alerts = Alert.objects.filter(enrollment_scope("enrollment__", **scope)).exclude(state__in=CLOSED_STATES)
    to_validate = 0
    for item in cohorts.exclude(status=CohortStatus.ARCHIVED):
        to_validate += sum(
            1 for row in cohort_eligibility(item)["rows"] if row["state"] == EligibilityState.ELIGIBLE
        )
    return {
        **meta(start, end, scope),
        "pending_roll_calls": list(pending_roll_calls(seances, now)),
        "seances_today": list(
            seances.filter(starts_at__date=today)
            .filter(status__in=ACTIVE_STATUSES)
            .select_related("cohort", "trainer__user", "module", "room")
            .order_by("starts_at")
        ),
        "alerts": {
            "open": alerts.count(),
            "open_by_state": dict(alerts.order_by().values_list("state").annotate(n=Count("pk"))),
        },
        "submissions_to_grade": submissions_to_grade(
            Submission.objects.filter(assignment__cohort__in=cohorts)
        ).count(),
        "certificates_to_validate": to_validate,
        "cohorts": [
            cohort_overview(item, start=start, end=end, now=now)
            for item in cohorts.filter(status=CohortStatus.ACTIVE).order_by("session__start_date", "name")
        ],
    }


# --- Finances (PIL-002) ---


def finance_dashboard(*, start, end, course=None, session=None, cohort=None, detailed=True, with_leads=True):
    scope = {"course": course, "session": session, "cohort": cohort}
    last_reminder = (
        PaymentReminder.objects.filter(enrollment=OuterRef("enrollment"))
        .values("enrollment")
        .annotate(last=Max("occurred_at"))
        .values("last")
    )
    overdue = (
        finance.overdue_installments()
        .filter(enrollment_scope("enrollment__", **scope))
        .annotate(last_reminder_at=Subquery(last_reminder))
    )
    pending = Payment.objects.filter(
        enrollment_scope("enrollment__", **scope), status=PaymentStatus.PENDING_VERIFICATION
    )
    leads = Lead.objects.filter(status__in=(S.NEW, S.TO_CONTACT))
    if course:
        leads = leads.filter(course=course)
    return {
        **meta(start, end, scope),
        "summary": finance.summary(start=start, end=end, **scope),
        "monthly": monthly_finance(end=min(end, timezone.localdate()), scope=scope),
        "pending_verification": {
            "count": pending.count(),
            "amount": sum(pending.values_list("amount", flat=True), Decimal(0)),
        },
        "leads_to_handle": {
            "count": leads.count(),
            "items": list(
                leads.select_related("course", "owner", "possible_duplicate_of").order_by("-created_at")[:6]
            )
            if with_leads
            else None,
        },
        "overdue_items": list(overdue[:10]) if detailed else None,
        "recent_payments": list(
            Payment.objects.filter(enrollment_scope("enrollment__", **scope))
            .select_related(
                "enrollment__student__user",
                "method",
                "recorded_by",
                "verified_by",
                "cancelled_by",
                "replaces",
                "receipt",
            )
            .prefetch_related(
                "allocations__installment", "refunds__method", "refunds__requested_by", "refunds__decided_by"
            )
            .order_by("-paid_on", "-pk")[:5]
        )
        if detailed
        else None,
    }


# --- Formateur ---


def trainer(user, *, start=None, end=None, now=None) -> dict:
    from apps.cohorts.views import taught_cohorts

    now = now or timezone.now()
    cohorts = (
        Cohort.objects.filter(pk__in=taught_cohorts(user), status=CohortStatus.ACTIVE)
        .select_related("session__course")
        .order_by("session__start_date", "name")
    )
    seances = Seance.objects.filter(cohort__in=Cohort.objects.filter(pk__in=taught_cohorts(user)))
    next_seance = (
        seances.filter(status=SeanceStatus.PLANNED, starts_at__gt=now)
        .select_related("cohort", "trainer__user", "module", "room")
        .order_by("starts_at")
        .first()
    )
    return {
        **meta(start, end, {"course": None, "session": None, "cohort": None}),
        "cohorts": [cohort_overview(item, start=start, end=end, now=now) for item in cohorts],
        "pending_roll_calls": pending_roll_calls(seances, now).count(),
        "submissions_to_grade": submissions_to_grade(
            Submission.objects.filter(
                assignment__cohort__in=Cohort.objects.filter(pk__in=taught_cohorts(user))
            )
        ).count(),
        "learners_to_follow": Alert.objects.filter(enrollment__cohort__in=cohorts)
        .exclude(state__in=CLOSED_STATES)
        .count(),
        "next_seance": next_seance,
        "recent_seances": recent_attendance(seances),
    }


RECENT_SEANCES = 6


def recent_attendance(seances) -> list[dict]:
    """Présence des dernières séances tenues dont l'appel est saisi, de la plus ancienne à la plus récente."""
    held = (
        seances.filter(status=SeanceStatus.HELD, attendance_taken_at__isnull=False)
        .select_related("cohort")
        .order_by("-starts_at")[:RECENT_SEANCES]
    )
    rows = []
    for seance in reversed(list(held)):
        summary = attendance_summary(Attendance.objects.filter(seance=seance))
        rows.append(
            {
                "id": seance.pk,
                "starts_at": seance.starts_at,
                "cohort": {
                    "id": seance.cohort_id,
                    "name": seance.cohort.name,
                    "short_name": seance.cohort.short_name,
                },
                "rate": summary["rate"],
                "counts": summary["counts"],
            }
        )
    return rows
