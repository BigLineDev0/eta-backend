"""Filtres de périmètre (formation, session, promotion) communs aux finances et aux tableaux de bord."""

from django.db.models import Q


def enrollment_scope(prefix="", *, course=None, session=None, cohort=None) -> Q:
    """Filtre sur une inscription atteinte par `prefix` (« » pour Enrollment lui-même)."""
    q = Q()
    if course:
        q &= Q(**{f"{prefix}session__course": course})
    if session:
        q &= Q(**{f"{prefix}session": session})
    if cohort:
        q &= Q(**{f"{prefix}cohort": cohort})
    return q
