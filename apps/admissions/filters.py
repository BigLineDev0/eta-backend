import django_filters

from .choices import ContactStatus, ContactSubject, LeadSource, LeadStatus, OriginChannel
from .models import ContactMessage, Lead


class ContactMessageFilter(django_filters.FilterSet):
    status = django_filters.ChoiceFilter(choices=ContactStatus.choices)
    subject = django_filters.ChoiceFilter(choices=ContactSubject.choices)

    class Meta:
        model = ContactMessage
        fields = ["status", "subject"]


class LeadFilter(django_filters.FilterSet):
    """Filtres des listes et des compteurs. `status` peut être répété (`?status=new&status=to_contact`)."""

    status = django_filters.MultipleChoiceFilter(choices=LeadStatus.choices)
    course = django_filters.NumberFilter(field_name="course_id")
    owner = django_filters.NumberFilter(field_name="owner_id")
    unassigned = django_filters.BooleanFilter(field_name="owner", lookup_expr="isnull")
    origin_channel = django_filters.ChoiceFilter(choices=OriginChannel.choices)
    source = django_filters.ChoiceFilter(choices=LeadSource.choices)
    created_after = django_filters.DateFilter(field_name="created_at", lookup_expr="date__gte")
    created_before = django_filters.DateFilter(field_name="created_at", lookup_expr="date__lte")
    follow_up_before = django_filters.IsoDateTimeFilter(field_name="next_follow_up_at", lookup_expr="lte")
    possible_duplicate = django_filters.BooleanFilter(
        field_name="possible_duplicate_of", lookup_expr="isnull", exclude=True
    )

    class Meta:
        model = Lead
        fields = [
            "status", "course", "owner", "unassigned", "origin_channel", "source", "created_after",
            "created_before", "follow_up_before", "possible_duplicate",
        ]  # fmt: skip
