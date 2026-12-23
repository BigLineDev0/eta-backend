"""Périmètres de lecture des annonces et des notifications (IDOR : filtrés par construction)."""

from django.db.models import Q, QuerySet

from apps.cohorts.models import Cohort

from .choices import READING_ENROLLMENT_STATUSES, AnnouncementStatus, Audience
from .models import Announcement, Notification

FOR_STUDENTS = (Audience.STUDENTS, Audience.ALL)
FOR_TRAINERS = (Audience.TRAINERS, Audience.ALL)


def announcement_queryset() -> QuerySet:
    return Announcement.objects.select_related("cohort", "author")


def announcements_visible_to(user) -> QuerySet:
    """Apprenant : annonces générales et de ses promotions qui lui sont destinées. Formateur : toutes
    celles de ses promotions, les générales destinées aux formateurs et les siennes. Équipe : toutes."""
    from apps.cohorts.views import taught_cohorts

    # Un brouillon n'est visible que de son auteur.
    queryset = announcement_queryset().filter(Q(status=AnnouncementStatus.PUBLISHED) | Q(author=user))
    if user.kind == "student":
        cohorts = Cohort.objects.filter(
            enrollments__student__user=user, enrollments__status__in=READING_ENROLLMENT_STATUSES
        ).values("pk")
        return queryset.filter(status=AnnouncementStatus.PUBLISHED, audience__in=FOR_STUDENTS).filter(
            Q(cohort__isnull=True) | Q(cohort__in=cohorts)
        )
    if user.kind == "trainer":
        return queryset.filter(
            Q(cohort__in=taught_cohorts(user))
            | Q(cohort__isnull=True, audience__in=FOR_TRAINERS)
            | Q(author=user)
        )
    if user.kind == "staff" and user.has_capability("announcement.view"):
        return queryset
    return queryset.none()


def notifications_of(user) -> QuerySet:
    return Notification.objects.filter(recipient=user)
