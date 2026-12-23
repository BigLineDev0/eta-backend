"""Annonces et notifications dans l'administration Django : consultation seulement.

La publication passe par l'API (droits par promotion, notification des destinataires).
"""

from django.contrib import admin

from apps.admissions.admin import ReadOnlyAdmin

from .models import Announcement, Notification


@admin.register(Announcement)
class AnnouncementAdmin(ReadOnlyAdmin):
    list_display = ("title", "cohort", "audience", "author", "published_at")
    list_filter = ("audience",)
    list_select_related = ("cohort", "author")
    search_fields = ("title", "body")


@admin.register(Notification)
class NotificationAdmin(ReadOnlyAdmin):
    list_display = ("title", "kind", "recipient", "created_at", "read_at")
    list_filter = ("kind",)
    list_select_related = ("recipient",)
    search_fields = ("title", "recipient__email")
