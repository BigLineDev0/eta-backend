"""Format d'erreur uniforme de l'API (ARCHITECTURE_TECHNIQUE §4).

- Erreur générale : `{"detail": "…", "code": "…"}`.
- Erreur de validation : `{"champ": ["…"], …}` (format DRF conservé, attendu par les formulaires).
- Erreur imprévue : 500 sans détail technique (le détail part dans les journaux).
"""

import logging

from django.core.exceptions import PermissionDenied
from django.core.exceptions import ValidationError as DjangoValidationError
from django.http import Http404
from rest_framework import exceptions, status
from rest_framework.response import Response
from rest_framework.views import exception_handler

logger = logging.getLogger(__name__)


class Conflict(exceptions.APIException):
    """Opération refusée car incompatible avec l'état actuel (transition de statut interdite…)."""

    status_code = status.HTTP_409_CONFLICT
    default_detail = "Cette opération n'est pas possible dans l'état actuel."
    default_code = "conflict"

    def __init__(self, detail=None, code=None, extra=None):
        super().__init__(detail, code)
        # Données complémentaires ajoutées à la réponse (par exemple les éléments qui bloquent une clôture).
        self.extra = extra or {}


class InvalidOperation(exceptions.APIException):
    """Règle métier non respectée, sans champ précis (400, format `{detail, code}`)."""

    status_code = status.HTTP_400_BAD_REQUEST
    default_detail = "Opération invalide."
    default_code = "invalid"


def api_exception_handler(exc, context):
    # Django lève ces deux exceptions hors de DRF : on les convertit pour garder le même format.
    if isinstance(exc, Http404):
        exc = exceptions.NotFound()
    elif isinstance(exc, PermissionDenied):
        exc = exceptions.PermissionDenied()
    elif isinstance(exc, DjangoValidationError):
        # Règle métier vérifiée dans un service : même format qu'une erreur de formulaire.
        if hasattr(exc, "error_dict"):
            exc = exceptions.ValidationError(exc.message_dict)
        else:
            exc = InvalidOperation(" ".join(exc.messages))

    response = exception_handler(exc, context)

    if response is None:
        logger.exception("Erreur non gérée dans l'API", exc_info=exc)
        return Response(
            {"detail": "Une erreur interne est survenue.", "code": "server_error"},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )

    if isinstance(exc, exceptions.ValidationError):
        return response

    if isinstance(response.data, dict) and "detail" in response.data:
        detail = exc.detail if isinstance(exc, exceptions.APIException) else response.data["detail"]
        response.data = {
            "detail": str(detail),
            "code": getattr(detail, "code", None) or getattr(exc, "default_code", "error"),
        }
        response.data.update(getattr(exc, "extra", None) or {})
    return response
