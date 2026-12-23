"""Authentification de l'API (ARCHITECTURE_TECHNIQUE §6).

- Navigateur : jeton d'accès dans le cookie HttpOnly `eta_access`. Toute écriture authentifiée
  par cookie exige l'en-tête `X-CSRFToken` (le cookie partirait aussi d'un site tiers).
- Outils et tests : en-tête `Authorization: Bearer …`, sans CSRF (rien n'est envoyé automatiquement).
"""

from django.conf import settings
from rest_framework import exceptions
from rest_framework.authentication import BaseAuthentication, CSRFCheck
from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework_simplejwt.exceptions import InvalidToken, TokenError

SAFE_METHODS = ("GET", "HEAD", "OPTIONS")


def enforce_csrf(request):
    """Même contrôle que l'authentification par session de DRF, avec un message en français."""

    def dummy_get_response(request):  # pragma: no cover — jamais appelé
        return None

    check = CSRFCheck(dummy_get_response)
    check.process_request(request)
    reason = check.process_view(request, None, (), {})
    if reason:
        raise exceptions.PermissionDenied(detail=f"Vérification CSRF échouée : {reason}", code="csrf_failed")


class CookieJWTAuthentication(JWTAuthentication):
    def authenticate(self, request):
        if self.get_header(request) is not None:
            # En-tête explicite : un jeton invalide est une erreur (401).
            return super().authenticate(request)

        raw_token = request.COOKIES.get(settings.AUTH_COOKIES["ACCESS_NAME"])
        if not raw_token:
            return None
        try:
            validated_token = self.get_validated_token(raw_token.encode())
        except (InvalidToken, TokenError):
            # Cookie expiré ou altéré : la requête est traitée comme anonyme. Les routes
            # protégées répondent alors 401 et le frontend tente un renouvellement ; les routes
            # publiques restent accessibles.
            return None
        user = self.get_user(validated_token)
        if request.method not in SAFE_METHODS:
            enforce_csrf(request._request)
        return user, validated_token


class NoAuthentication(BaseAuthentication):
    """Pour les routes publiques d'authentification (connexion, renouvellement…).

    N'identifie personne, mais fournit l'en-tête `WWW-Authenticate` : un refus y reste un 401
    (et non un 403), ce qui permet au frontend de distinguer « session expirée ».
    """

    def authenticate(self, request):
        return None

    def authenticate_header(self, request):
        return 'Bearer realm="api"'
