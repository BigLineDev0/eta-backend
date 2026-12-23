from django.apps import AppConfig


class CommonConfig(AppConfig):
    name = "common"
    verbose_name = "Socle commun"

    def ready(self):
        from . import schema  # noqa: F401 — enregistre les extensions OpenAPI
