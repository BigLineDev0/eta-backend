"""Production : PostgreSQL, HTTPS obligatoire, aucun secret par défaut.

Variables obligatoires : DJANGO_SECRET_KEY, DJANGO_ALLOWED_HOSTS, DATABASE_URL,
CORS_ALLOWED_ORIGINS, CSRF_TRUSTED_ORIGINS. Voir `.env.example`.
"""

from django.core.exceptions import ImproperlyConfigured

from .base import *  # noqa: F403
from .base import AUTH_COOKIES, LOGGING, REST_FRAMEWORK, env

DEBUG = False

SECRET_KEY = env.str("DJANGO_SECRET_KEY")
if len(SECRET_KEY) < 50 or SECRET_KEY.startswith("django-insecure"):
    raise ImproperlyConfigured(
        "DJANGO_SECRET_KEY doit être une clé aléatoire d'au moins 50 caractères propre à la production."
    )

ALLOWED_HOSTS = env.list("DJANGO_ALLOWED_HOSTS")
CORS_ALLOWED_ORIGINS = env.list("CORS_ALLOWED_ORIGINS")
CSRF_TRUSTED_ORIGINS = env.list("CSRF_TRUSTED_ORIGINS")

DATABASES = {"default": env.db("DATABASE_URL")}
DATABASES["default"]["CONN_MAX_AGE"] = env.int("DATABASE_CONN_MAX_AGE", default=60)
DATABASES["default"]["CONN_HEALTH_CHECKS"] = True

# Cache partagé entre les processus gunicorn, nécessaire à une limitation de débit fiable.
# Par défaut, table en base (créée par `manage.py createcachetable`), sans service supplémentaire.
CACHES = {"default": env.cache_url("CACHE_URL", default="dbcache://eta_cache")}

# --- HTTPS ---
# L'API est servie derrière un proxy (Nginx) qui transmet le protocole d'origine.
if env.bool("DJANGO_SECURE_PROXY_SSL_HEADER", default=True):
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = env.bool("DJANGO_SECURE_SSL_REDIRECT", default=True)
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
AUTH_COOKIES = {**AUTH_COOKIES, "SECURE": True}
# Derrière Nginx : un proxy de confiance (adresse IP réelle du client pour la limitation de débit).
REST_FRAMEWORK = {**REST_FRAMEWORK, "NUM_PROXIES": env.int("DJANGO_NUM_PROXIES", default=1)}
# HSTS : durée courte au premier déploiement, à porter à 31536000 (un an) une fois HTTPS vérifié.
SECURE_HSTS_SECONDS = env.int("DJANGO_SECURE_HSTS_SECONDS", default=3600)
SECURE_HSTS_INCLUDE_SUBDOMAINS = env.bool("DJANGO_SECURE_HSTS_INCLUDE_SUBDOMAINS", default=False)
SECURE_HSTS_PRELOAD = env.bool("DJANGO_SECURE_HSTS_PRELOAD", default=False)

# --- Journalisation JSON sur la sortie standard ---
LOGGING = {
    **LOGGING,
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "json"}},
}
