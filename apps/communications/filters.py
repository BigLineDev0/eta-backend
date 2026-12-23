import django_filters

from .models import Announcement, Notification


class AnnouncementFilter(django_filters.FilterSet):
    cohort = django_filters.NumberFilter(field_name="cohort")
    general = django_filters.BooleanFilter(
        field_name="cohort", lookup_expr="isnull", label="Annonces générales"
    )

    class Meta:
        model = Announcement
        fields = ["cohort", "general", "audience", "status"]


class NotificationFilter(django_filters.FilterSet):
    unread = django_filters.BooleanFilter(field_name="read_at", lookup_expr="isnull", label="Non lues")

    class Meta:
        model = Notification
        fields = ["unread", "kind"]
