import django_filters

from .choices import CertificateStatus
from .models import Certificate


class CertificateFilter(django_filters.FilterSet):
    cohort = django_filters.NumberFilter(field_name="enrollment__cohort")
    session = django_filters.NumberFilter(field_name="enrollment__cohort__session")
    course = django_filters.NumberFilter(field_name="enrollment__cohort__session__course")
    status = django_filters.ChoiceFilter(choices=CertificateStatus.choices)

    class Meta:
        model = Certificate
        fields = ["cohort", "session", "course", "status"]
