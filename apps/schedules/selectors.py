"""Lectures des séances, avec le périmètre de chaque type de compte."""

from django.db.models import QuerySet

from apps.cohorts.views import taught_cohorts

from .models import Seance


def seance_queryset() -> QuerySet:
    return Seance.objects.select_related(
        "cohort__session__course", "trainer__user", "module", "room", "attendance_taken_by", "postponed_to"
    ).order_by("starts_at", "pk")


def seances_visible_to(user) -> QuerySet:
    """Équipe : toutes. Formateur : celles de ses promotions (affectation en cours). Autres : aucune."""
    queryset = seance_queryset()
    if user.kind == "trainer":
        return queryset.filter(cohort__in=taught_cohorts(user))
    if user.kind != "staff":
        return queryset.none()
    return queryset


def seances_of_student(user) -> QuerySet:
    """Séances des promotions où l'apprenant a une inscription non annulée."""
    from apps.students.models import Enrollment

    cohorts = (
        Enrollment.objects.filter(student__user=user, cohort__isnull=False)
        .exclude(status="cancelled")
        .values("cohort")
    )
    return seance_queryset().filter(cohort__in=cohorts)
