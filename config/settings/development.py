"""Développement local : SQLite, e-mails dans la console, documentation de l'API ouverte."""

from .base import *  # noqa: F403
from .base import BASE_DIR, REST_FRAMEWORK, SPECTACULAR_SETTINGS, env

DEBUG = env.bool("DJANGO_DEBUG", default=True)

# Clé réservée au poste de développement : elle n'a aucune valeur secrète
# et la configuration de production la refuse.
SECRET_KEY = env.str("DJANGO_SECRET_KEY", default="django-insecure-dev-only-ne-pas-utiliser-en-production")

ALLOWED_HOSTS = env.list("DJANGO_ALLOWED_HOSTS", default=["localhost", "127.0.0.1", "[::1]"])

DATABASES = {"default": env.db("DATABASE_URL", default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}")}

FRONTEND_ORIGINS = ["http://localhost:5173", "http://127.0.0.1:5173"]
CORS_ALLOWED_ORIGINS = env.list("CORS_ALLOWED_ORIGINS", default=FRONTEND_ORIGINS)
CSRF_TRUSTED_ORIGINS = env.list("CSRF_TRUSTED_ORIGINS", default=FRONTEND_ORIGINS)

# Interface navigable de DRF, pratique pour explorer l'API pendant le développement.
REST_FRAMEWORK = {
    **REST_FRAMEWORK,
    "DEFAULT_RENDERER_CLASSES": [
        "rest_framework.renderers.JSONRenderer",
        "rest_framework.renderers.BrowsableAPIRenderer",
    ],
}

API_DOCS_PUBLIC = env.bool("API_DOCS_PUBLIC", default=True)
SPECTACULAR_SETTINGS = {
    **SPECTACULAR_SETTINGS,
    "SERVE_PERMISSIONS": (
        ["rest_framework.permissions.AllowAny"]
        if API_DOCS_PUBLIC
        else SPECTACULAR_SETTINGS["SERVE_PERMISSIONS"]
    ),
}
