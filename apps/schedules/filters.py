import django_filters
from django.db.models import Q
from django.utils import timezone

from .choices import ACTIVE_STATUSES, SeanceStatus
from .models import Seance


class SeanceFilter(django_filters.FilterSet):
    cohort = django_filters.NumberFilter(field_name="cohort_id")
    trainer = django_filters.NumberFilter(field_name="trainer_id")
    status = django_filters.MultipleChoiceFilter(choices=SeanceStatus.choices)
    start = django_filters.DateFilter(field_name="starts_at", lookup_expr="date__gte", label="from")
    to = django_filters.DateFilter(field_name="starts_at", lookup_expr="date__lte")
    attendance_pending = django_filters.BooleanFilter(method="filter_attendance_pending")

    class Meta:
        model = Seance
        fields = ["cohort", "trainer", "status", "to", "attendance_pending"]

    def __init__(self, data=None, *args, **kwargs):
        # `from` (mot réservé en Python) est lu sous le nom interne `start`.
        if data is not None and "from" in data:
            data = data.copy()
            data["start"] = data.get("from")
        super().__init__(data, *args, **kwargs)

    def filter_attendance_pending(self, queryset, name, value):
        """Séances commencées, ni annulées ni reportées, dont l'appel n'est pas saisi."""
        pending = Q(
            status__in=ACTIVE_STATUSES, starts_at__lte=timezone.now(), attendance_taken_at__isnull=True
        )
        return queryset.filter(pending) if value else queryset.exclude(pending)
