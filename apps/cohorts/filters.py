import django_filters

from .choices import CohortStatus, SessionStatus
from .models import Cohort, Session


class SessionFilter(django_filters.FilterSet):
    course = django_filters.NumberFilter(field_name="course_id")
    status = django_filters.ChoiceFilter(choices=SessionStatus.choices)
    year = django_filters.NumberFilter(field_name="start_date", lookup_expr="year")

    class Meta:
        model = Session
        fields = ["course", "status", "year"]


class CohortFilter(django_filters.FilterSet):
    session = django_filters.NumberFilter(field_name="session_id")
    status = django_filters.ChoiceFilter(choices=CohortStatus.choices)
    trainer = django_filters.NumberFilter(method="filter_trainer")

    class Meta:
        model = Cohort
        fields = ["session", "status", "trainer"]

    def filter_trainer(self, queryset, name, value):
        from .models import CohortTrainer

        cohorts = CohortTrainer.objects.active().filter(trainer_id=value).values("cohort")
        return queryset.filter(pk__in=cohorts)
