"""Pose et suppression des cookies d'authentification (HttpOnly, jamais lisibles par JavaScript)."""

from django.conf import settings
from rest_framework_simplejwt.settings import api_settings as jwt_settings
from rest_framework_simplejwt.tokens import RefreshToken


def _options(path):
    config = settings.AUTH_COOKIES
    return {
        "path": path,
        "domain": config["DOMAIN"],
        "secure": config["SECURE"],
        "httponly": True,
        "samesite": config["SAMESITE"],
    }


def set_auth_cookies(response, refresh: RefreshToken | str, access: str | None = None):
    config = settings.AUTH_COOKIES
    if access is None:
        access = str(refresh.access_token)
    response.set_cookie(
        config["ACCESS_NAME"],
        access,
        max_age=int(jwt_settings.ACCESS_TOKEN_LIFETIME.total_seconds()),
        **_options(config["ACCESS_PATH"]),
    )
    response.set_cookie(
        config["REFRESH_NAME"],
        str(refresh),
        max_age=int(jwt_settings.REFRESH_TOKEN_LIFETIME.total_seconds()),
        **_options(config["REFRESH_PATH"]),
    )
    return response


def clear_auth_cookies(response):
    config = settings.AUTH_COOKIES
    for name, path in (
        (config["ACCESS_NAME"], config["ACCESS_PATH"]),
        (config["REFRESH_NAME"], config["REFRESH_PATH"]),
    ):
        response.delete_cookie(name, path=path, domain=config["DOMAIN"], samesite=config["SAMESITE"])
    return response


def issue_tokens(user) -> RefreshToken:
    """Nouvelle paire de jetons (le jeton de renouvellement est enregistré pour la liste noire)."""
    return RefreshToken.for_user(user)
