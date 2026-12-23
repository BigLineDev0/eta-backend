"""Séances : consultation seulement. Planification, annulation et report passent par l'API."""

from django.contrib import admin
from django.db import models

from apps.admissions.admin import ReadOnlyAdmin

from .models import Seance


@admin.register(Seance)
class SeanceAdmin(ReadOnlyAdmin):
    list_display = ("cohort", "title", "starts_at", "status", "trainer", "room", "attendance_taken_at")
    list_filter = ("status", "cohort")
    list_select_related = ("cohort", "trainer__user", "room")
    date_hierarchy = "starts_at"
    # Comportement de Django 6.0 dès maintenant : un lien sans schéma est lu en https.
    formfield_overrides = {models.URLField: {"assume_scheme": "https"}}
