"""Administration technique des admissions : consultation seulement.

Le suivi (statuts, décisions, annulations) passe par l'API, qui applique les règles et écrit
l'historique et le journal d'audit. Rien n'est supprimable : les demandes portent l'historique.
"""

from django.contrib import admin

from .models import ContactMessage, Lead, LeadActivity


class ReadOnlyAdmin(admin.ModelAdmin):
    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class LeadActivityInline(admin.TabularInline):
    model = LeadActivity
    extra = 0
    fields = ("occurred_at", "kind", "outcome", "text", "from_status", "to_status", "author")
    readonly_fields = fields
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Lead)
class LeadAdmin(ReadOnlyAdmin):
    list_display = (
        "reference",
        "first_name",
        "last_name",
        "course",
        "status",
        "source",
        "owner",
        "created_at",
    )
    list_filter = ("status", "source", "origin_channel", "course")
    search_fields = ("reference", "first_name", "last_name", "email", "phone")
    list_select_related = ("course", "owner")
    inlines = [LeadActivityInline]


@admin.register(ContactMessage)
class ContactMessageAdmin(ReadOnlyAdmin):
    list_display = ("full_name", "subject", "status", "created_at")
    list_filter = ("status", "subject")
    search_fields = ("full_name", "email", "phone")
