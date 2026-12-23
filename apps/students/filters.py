import django_filters

from .choices import EnrollmentStatus, ParticipationStatus
from .models import Enrollment, StudentProfile

ENROLLMENT_CRITERIA = {
    "cohort": "cohort_id",
    "session": "session_id",
    "course": "session__course_id",
    "enrollment_status": "status",
    "participation_status": "participation_status",
}


class StudentFilter(django_filters.FilterSet):
    """Les critères d'inscription s'appliquent tous à **une même** inscription de l'apprenant."""

    cohort = django_filters.NumberFilter(method="noop")
    session = django_filters.NumberFilter(method="noop")
    course = django_filters.NumberFilter(method="noop")
    enrollment_status = django_filters.ChoiceFilter(choices=EnrollmentStatus.choices, method="noop")
    participation_status = django_filters.ChoiceFilter(choices=ParticipationStatus.choices, method="noop")

    class Meta:
        model = StudentProfile
        fields = list(ENROLLMENT_CRITERIA)

    def noop(self, queryset, name, value):
        return queryset

    def filter_queryset(self, queryset):
        queryset = super().filter_queryset(queryset)
        criteria = {
            lookup: self.form.cleaned_data[name]
            for name, lookup in ENROLLMENT_CRITERIA.items()
            if self.form.cleaned_data.get(name) not in (None, "")
        }
        if criteria:
            queryset = queryset.filter(pk__in=Enrollment.objects.filter(**criteria).values("student"))
        return queryset


class EnrollmentFilter(django_filters.FilterSet):
    student = django_filters.NumberFilter(field_name="student_id")
    session = django_filters.NumberFilter(field_name="session_id")
    cohort = django_filters.NumberFilter(field_name="cohort_id")
    course = django_filters.NumberFilter(field_name="session__course_id")
    status = django_filters.MultipleChoiceFilter(choices=EnrollmentStatus.choices)
    participation_status = django_filters.ChoiceFilter(choices=ParticipationStatus.choices)

    class Meta:
        model = Enrollment
        fields = ["student", "session", "cohort", "course", "status", "participation_status"]
