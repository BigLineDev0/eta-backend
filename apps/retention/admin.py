"""Suivi du décrochage dans l'administration Django : consultation seulement.

Les alertes, la chronologie et les actions se gèrent par l'API (périmètre, transitions, journal). Le
motif d'interruption et le commentaire confidentiel ne sont pas affichés ici (pédagogie seulement).
Les règles se règlent par `retention/rules/` (contrôle des paramètres, journal d'audit).
"""

from django.contrib import admin

from apps.admissions.admin import ReadOnlyAdmin

from .models import Alert, AlertEvent, AlertRule, SupportAction


@admin.register(AlertRule)
class AlertRuleAdmin(ReadOnlyAdmin):
    list_display = ("label", "code", "level", "is_active", "params", "updated_by", "updated_at")


class EventInline(admin.TabularInline):
    model = AlertEvent
    extra = 0
    fields = ("created_at", "kind", "text", "author")
    readonly_fields = fields
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Alert)
class AlertAdmin(ReadOnlyAdmin):
    list_display = ("enrollment", "state", "origin", "owner", "opened_at", "closed_at")
    list_filter = ("state", "origin")
    list_select_related = ("enrollment__student__user", "enrollment__session", "owner")
    search_fields = ("enrollment__student__reference", "enrollment__student__user__last_name")
    exclude = ("closure_reason", "reason_comment")
    inlines = [EventInline]


@admin.register(SupportAction)
class SupportActionAdmin(ReadOnlyAdmin):
    list_display = ("alert", "action_type", "owner", "due_date", "status")
    list_filter = ("status", "action_type")
    list_select_related = ("alert__enrollment__student__user", "owner")
