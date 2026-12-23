"""Évaluation des règles de signal (DEC-001 à 003).

Chaque règle examine une inscription et renvoie un **fait observé** (ou `None`) : règle, période,
valeurs constatées et une empreinte. L'empreinte identifie les éléments en cause (séances, devoirs,
modules) : un même fait n'est jamais ajouté deux fois à une alerte, ni ne rouvre une alerte clôturée.

Présences : seules comptent les séances tenues dont l'appel est saisi ; une absence justifiée n'est
jamais comptée comme une absence (REGLES_METIER §6.3).
"""

import datetime
from collections import OrderedDict
from decimal import ROUND_HALF_UP, Decimal

from django.core.exceptions import ValidationError
from django.utils import timezone

from apps.attendance.choices import AttendanceStatus as A
from apps.attendance.models import Attendance
from apps.learning.choices import AssignmentStatus, SubmissionMode
from apps.learning.models import Assignment, Grade, Submission
from apps.learning.selectors import on_twenty
from apps.schedules.choices import SeanceStatus

from .choices import RuleCode

TWO_PLACES = Decimal("0.01")

# Paramètres attendus par règle : nom → (type, minimum, maximum).
PARAMS = {
    RuleCode.CONSECUTIVE_ABSENCES: {"count": (int, 1, 50)},
    RuleCode.ABSENCE_RATE: {"window_days": (int, 1, 366), "min_rate": (float, 0.01, 1)},
    RuleCode.REPEATED_LATENESS: {"count": (int, 1, 50), "window_days": (int, 1, 366)},
    RuleCode.MISSING_SUBMISSIONS: {"count": (int, 1, 50)},
    RuleCode.GRADE_DROP: {"drop": (float, 0.5, 20)},
}


def validate_params(code, params):
    expected = PARAMS[code]
    if not isinstance(params, dict) or set(params) != set(expected):
        raise ValidationError({"params": f"Paramètres attendus : {', '.join(expected)}."})
    cleaned = {}
    for name, (kind, low, high) in expected.items():
        value = params[name]
        if (
            isinstance(value, bool)
            or not isinstance(value, int | float)
            or (kind is int and value != int(value))
        ):
            raise ValidationError(
                {"params": f"« {name} » doit être un nombre{' entier' if kind is int else ''}."}
            )
        if not low <= value <= high:
            raise ValidationError({"params": f"« {name} » doit être compris entre {low} et {high}."})
        cleaned[name] = kind(value)
    return cleaned


def _fact(rule, values, keys, period=None, now=None):
    return {
        "rule": rule.code,
        "label": rule.label,
        "level": rule.level,
        "observed_at": (now or timezone.now()).isoformat(),
        "period": period,
        "values": values,
        "fingerprint": f"{rule.code}:{','.join(str(k) for k in keys)}",
    }


def _records(enrollment):
    return Attendance.objects.filter(
        enrollment=enrollment, seance__status=SeanceStatus.HELD, seance__attendance_taken_at__isnull=False
    ).select_related("seance")


def _period(start, end):
    return {"from": timezone.localdate(start).isoformat(), "to": timezone.localdate(end).isoformat()}


def consecutive_absences(rule, enrollment, now):
    count = rule.params["count"]
    latest = list(
        _records(enrollment).exclude(status=A.EXCUSED).order_by("-seance__starts_at", "-pk")[:count]
    )
    if len(latest) < count or any(r.status != A.ABSENT for r in latest):
        return None
    seances = [r.seance for r in reversed(latest)]
    return _fact(
        rule,
        {"count": count, "seances": [timezone.localdate(s.starts_at).isoformat() for s in seances]},
        [s.pk for s in seances],
        _period(seances[0].starts_at, seances[-1].starts_at),
        now,
    )


def absence_rate(rule, enrollment, now):
    start = now - datetime.timedelta(days=rule.params["window_days"])
    records = list(_records(enrollment).filter(seance__starts_at__gte=start, seance__starts_at__lte=now))
    counted = [r for r in records if r.status != A.EXCUSED]
    absent = [r for r in counted if r.status == A.ABSENT]
    if not counted or not absent:
        return None
    rate = len(absent) / len(counted)
    if rate < rule.params["min_rate"]:
        return None
    return _fact(
        rule,
        {"rate": round(rate, 4), "absences": len(absent), "counted_seances": len(counted), **rule.params},
        sorted(r.seance_id for r in absent),
        _period(start, now),
        now,
    )


def repeated_lateness(rule, enrollment, now):
    start = now - datetime.timedelta(days=rule.params["window_days"])
    late = list(
        _records(enrollment).filter(seance__starts_at__gte=start, seance__starts_at__lte=now, status=A.LATE)
    )
    if len(late) < rule.params["count"]:
        return None
    return _fact(
        rule,
        {"lateness": len(late), **rule.params},
        sorted(r.seance_id for r in late),
        _period(start, now),
        now,
    )


def missing_submissions(rule, enrollment, now):
    assignments = Assignment.objects.filter(
        cohort=enrollment.cohort_id, status__in=(AssignmentStatus.PUBLISHED, AssignmentStatus.CLOSED)
    ).exclude(submission_mode=SubmissionMode.NONE)
    due = [a for a in assignments if a.due_at <= now or a.status == AssignmentStatus.CLOSED]
    done = set(
        Submission.objects.filter(enrollment=enrollment, submitted_at__isnull=False).values_list(
            "assignment_id", flat=True
        )
    )
    missing = sorted((a for a in due if a.pk not in done), key=lambda a: (a.due_at, a.pk))
    if len(missing) < rule.params["count"]:
        return None
    return _fact(
        rule,
        {"missing": len(missing), "assignments": [a.title for a in missing], **rule.params},
        [a.pk for a in missing],
        None,
        now,
    )


def mean(values):
    return (sum(values) / len(values)).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def grade_drop(rule, enrollment, now):
    grades = (
        Grade.objects.filter(
            submission__enrollment=enrollment,
            published_at__isnull=False,
            submission__assignment__module__isnull=False,
        )
        .select_related("submission__assignment__module")
        .order_by("submission__assignment__module__order")
    )
    by_module = OrderedDict()
    for grade in grades:
        assignment = grade.submission.assignment
        by_module.setdefault(assignment.module, []).append(on_twenty(grade.score, assignment.max_score))
    if len(by_module) < 2:
        return None
    (previous, before), (last, after) = list(by_module.items())[-2:]
    drop = mean(before) - mean(after)
    if drop < Decimal(str(rule.params["drop"])):
        return None
    return _fact(
        rule,
        {
            "previous_module": previous.title,
            "previous_average": str(mean(before)),
            "last_module": last.title,
            "last_average": str(mean(after)),
            "difference": str(drop),
            **rule.params,
        },
        [previous.pk, last.pk, str(mean(before)), str(mean(after))],
        None,
        now,
    )


EVALUATORS = {
    RuleCode.CONSECUTIVE_ABSENCES: consecutive_absences,
    RuleCode.ABSENCE_RATE: absence_rate,
    RuleCode.REPEATED_LATENESS: repeated_lateness,
    RuleCode.MISSING_SUBMISSIONS: missing_submissions,
    RuleCode.GRADE_DROP: grade_drop,
}


def evaluate(rules, enrollment, now=None):
    now = now or timezone.now()
    return [fact for rule in rules if (fact := EVALUATORS[rule.code](rule, enrollment, now)) is not None]
