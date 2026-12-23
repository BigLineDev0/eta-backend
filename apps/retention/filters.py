import django_filters

from .choices import CLOSED_STATES, AlertOrigin, AlertState
from .models import Alert


class AlertFilter(django_filters.FilterSet):
    state = django_filters.MultipleChoiceFilter(choices=AlertState.choices)
    origin = django_filters.ChoiceFilter(choices=AlertOrigin.choices)
    cohort = django_filters.NumberFilter(field_name="enrollment__cohort_id")
    enrollment = django_filters.NumberFilter(field_name="enrollment_id")
    owner = django_filters.NumberFilter(field_name="owner_id")
    is_open = django_filters.BooleanFilter(method="filter_open", label="Alertes non clôturées")

    class Meta:
        model = Alert
        fields = ["state", "origin", "cohort", "enrollment", "owner"]

    def filter_open(self, queryset, name, value):
        return (
            queryset.exclude(state__in=CLOSED_STATES) if value else queryset.filter(state__in=CLOSED_STATES)
        )
