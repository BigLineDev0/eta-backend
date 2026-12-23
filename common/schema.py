"""Description des authentifications dans le schéma OpenAPI (chargé par CommonConfig.ready)."""

from drf_spectacular.extensions import OpenApiAuthenticationExtension


class CookieJWTScheme(OpenApiAuthenticationExtension):
    target_class = "common.authentication.CookieJWTAuthentication"
    name = ["cookieAuth", "bearerAuth"]

    def get_security_definition(self, auto_schema):
        return [
            {
                "type": "apiKey",
                "in": "cookie",
                "name": "eta_access",
                "description": "Cookie HttpOnly posé par `auth/login/`. Écritures : en-tête `X-CSRFToken`.",
            },
            {"type": "http", "scheme": "bearer", "bearerFormat": "JWT"},
        ]
