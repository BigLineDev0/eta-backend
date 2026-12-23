"""Permissions de l'API (ARCHITECTURE_TECHNIQUE §5).

Le rôle n'est jamais lu dans la requête : tout vient de l'utilisateur authentifié côté serveur.

- `ActionCapabilities` : la vue déclare, pour chaque action, les capacités acceptées
  (une seule suffit). Une action non déclarée est refusée : fermé par défaut.
- `IsStudent`, `IsTrainer`, `IsStaffMember` : réservent une route à un type de compte ; le
  périmètre (ses propres données) est ensuite appliqué par le jeu de requêtes de la vue.
"""

from rest_framework.permissions import BasePermission

DENIED = "Vous n'avez pas les droits nécessaires pour cette action."


def holds(user, code: str) -> bool:
    """Capacité d'équipe (`lead.update`) ou type de compte (`kind:trainer`, `kind:student`).

    Un type de compte ouvre seulement la route : la vue limite ensuite les données au
    périmètre de l'utilisateur (ses promotions, ses inscriptions).
    """
    if code.startswith("kind:"):
        return user.kind == code.removeprefix("kind:")
    return user.has_capability(code)


class ActionCapabilities(BasePermission):
    """Exemple : `required_capabilities = {"list": ("session.view", "kind:trainer")}`."""

    message = DENIED

    def has_permission(self, request, view):
        user = request.user
        if not (user and user.is_authenticated):
            return False
        action = getattr(view, "action", None) or request.method.lower()
        required = getattr(view, "required_capabilities", {}).get(action)
        if not required:
            return False
        return any(holds(user, code) for code in required)


class _KindPermission(BasePermission):
    kind = None
    message = DENIED

    def has_permission(self, request, view):
        user = request.user
        return bool(user and user.is_authenticated and user.kind == self.kind)


class IsStudent(_KindPermission):
    kind = "student"


class IsTrainer(_KindPermission):
    kind = "trainer"


class IsStaffMember(_KindPermission):
    kind = "staff"
