import django_filters

from .choices import AssignmentKind, AssignmentStatus, ResourceKind
from .models import Assignment, Resource, Submission


class ResourceFilter(django_filters.FilterSet):
    course = django_filters.NumberFilter(field_name="course_id")
    cohort = django_filters.NumberFilter(field_name="cohort_id")
    module = django_filters.NumberFilter(field_name="module_id")
    seance = django_filters.NumberFilter(field_name="seance_id")
    kind = django_filters.MultipleChoiceFilter(choices=ResourceKind.choices)

    class Meta:
        model = Resource
        fields = ["course", "cohort", "module", "seance", "kind", "is_published"]


class AssignmentFilter(django_filters.FilterSet):
    cohort = django_filters.NumberFilter(field_name="cohort_id")
    module = django_filters.NumberFilter(field_name="module_id")
    status = django_filters.MultipleChoiceFilter(choices=AssignmentStatus.choices)
    kind = django_filters.MultipleChoiceFilter(choices=AssignmentKind.choices)

    class Meta:
        model = Assignment
        fields = ["cohort", "module", "status", "kind", "is_mandatory"]


class ToGradeFilter(django_filters.FilterSet):
    cohort = django_filters.NumberFilter(field_name="assignment__cohort_id")
    assignment = django_filters.NumberFilter(field_name="assignment_id")

    class Meta:
        model = Submission
        fields = ["cohort", "assignment"]
