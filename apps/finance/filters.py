import datetime

import django_filters
from django.utils import timezone

from .choices import PaymentStatus, RefundStatus
from .models import Installment, Payment, PaymentReminder, Refund


class FromToMixin:
    """`from` (mot réservé en Python) est lu sous le nom interne `start`."""

    def __init__(self, data=None, *args, **kwargs):
        if data is not None and "from" in data:
            data = data.copy()
            data["start"] = data.get("from")
        super().__init__(data, *args, **kwargs)


class PaymentFilter(FromToMixin, django_filters.FilterSet):
    method = django_filters.CharFilter(field_name="method__code")
    status = django_filters.MultipleChoiceFilter(choices=PaymentStatus.choices)
    start = django_filters.DateFilter(field_name="paid_on", lookup_expr="gte", label="from")
    to = django_filters.DateFilter(field_name="paid_on", lookup_expr="lte")
    enrollment = django_filters.NumberFilter(field_name="enrollment_id")
    cohort = django_filters.NumberFilter(field_name="enrollment__cohort_id")
    session = django_filters.NumberFilter(field_name="enrollment__session_id")
    course = django_filters.NumberFilter(field_name="enrollment__session__course_id")
    cancel_requested = django_filters.BooleanFilter(method="filter_cancel_requested")

    class Meta:
        model = Payment
        fields = ["method", "status", "to", "enrollment", "cohort", "session", "course"]

    def filter_cancel_requested(self, queryset, name, value):
        pending = queryset.filter(cancel_requested_at__isnull=False).exclude(status=PaymentStatus.CANCELLED)
        return pending if value else queryset.exclude(pk__in=pending.values("pk"))


class OverdueFilter(django_filters.FilterSet):
    cohort = django_filters.NumberFilter(field_name="enrollment__cohort_id")
    session = django_filters.NumberFilter(field_name="enrollment__session_id")
    course = django_filters.NumberFilter(field_name="enrollment__session__course_id")
    enrollment = django_filters.NumberFilter(field_name="enrollment_id")
    min_days = django_filters.NumberFilter(method="filter_min_days", min_value=1)

    class Meta:
        model = Installment
        fields = ["cohort", "session", "course", "enrollment"]

    def filter_min_days(self, queryset, name, value):
        return queryset.filter(due_date__lte=timezone.localdate() - datetime.timedelta(days=int(value)))


class RefundFilter(django_filters.FilterSet):
    status = django_filters.MultipleChoiceFilter(choices=RefundStatus.choices)
    payment = django_filters.NumberFilter(field_name="payment_id")
    enrollment = django_filters.NumberFilter(field_name="payment__enrollment_id")
    cohort = django_filters.NumberFilter(field_name="payment__enrollment__cohort_id")

    class Meta:
        model = Refund
        fields = ["status", "payment", "enrollment", "cohort"]


class ReminderFilter(django_filters.FilterSet):
    enrollment = django_filters.NumberFilter(field_name="enrollment_id")
    installment = django_filters.NumberFilter(field_name="installment_id")

    class Meta:
        model = PaymentReminder
        fields = ["enrollment", "installment"]
