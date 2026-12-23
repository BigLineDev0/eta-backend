import django_filters

from common.choices import DeliveryMode

from .choices import LEVEL_FILTER, CourseFormat, PublicationStatus
from .models import Course


class PublicCourseFilter(django_filters.FilterSet):
    """Mêmes paramètres que le frontend : category (filière), type (format), level, mode, featured (search est
    géré à part). `level` vaut beginner, intermediate ou advanced : une formation « Débutant à
    intermédiaire » répond à beginner et à intermediate (WEB-003)."""

    category = django_filters.CharFilter(field_name="category__slug")
    # « type » et non « format » : DRF réserve `?format=` au choix du rendu (json, api).
    type = django_filters.ChoiceFilter(field_name="format", choices=CourseFormat.choices)
    level = django_filters.ChoiceFilter(
        choices=[("beginner", "Débutant"), ("intermediate", "Intermédiaire"), ("advanced", "Avancé")],
        method="filter_level",
    )
    mode = django_filters.ChoiceFilter(choices=DeliveryMode.choices, method="filter_mode")
    featured = django_filters.BooleanFilter()

    class Meta:
        model = Course
        fields = ["category", "type", "level", "mode", "featured"]

    def filter_level(self, queryset, name, value):
        return queryset.filter(level__in=LEVEL_FILTER[value])

    def filter_mode(self, queryset, name, value):
        # Les modalités sont des codes validés : la recherche du code entre guillemets dans la
        # liste JSON fonctionne sur SQLite comme sur PostgreSQL.
        return queryset.filter(delivery_modes__icontains=f'"{value}"')


class CourseFilter(PublicCourseFilter):
    status = django_filters.ChoiceFilter(field_name="publication_status", choices=PublicationStatus.choices)

    class Meta(PublicCourseFilter.Meta):
        fields = ["category", "type", "level", "mode", "featured", "status"]
