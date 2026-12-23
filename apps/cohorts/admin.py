from django.contrib import admin

from .models import Cohort, CohortModule, CohortTrainer, Room, Session


@admin.register(Room)
class RoomAdmin(admin.ModelAdmin):
    list_display = ("name", "capacity", "is_active")


@admin.register(Session)
class SessionAdmin(admin.ModelAdmin):
    """Statut en lecture seule : démarrage, suspension et clôture passent par l'API (journalisées)."""

    list_display = ("label", "course", "start_date", "end_date", "status", "registration_open")
    list_filter = ("status", "course", "registration_open")
    search_fields = ("label", "course__title")
    readonly_fields = ("status", "created_by", "created_at", "updated_at")

    def has_delete_permission(self, request, obj=None):
        return False


class CohortTrainerInline(admin.TabularInline):
    model = CohortTrainer
    extra = 0
    readonly_fields = ("trainer", "role", "start_date", "end_date")
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


class CohortModuleInline(admin.TabularInline):
    model = CohortModule
    extra = 0
    readonly_fields = ("module", "status", "started_at", "done_at")
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Cohort)
class CohortAdmin(admin.ModelAdmin):
    list_display = ("name", "session", "room", "status")
    list_filter = ("status", "session__course")
    search_fields = ("name", "short_name")
    readonly_fields = ("status", "closed_at", "closed_by", "created_at", "updated_at")
    inlines = [CohortTrainerInline, CohortModuleInline]

    def has_delete_permission(self, request, obj=None):
        return False
