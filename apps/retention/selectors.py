"""Lectures du suivi du décrochage, avec le périmètre de chaque compte (matrice REGLES_METIER §1.2).

- Pédagogie, administration (`alert.view`) : toutes les alertes ; seule la pédagogie lit le motif
  d'interruption et le commentaire confidentiel (`dropout.confidential`).
- Formateur : les alertes des apprenants de ses promotions (affectation en cours).
- Finances (`alert.exists_view`) : l'existence d'une alerte ouverte seulement.
- Direction : statistiques agrégées seulement (`alert.stats`, `dropout.stats`).
"""

from django.db.models import Count, Prefetch, QuerySet

from apps.cohorts.views import taught_cohorts

from .choices import CLOSED_STATES, DropoutReason
from .models import Alert, AlertEvent, SupportAction


def alert_queryset() -> QuerySet:
    return Alert.objects.select_related(
        "enrollment__student__user", "enrollment__cohort__session__course", "owner", "opened_by"
    ).order_by("-opened_at", "-pk")


def detail_queryset() -> QuerySet:
    return alert_queryset().prefetch_related(
        Prefetch("events", queryset=AlertEvent.objects.select_related("author")),
        Prefetch("actions", queryset=SupportAction.objects.select_related("owner", "created_by")),
    )


def alerts_visible_to(user, queryset=None) -> QuerySet:
    queryset = alert_queryset() if queryset is None else queryset
    if user.kind == "trainer":
        return queryset.filter(enrollment__cohort__in=taught_cohorts(user))
    if user.kind != "staff":
        return queryset.none()
    if user.has_capability("alert.view"):
        return queryset
    if user.has_capability("alert.exists_view"):
        return queryset.exclude(state__in=CLOSED_STATES)
    return queryset.none()


def actions_visible_to(user) -> QuerySet:
    queryset = SupportAction.objects.select_related("alert__enrollment", "owner", "created_by")
    if user.kind == "trainer":
        return queryset.filter(alert__enrollment__cohort__in=taught_cohorts(user))
    if user.kind == "staff" and user.has_capability("alert.view"):
        return queryset
    return queryset.none()


def _scope(queryset, *, course=None, session=None, cohort=None):
    if course:
        queryset = queryset.filter(enrollment__session__course=course)
    if session:
        queryset = queryset.filter(enrollment__session=session)
    if cohort:
        queryset = queryset.filter(enrollment__cohort=cohort)
    return queryset


def alert_stats(*, start=None, end=None, course=None, session=None, cohort=None) -> dict:
    """Synthèse sans nom : alertes ouvertes par état, alertes ouvertes et clôturées sur la période."""
    base = _scope(Alert.objects.all(), course=course, session=session, cohort=cohort)
    opened = base
    if start:
        opened = opened.filter(opened_at__date__gte=start)
    if end:
        opened = opened.filter(opened_at__date__lte=end)
    closed = base.filter(closed_at__isnull=False)
    if start:
        closed = closed.filter(closed_at__date__gte=start)
    if end:
        closed = closed.filter(closed_at__date__lte=end)
    open_now = dict(base.exclude(state__in=CLOSED_STATES).values_list("state").annotate(n=Count("pk")))
    closed_by_state = dict(closed.values_list("state").annotate(n=Count("pk")))
    return {
        "period": {"from": start, "to": end},
        "scope": {"course": course, "session": session, "cohort": cohort},
        "open_by_state": open_now,
        "opened": opened.count(),
        "closed_by_state": closed_by_state,
    }


def dropout_reasons(*, start=None, end=None, course=None, session=None, cohort=None) -> dict:
    """Répartition des motifs d'abandon confirmé (DEC-008), agrégée, sans nom ; tous les motifs listés."""
    queryset = _scope(
        Alert.objects.filter(state="dropout_confirmed"), course=course, session=session, cohort=cohort
    )
    if start:
        queryset = queryset.filter(closed_at__date__gte=start)
    if end:
        queryset = queryset.filter(closed_at__date__lte=end)
    counts = dict(queryset.values_list("closure_reason").annotate(n=Count("pk")))
    return {
        "period": {"from": start, "to": end},
        "scope": {"course": course, "session": session, "cohort": cohort},
        "total": sum(counts.values()),
        "reasons": [
            {"reason": reason.value, "label": reason.label, "count": counts.get(reason.value, 0)}
            for reason in DropoutReason
        ],
    }
