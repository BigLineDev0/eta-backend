"""Lectures des ressources, devoirs et rendus, avec le périmètre de chaque type de compte (PED-002).

- Équipe : la pédagogie et l'administration consultent tout (`learning.view`, `grade.view`) ; les
  finances et la direction n'y ont pas accès (matrice REGLES_METIER §1.2).
- Formateur : ses promotions (affectation en cours), et les ressources communes de leurs formations.
- Apprenant : les éléments publiés des promotions où il a une inscription non annulée.
"""

from decimal import ROUND_HALF_UP, Decimal

from django.db.models import Count, Q, QuerySet
from django.utils import timezone

from apps.catalog.models import Course
from apps.cohorts.models import Cohort
from apps.cohorts.views import taught_cohorts
from apps.students.models import Enrollment

from .choices import AssignmentStatus, SubmissionMode, WorkStatus
from .models import Assignment, BankQuestion, Grade, Resource, Submission

VISIBLE_TO_STUDENTS = (AssignmentStatus.PUBLISHED, AssignmentStatus.CLOSED)
# Population des résultats d'une promotion (PED-009) : parcours en cours ou terminé.
RESULT_ENROLLMENT_STATUSES = ("confirmed", "suspended", "completed")
TWO_PLACES = Decimal("0.01")


# --- Périmètres ---


def student_enrollments(user) -> QuerySet:
    return (
        Enrollment.objects.filter(student__user=user, cohort__isnull=False)
        .exclude(status="cancelled")
        .select_related("cohort__session__course", "student__user")
        .order_by("-created_at", "-pk")
    )


def _student_cohorts(user):
    return student_enrollments(user).values("cohort")


def _courses_of(cohorts):
    return Cohort.objects.filter(pk__in=cohorts).values("session__course")


def resource_queryset() -> QuerySet:
    return Resource.objects.select_related("course", "cohort", "module", "seance", "author")


def resources_visible_to(user) -> QuerySet:
    queryset = resource_queryset()
    if user.kind == "trainer":
        cohorts = taught_cohorts(user)
        return queryset.filter(Q(cohort__in=cohorts) | Q(course__in=_courses_of(cohorts)))
    if user.kind == "staff" and user.has_capability("learning.view"):
        return queryset
    return queryset.none()


def bank_courses_of(user):
    """Formations dont l'utilisateur consulte la banque de questions : celles de ses sessions pour un
    formateur, toutes pour la pédagogie et l'administration ; aucune sinon."""
    if user.kind == "trainer":
        return Course.objects.filter(pk__in=_courses_of(taught_cohorts(user)))
    if user.kind == "staff" and user.has_capability("learning.view"):
        return Course.objects.all()
    return Course.objects.none()


def bank_questions_visible_to(user) -> QuerySet:
    return BankQuestion.objects.select_related("course", "author").filter(course__in=bank_courses_of(user))


def resources_of_student(user) -> QuerySet:
    cohorts = _student_cohorts(user)
    return resource_queryset().filter(
        Q(cohort__in=cohorts) | Q(course__in=_courses_of(cohorts)), is_published=True
    )


def assignment_queryset() -> QuerySet:
    # Ordre explicite : les comptages (`with_counts`) regroupent et font perdre l'ordre du modèle.
    return Assignment.objects.select_related("cohort__session__course", "module", "author").order_by(
        "due_at", "pk"
    )


def assignments_visible_to(user) -> QuerySet:
    queryset = assignment_queryset()
    if user.kind == "trainer":
        return queryset.filter(cohort__in=taught_cohorts(user))
    if user.kind == "staff" and user.has_capability("learning.view"):
        return queryset
    return queryset.none()


def with_counts(queryset) -> QuerySet:
    """Rendus déposés et rendus à corriger (sans note publiée), pour les listes de l'équipe."""
    deposited = Q(submissions__submitted_at__isnull=False)
    return queryset.annotate(
        submitted_count=Count("submissions", filter=deposited, distinct=True),
        to_grade_count=Count(
            "submissions",
            filter=deposited
            & (Q(submissions__grade__isnull=True) | Q(submissions__grade__published_at__isnull=True)),
            distinct=True,
        ),
    )


def assignments_of_student(user) -> QuerySet:
    return assignment_queryset().filter(cohort__in=_student_cohorts(user), status__in=VISIBLE_TO_STUDENTS)


def submission_queryset() -> QuerySet:
    return Submission.objects.select_related(
        "assignment__cohort", "assignment__module", "enrollment__student__user", "grade__graded_by"
    )


def submissions_visible_to(user) -> QuerySet:
    queryset = submission_queryset()
    if user.kind == "trainer":
        return queryset.filter(assignment__cohort__in=taught_cohorts(user))
    if user.kind == "staff" and (user.has_capability("learning.view") or user.has_capability("grade.view")):
        return queryset
    if user.kind == "student":
        return queryset.filter(enrollment__student__user=user)
    return queryset.none()


def expected_enrollments(cohort) -> QuerySet:
    from .choices import EXPECTED_ENROLLMENT_STATUSES

    return (
        Enrollment.objects.filter(cohort=cohort, status__in=EXPECTED_ENROLLMENT_STATUSES)
        .select_related("student__user")
        .order_by("student__user__last_name", "student__user__first_name", "pk")
    )


# --- États et calculs ---


def grade_of(submission) -> Grade | None:
    if submission is None:
        return None
    try:
        return submission.grade
    except Grade.DoesNotExist:
        return None


def published_grade(submission) -> Grade | None:
    grade = grade_of(submission)
    return grade if grade is not None and grade.published_at else None


def is_done(submission) -> bool:
    """Rendu déposé, ou évaluation sans rendu notée et publiée."""
    return submission is not None and (
        submission.submitted_at is not None or published_grade(submission) is not None
    )


def work_status(assignment, submission, now=None) -> str:
    """À rendre, non rendu, rendu (en correction), corrigé — vu par l'apprenant (PED-006)."""
    now = now or timezone.now()
    if published_grade(submission) is not None:
        return WorkStatus.GRADED
    if submission is not None:
        return WorkStatus.SUBMITTED
    if assignment.submission_mode == SubmissionMode.NONE:
        return WorkStatus.TODO
    if assignment.status == AssignmentStatus.CLOSED or assignment.due_at < now:
        return WorkStatus.MISSING
    return WorkStatus.TODO


def on_twenty(score, max_score) -> Decimal:
    return (Decimal(score) * 20 / Decimal(max_score)).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def average(grades) -> Decimal | None:
    """Moyenne des notes publiées, ramenées sur 20, non pondérées (REGLES_METIER §8.1) ; nulle sans note."""
    values = [on_twenty(grade.score, grade.submission.assignment.max_score) for grade in grades]
    if not values:
        return None
    return (sum(values) / len(values)).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def published_grades_of(enrollment) -> QuerySet:
    return (
        Grade.objects.filter(submission__enrollment=enrollment, published_at__isnull=False)
        .select_related("submission__assignment__module")
        .order_by("-submission__assignment__due_at", "-pk")
    )


def cohort_results(cohort, now=None, with_students=True) -> dict:
    """Synthèse des résultats d'une promotion et de chacun de ses apprenants (PED-009).

    Taux de réalisation (REGLES_METIER §10) : rendus / (devoirs publiés échus × apprenants), sur les
    devoirs qui attendent un rendu ; un devoir clos compte comme échu. Une valeur non calculable vaut `null`.
    """
    now = now or timezone.now()
    enrollments = list(
        Enrollment.objects.filter(cohort=cohort, status__in=RESULT_ENROLLMENT_STATUSES)
        .select_related("student__user")
        .order_by("student__user__last_name", "student__user__first_name", "pk")
    )
    assignments = list(Assignment.objects.filter(cohort=cohort, status__in=VISIBLE_TO_STUDENTS))
    submissions = {
        (s.assignment_id, s.enrollment_id): s
        for s in Submission.objects.filter(assignment__cohort=cohort).select_related("grade", "assignment")
    }
    # Échu : échéance passée, ou devoir clos (plus aucun dépôt possible), comme pour `work_status`.
    due = [
        a
        for a in assignments
        if a.submission_mode != SubmissionMode.NONE
        and (a.due_at <= now or a.status == AssignmentStatus.CLOSED)
    ]

    rows = []
    done_on_due = 0
    for enrollment in enrollments:
        own = [submissions.get((a.pk, enrollment.pk)) for a in assignments]
        grades = [g for g in (published_grade(s) for s in own) if g is not None]
        done_due = sum(1 for a in due if is_done(submissions.get((a.pk, enrollment.pk))))
        done_on_due += done_due
        rows.append(
            {
                "enrollment": enrollment.pk,
                "student": enrollment.student,
                "enrollment_status": enrollment.status,
                "average": average(grades),
                "graded_count": len(grades),
                "submitted_count": sum(1 for s in own if s is not None and s.submitted_at is not None),
                "late_count": sum(1 for s in own if s is not None and s.is_late),
                "missing_count": len(due) - done_due,
                "mandatory_missing": [
                    {"id": a.pk, "title": a.title}
                    for a in assignments
                    if a.is_mandatory and not is_done(submissions.get((a.pk, enrollment.pk)))
                ],
            }
        )

    averages = [row["average"] for row in rows if row["average"] is not None]
    expected = len(due) * len(enrollments)
    return {
        "cohort": cohort,
        "as_of": now,
        "students_count": len(enrollments),
        "assignments_published": len(assignments),
        "assignments_due": len(due),
        "average": (sum(averages) / len(averages)).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
        if averages
        else None,
        "completion_rate": round(Decimal(done_on_due) / expected, 4) if expected else None,
        "students": rows if with_students else None,
    }
