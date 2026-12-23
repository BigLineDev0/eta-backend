"""Lectures du catalogue (sans effet de bord).

Les sessions et affectations appartiennent à l'application `cohorts`, qui dépend du catalogue : on
les lit par le registre des applications plutôt que par un import, pour garder un seul sens de
dépendance entre les modules.
"""

from django.apps import apps
from django.db.models import Count, Prefetch, Q, QuerySet

from .choices import PublicationStatus
from .models import Category, Course


def open_sessions() -> QuerySet:
    """Sessions proposées à la préinscription (REGLES_METIER §3.2)."""
    Session = apps.get_model("cohorts", "Session")  # noqa: N806
    return Session.objects.filter(status="published", registration_open=True).order_by("start_date")


def public_courses(*, with_details=False) -> QuerySet:
    queryset = Course.objects.filter(publication_status=PublicationStatus.PUBLISHED).select_related(
        "category"
    )
    if with_details:
        queryset = queryset.prefetch_related(
            "modules", Prefetch("sessions", queryset=open_sessions(), to_attr="open_sessions")
        )
    return queryset


def public_categories() -> QuerySet:
    """Filières qui ont au moins une formation publiée, avec leur nombre de formations publiées."""
    published = Q(courses__publication_status=PublicationStatus.PUBLISHED)
    # L'ordre du modèle ne s'applique pas aux requêtes agrégées : on le redonne explicitement.
    return (
        Category.objects.annotate(courses_count=Count("courses", filter=published))
        .filter(courses_count__gt=0)
        .order_by("order", "label")
    )


def courses_visible_to(user) -> QuerySet:
    """Équipe : toutes les formations. Formateur : celles de ses promotions (affectation en cours)."""
    queryset = Course.objects.select_related("category", "created_by").prefetch_related("modules")
    if user.kind == "trainer":
        CohortTrainer = apps.get_model("cohorts", "CohortTrainer")  # noqa: N806
        taught = CohortTrainer.objects.active().filter(trainer__user=user).values("cohort__session__course")
        queryset = queryset.filter(pk__in=taught)
    elif user.kind != "staff":
        queryset = queryset.none()
    return queryset
