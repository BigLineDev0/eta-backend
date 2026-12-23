"""Transitions d'état : une action n'est possible que depuis certains statuts (sinon 409)."""

from .exceptions import Conflict


def require_status(obj, allowed, *, field="status", action=""):
    current = getattr(obj, field)
    if current not in allowed:
        label = getattr(obj, f"get_{field}_display")()
        raise Conflict(
            f"Action « {action} » impossible : statut actuel « {label} ».",
            code="invalid_transition",
        )
