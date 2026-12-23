import os
import subprocess
import sys
from pathlib import Path

from config.settings import base

BACKEND_DIR = Path(__file__).resolve().parents[2]


def test_argon2_is_the_preferred_password_hasher():
    assert base.PASSWORD_HASHERS[0].endswith("Argon2PasswordHasher")


def test_security_defaults():
    assert base.DEBUG is False
    assert base.REST_FRAMEWORK["DEFAULT_PERMISSION_CLASSES"] == ["rest_framework.permissions.IsAuthenticated"]
    assert base.TIME_ZONE == "Africa/Dakar"
    assert base.CSRF_COOKIE_NAME == "csrftoken"
    assert base.SIMPLE_JWT["ROTATE_REFRESH_TOKENS"] is True
    assert base.SIMPLE_JWT["BLACKLIST_AFTER_ROTATION"] is True


def _import_production(extra_env):
    env = {
        "PATH": os.environ.get("PATH", ""),
        "DJANGO_ALLOWED_HOSTS": "api.exemple.test",
        "DATABASE_URL": "sqlite:///:memory:",
        "CORS_ALLOWED_ORIGINS": "https://exemple.test",
        "CSRF_TRUSTED_ORIGINS": "https://exemple.test",
        **extra_env,
    }
    return subprocess.run(  # noqa: S603 — commande fixe, aucune entrée externe
        [sys.executable, "-c", "import config.settings.production"],
        cwd=BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_production_refuses_missing_or_development_secret_key():
    assert _import_production({}).returncode != 0
    dev_key = {"DJANGO_SECRET_KEY": "django-insecure-dev-only-ne-pas-utiliser-en-production" * 2}
    result = _import_production(dev_key)
    assert result.returncode != 0
    assert "DJANGO_SECRET_KEY" in result.stderr


def test_production_accepts_a_strong_secret_key():
    result = _import_production({"DJANGO_SECRET_KEY": "k" * 30 + "Zx9!q" * 6})
    assert result.returncode == 0, result.stderr
