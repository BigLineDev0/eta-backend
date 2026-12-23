"""Paramètres de l'académie : modification contrôlée et journalisée."""

from django.db import transaction

from .audit import record_audit
from .models import AcademySettings


@transaction.atomic
def update_academy_settings(*, actor, data, request=None) -> AcademySettings:
    AcademySettings.load()
    config = AcademySettings.objects.select_for_update().get(pk=AcademySettings.SINGLETON_ID)
    changed = {field: value for field, value in data.items() if getattr(config, field) != value}
    if not changed:
        return config
    before = {field: getattr(config, field) for field in changed}
    for field, value in changed.items():
        setattr(config, field, value)
    config.save()
    record_audit(
        actor=actor,
        action="academy_settings.update",
        target=config,
        before=before,
        after=changed,
        request=request,
    )
    return config
