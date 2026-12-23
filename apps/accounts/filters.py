import django_filters
from django.db.models import Q

from common.models import AuditLog

from .choices import Role, StaffFunction, UserKind
from .models import User


class UserFilter(django_filters.FilterSet):
    kind = django_filters.ChoiceFilter(choices=UserKind.choices)
    function = django_filters.ChoiceFilter(choices=StaffFunction.choices, field_name="groups__name")
    role = django_filters.ChoiceFilter(choices=Role.choices, method="filter_role")
    is_active = django_filters.BooleanFilter()
    # Compte créé mais pas encore activé (mot de passe jamais défini).
    invitation_pending = django_filters.BooleanFilter(field_name="must_set_password")

    class Meta:
        model = User
        fields = ["kind", "function", "role", "is_active", "invitation_pending"]

    def filter_role(self, queryset, name, value):
        if value in (Role.STUDENT, Role.TRAINER):
            return queryset.filter(kind=value)
        staff = queryset.filter(kind=UserKind.STAFF)
        if value == Role.ADMIN:
            return staff.filter(groups__name=StaffFunction.ADMIN)
        return staff.filter(groups__name__in=[StaffFunction.PEDAGOGY, StaffFunction.FINANCE]).exclude(
            groups__name=StaffFunction.ADMIN
        )


class AuditLogFilter(django_filters.FilterSet):
    actor = django_filters.NumberFilter(field_name="actor_id")
    action = django_filters.CharFilter()
    domain = django_filters.CharFilter(
        method="filter_domain",
        help_text="Famille d'opérations : première partie du code (`payment`, `user`…).",
    )
    target_type = django_filters.CharFilter()
    target_id = django_filters.NumberFilter()
    # `from` est un mot réservé de Python : le paramètre est déclaré par son nom dans l'URL.
    date_from = django_filters.DateFilter(field_name="created_at", lookup_expr="date__gte")
    date_to = django_filters.DateFilter(field_name="created_at", lookup_expr="date__lte")

    class Meta:
        model = AuditLog
        fields = ["actor", "action", "target_type", "target_id"]

    def filter_domain(self, queryset, name, value):
        condition = Q()
        for domain in value.split(","):
            condition |= Q(action__startswith=f"{domain.strip()}.")
        return queryset.filter(condition)

    def __init__(self, data=None, *args, **kwargs):
        if data is not None:
            data = data.copy()
            for public, internal in (("from", "date_from"), ("to", "date_to")):
                if public in data:
                    data[internal] = data.pop(public)[-1] if hasattr(data, "getlist") else data.pop(public)
        super().__init__(data, *args, **kwargs)
