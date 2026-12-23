"""Présences : consultation seulement. Saisie et corrections passent par l'API (historique, journal)."""

from django.contrib import admin

from apps.admissions.admin import ReadOnlyAdmin

from .models import Attendance, AttendanceChange


class AttendanceChangeInline(admin.TabularInline):
    model = AttendanceChange
    extra = 0
    fields = ("created_at", "from_status", "to_status", "reason", "author")
    readonly_fields = fields
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Attendance)
class AttendanceAdmin(ReadOnlyAdmin):
    list_display = ("enrollment", "seance", "status", "recorded_by", "recorded_at")
    list_filter = ("status",)
    list_select_related = ("enrollment__student__user", "seance__cohort", "recorded_by")
    inlines = [AttendanceChangeInline]
