from django.contrib import admin

from .models import AcademySettings, AuditLog, EmailLog


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    """Consultation seule : personne ne peut créer, modifier ou supprimer une entrée."""

    list_display = ("created_at", "action", "target_label", "actor", "source")
    list_filter = ("source", "action")
    search_fields = ("action", "target_label", "reason", "actor__email")
    date_hierarchy = "created_at"
    list_select_related = ("actor",)

    def get_readonly_fields(self, request, obj=None):
        return [field.name for field in self.model._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(AcademySettings)
class AcademySettingsAdmin(admin.ModelAdmin):
    readonly_fields = ("reminders_last_run_at",)
    fieldsets = (
        ("Finances", {"fields": ("due_soon_days", "payment_verification_required")}),
        (
            "Rappels et documents envoyés automatiquement",
            {
                "fields": (
                    "payment_reminders_enabled",
                    "reminder_days_before",
                    "overdue_reminder_days",
                    "email_receipts",
                    "email_certificates",
                    "reminders_last_run_at",
                )
            },
        ),
        ("Fichiers", {"fields": ("max_upload_mb",)}),
        (
            "Coordonnées imprimées sur les documents",
            {"fields": ("official_email", "official_phone", "secondary_phone", "address")},
        ),
        (
            "E-mails automatiques",
            {
                "fields": (
                    "email_lead_acknowledgment",
                    "lead_alert_email",
                    "email_admission_decisions",
                    "email_enrollment_updates",
                    "email_notification_kinds",
                )
            },
        ),
    )

    def has_add_permission(self, request):
        return not AcademySettings.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(EmailLog)
class EmailLogAdmin(admin.ModelAdmin):
    list_display = ("created_at", "kind", "to", "delivery")
    list_filter = ("delivery", "kind")
    search_fields = ("to", "subject")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
