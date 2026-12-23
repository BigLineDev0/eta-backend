"""Réglages communs à tous les environnements.

Les secrets et tout ce qui varie d'un environnement à l'autre viennent des variables
d'environnement (fichier `.env` non versionné en local, voir `.env.example`).
"""

from datetime import timedelta
from pathlib import Path

import environ

BASE_DIR = Path(__file__).resolve().parent.parent.parent

env = environ.Env()
# Les variables déjà présentes dans l'environnement restent prioritaires sur le fichier.
if (BASE_DIR / ".env").is_file():
    env.read_env(BASE_DIR / ".env")

# --- Noyau -------------------------------------------------------------------

# Chaque environnement décide de la valeur par défaut (aucune en production).
SECRET_KEY = env.str("DJANGO_SECRET_KEY", default="")
DEBUG = False
ALLOWED_HOSTS = env.list("DJANGO_ALLOWED_HOSTS", default=[])

DJANGO_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
]

THIRD_PARTY_APPS = [
    "rest_framework",
    "rest_framework_simplejwt.token_blacklist",
    "django_filters",
    "drf_spectacular",
    "corsheaders",
]

# Ordre = sens des dépendances (ARCHITECTURE_TECHNIQUE §3.2).
LOCAL_APPS = [
    "common",
    "apps.accounts",
    "apps.catalog",
    "apps.cohorts",
    "apps.admissions",
    "apps.students",
    "apps.schedules",
    "apps.attendance",
    "apps.learning",
    "apps.finance",
    "apps.retention",
    "apps.certificates",
    "apps.communications",
    "apps.content",
    "apps.dashboard",
]

INSTALLED_APPS = DJANGO_APPS + THIRD_PARTY_APPS + LOCAL_APPS

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

# Gabarits : administration Django, PDF et e-mails uniquement (l'API ne rend pas de HTML).
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# --- Utilisateurs et mots de passe ---------------------------------------------

AUTH_USER_MODEL = "accounts.User"

# Argon2 en premier : les anciens hachages PBKDF2 restent lisibles et sont convertis à la connexion.
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher",
    "django.contrib.auth.hashers.ScryptPasswordHasher",
]

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 10},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# --- Langue, fuseau horaire --------------------------------------------------

LANGUAGE_CODE = "fr"
LANGUAGES = [("fr", "Français")]
TIME_ZONE = "Africa/Dakar"
USE_I18N = True
USE_TZ = True

# --- Fichiers -----------------------------------------------------------------

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

# Fichiers publics (visuels du catalogue, photos de profil).
MEDIA_URL = "media/"
MEDIA_ROOT = env.path("MEDIA_ROOT", default=BASE_DIR / "media")
# Fichiers privés (rendus, justificatifs, PDF) : jamais servis directement,
# uniquement par une vue qui vérifie les droits (ARCHITECTURE_TECHNIQUE §5.4).
PRIVATE_MEDIA_ROOT = env.path("PRIVATE_MEDIA_ROOT", default=BASE_DIR / "private_media")

# --- Cache (utilisé par la limitation de débit) -------------------------------

CACHES = {"default": env.cache_url("CACHE_URL", default="locmemcache://")}

# --- E-mails ------------------------------------------------------------------

EMAIL_CONFIG = env.email_url("EMAIL_URL", default="consolemail://")
globals().update(EMAIL_CONFIG)
DEFAULT_FROM_EMAIL = env.str("DEFAULT_FROM_EMAIL", default="webmaster@localhost")
# Un serveur d'envoi injoignable ne doit pas bloquer la création d'un compte.
EMAIL_TIMEOUT = env.int("EMAIL_TIMEOUT", default=10)
SERVER_EMAIL = DEFAULT_FROM_EMAIL
# Envois groupés (copies des notifications) dans un fil séparé, après la transaction.
EMAIL_SEND_IN_BACKGROUND = env.bool("EMAIL_SEND_IN_BACKGROUND", default=True)

# Adresse du frontend, utilisée pour les liens des e-mails (invitation, mot de passe).
FRONTEND_URL = env.str("FRONTEND_URL", default="http://localhost:5173")
# Pages du frontend qui reçoivent `?uid=…&token=…` (créées à l'étape 6, intégration).
FRONTEND_PASSWORD_RESET_PATH = "/mot-de-passe/reinitialiser"  # noqa: S105 — chemin, pas un secret
FRONTEND_SET_PASSWORD_PATH = "/mot-de-passe/definir"  # noqa: S105 — chemin, pas un secret

# Lien « mot de passe oublié » : une heure (ARCHITECTURE_TECHNIQUE §6).
PASSWORD_RESET_TIMEOUT = 3600
# Lien d'invitation (premier mot de passe) : 7 jours par défaut [à confirmer].
INVITATION_TOKEN_TIMEOUT = env.int("INVITATION_TOKEN_TIMEOUT", default=7 * 24 * 3600)

# Version du texte de consentement affiché par les formulaires publics (loi n° 2008-12). Le serveur
# l'enregistre avec la date de chaque consentement : à changer quand le texte du site change.
CONSENT_TEXT_VERSION = env.str("CONSENT_TEXT_VERSION", default="site-2026-v1")

# --- Sécurité commune ----------------------------------------------------------

CORS_ALLOWED_ORIGINS = env.list("CORS_ALLOWED_ORIGINS", default=[])
CORS_ALLOW_CREDENTIALS = True
CORS_URLS_REGEX = r"^/api/.*$"
CSRF_TRUSTED_ORIGINS = env.list("CSRF_TRUSTED_ORIGINS", default=[])

# Le cookie CSRF doit rester lisible par le frontend (en-tête X-CSRFToken).
CSRF_COOKIE_NAME = "csrftoken"
CSRF_COOKIE_HTTPONLY = False
CSRF_COOKIE_SAMESITE = "Lax"
# Domaine parent (par ex. « .elitetechacademy.sn ») si le frontend et l'API sont sur deux
# sous-domaines ; vide si l'API est servie sous le même domaine que le frontend (recommandé).
CSRF_COOKIE_DOMAIN = env.str("CSRF_COOKIE_DOMAIN", default="") or None
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"

# Jetons d'authentification transportés en cookies HttpOnly, jamais lisibles par JavaScript.
AUTH_COOKIES = {
    "ACCESS_NAME": "eta_access",
    "ACCESS_PATH": "/api/",
    "REFRESH_NAME": "eta_refresh",
    # Le jeton de renouvellement n'est envoyé qu'aux routes d'authentification.
    "REFRESH_PATH": "/api/v1/auth/",
    "SECURE": env.bool("AUTH_COOKIE_SECURE", default=False),
    "SAMESITE": "Lax",
    "DOMAIN": env.str("AUTH_COOKIE_DOMAIN", default="") or None,
}

X_FRAME_OPTIONS = "DENY"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"

# Chemin de l'administration Django, modifiable pour ne pas l'exposer à l'adresse attendue.
ADMIN_URL = env.str("DJANGO_ADMIN_URL", default="admin/")

# --- Django REST Framework ------------------------------------------------------

REST_FRAMEWORK = {
    # Fermé par défaut : les routes publiques le déclarent explicitement.
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    # Cookie HttpOnly `eta_access` (navigateur) ou en-tête `Authorization: Bearer` (outils, tests).
    "DEFAULT_AUTHENTICATION_CLASSES": ["common.authentication.CookieJWTAuthentication"],
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": [
        "rest_framework.parsers.JSONParser",
        "rest_framework.parsers.MultiPartParser",
        "rest_framework.parsers.FormParser",
    ],
    "DEFAULT_PAGINATION_CLASS": "common.pagination.StandardPagination",
    "PAGE_SIZE": 25,
    "DEFAULT_FILTER_BACKENDS": [
        "django_filters.rest_framework.DjangoFilterBackend",
        "rest_framework.filters.SearchFilter",
        "rest_framework.filters.OrderingFilter",
    ],
    "EXCEPTION_HANDLER": "common.exceptions.api_exception_handler",
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    # Taux appliqués vue par vue (ScopedRateThrottle) — ARCHITECTURE_TECHNIQUE §5.4.
    "DEFAULT_THROTTLE_RATES": {
        "login": "5/min",
        "login_email": "5/min",
        "password_reset": "5/hour",
        "public_form": "10/hour",
        "certificate_verify": "30/min",
        "message_send": "30/min",
    },
    "TEST_REQUEST_DEFAULT_FORMAT": "json",
    # Nombre de proxys de confiance devant l'API. 0 : l'adresse IP vient de la connexion elle-même.
    # Sans cette valeur, DRF croirait l'en-tête X-Forwarded-For, falsifiable par le client,
    # ce qui permettrait de contourner la limitation des tentatives de connexion.
    "NUM_PROXIES": env.int("DJANGO_NUM_PROXIES", default=0),
}

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=15),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=7),
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": True,
    "UPDATE_LAST_LOGIN": True,
    "AUTH_HEADER_TYPES": ("Bearer",),
    "USER_ID_FIELD": "id",
    "USER_ID_CLAIM": "user_id",
    # Un changement de mot de passe invalide immédiatement les jetons déjà émis.
    "CHECK_REVOKE_TOKEN": True,
}

# --- Documentation OpenAPI -------------------------------------------------------

# Publique en développement ; réservée aux comptes d'administration ailleurs.
API_DOCS_PUBLIC = env.bool("API_DOCS_PUBLIC", default=False)

SPECTACULAR_SETTINGS = {
    "TITLE": "API ELITE TECH ACADEMY",
    "DESCRIPTION": "API REST de la plateforme ELITE TECH ACADEMY (Mbour, Sénégal).",
    "VERSION": "0.1.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "SCHEMA_PATH_PREFIX": r"/api/v1",
    "COMPONENT_SPLIT_REQUEST": True,
    "SERVE_PERMISSIONS": ["rest_framework.permissions.IsAdminUser"],
    "SERVE_AUTHENTICATION": ["rest_framework.authentication.SessionAuthentication"],
    # Les routes publiques (NoAuthentication) n'ont pas de schéma de sécurité à documenter.
    "AUTHENTICATION_WHITELIST": ["common.authentication.CookieJWTAuthentication"],
    "ENUM_NAME_OVERRIDES": {
        "EmailDeliveryEnum": "common.mail.EmailDelivery",
        "EmailKindEnum": "common.choices.EmailKind",
        "CertificateKindEnum": "apps.certificates.choices.CertificateKind",
        "NotificationKindEnum": "apps.communications.choices.NotificationKind",
        "UserKindEnum": "apps.accounts.choices.UserKind",
        "RoleEnum": "apps.accounts.choices.Role",
        "CreatableRoleEnum": "apps.accounts.choices.CREATABLE_ROLES",
        "StaffFunctionEnum": "apps.accounts.choices.StaffFunction",
        "TrainerStatusEnum": "apps.accounts.choices.TrainerStatus",
        "AuditSourceEnum": "common.models.AuditSource",
        "DeliveryModeEnum": "common.choices.DeliveryMode",
        "PublicationStatusEnum": "apps.catalog.choices.PublicationStatus",
        "CourseLevelEnum": "apps.catalog.choices.CourseLevel",
        "CourseFormatEnum": "apps.catalog.choices.CourseFormat",
        "HeroSlideKindEnum": "apps.content.choices.HeroSlideKind",
        "ContentStatusEnum": "apps.content.choices.ContentStatus",
        "NewsKindEnum": "apps.content.choices.NewsKind",
        "ModuleProgressEnum": "apps.catalog.choices.ModuleProgress",
        "SessionStatusEnum": "apps.cohorts.choices.SessionStatus",
        "CohortStatusEnum": "apps.cohorts.choices.CohortStatus",
        "TrainerRoleEnum": "apps.cohorts.choices.TrainerRole",
        "RegistrationFeeDueEnum": "apps.cohorts.choices.RegistrationFeeDue",
        "LeadStatusEnum": "apps.admissions.choices.LeadStatus",
        "LeadSourceEnum": "apps.admissions.choices.LeadSource",
        "OriginChannelEnum": "apps.admissions.choices.OriginChannel",
        "LearnerSituationEnum": "apps.admissions.choices.LearnerSituation",
        "LearnerLevelEnum": "apps.admissions.choices.LearnerLevel",
        "ContactSubjectEnum": "apps.admissions.choices.ContactSubject",
        "ContactStatusEnum": "apps.admissions.choices.ContactStatus",
        "ActivityKindEnum": "apps.admissions.choices.ActivityKind",
        "EnrollmentStatusEnum": "apps.students.choices.EnrollmentStatus",
        "DocumentKindEnum": "apps.students.choices.DocumentKind",
        "ParticipationStatusEnum": "apps.students.choices.ParticipationStatus",
        "EnrollmentChangeFieldEnum": "apps.students.choices.ChangeField",
        "InstallmentKindEnum": "apps.finance.choices.InstallmentKind",
        "InstallmentStatusEnum": "apps.finance.choices.InstallmentStatus",
        "PaymentStatusEnum": "apps.finance.choices.PaymentStatus",
        "RefundStatusEnum": "apps.finance.choices.RefundStatus",
        "ContactChannelEnum": "common.choices.ContactChannel",
        "SeanceStatusEnum": "apps.schedules.choices.SeanceStatus",
        "AttendanceStatusEnum": "apps.attendance.choices.AttendanceStatus",
        "ResourceKindEnum": "apps.learning.choices.ResourceKind",
        "AssignmentKindEnum": "apps.learning.choices.AssignmentKind",
        "AssignmentStatusEnum": "apps.learning.choices.AssignmentStatus",
        "SubmissionModeEnum": "apps.learning.choices.SubmissionMode",
        "RubricLevelEnum": "apps.learning.choices.RubricLevel",
        "WorkStatusEnum": "apps.learning.choices.WorkStatus",
        "AlertStateEnum": "apps.retention.choices.AlertState",
        "AlertOriginEnum": "apps.retention.choices.AlertOrigin",
        "RuleLevelEnum": "apps.retention.choices.RuleLevel",
        "RuleCodeEnum": "apps.retention.choices.RuleCode",
        "ReportedSignalEnum": "apps.retention.choices.ReportedSignal",
        "AlertEventKindEnum": "apps.retention.choices.EventKind",
        "OpinionEnum": "apps.retention.choices.Opinion",
        "ContactResultEnum": "apps.retention.choices.ContactResult",
        "SupportActionTypeEnum": "apps.retention.choices.ActionType",
        "SupportActionStatusEnum": "apps.retention.choices.ActionStatus",
        "DropoutReasonEnum": "apps.retention.choices.DropoutReason",
        "CertificateStatusEnum": "apps.certificates.choices.CertificateStatus",
        "CertificateCriterionEnum": "apps.certificates.choices.CriterionCode",
        "CertificateEligibilityStateEnum": "apps.certificates.choices.EligibilityState",
        "CertificateVerificationStatusEnum": "apps.certificates.choices.VerificationStatus",
    },
}

# --- Journalisation ---------------------------------------------------------------

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "simple": {"format": "{asctime} {levelname} {name} {message}", "style": "{"},
        "json": {"()": "common.log_formatters.JsonFormatter"},
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "simple"},
    },
    "root": {"handlers": ["console"], "level": "INFO"},
    "loggers": {
        "django.db.backends": {"level": "WARNING"},
    },
}
