"""Administration technique des dossiers et inscriptions : consultation seulement.

Confirmation, affectation, suspension et annulation passent par l'API, qui applique les règles,
tient l'historique et écrit le journal d'audit. Rien n'est supprimable.
"""

from django.contrib import admin

from apps.admissions.admin import ReadOnlyAdmin
from apps.finance.models import Installment

from .models import Enrollment, EnrollmentStatusChange, StudentDocument, StudentProfile


class EnrollmentChangeInline(admin.TabularInline):
    model = EnrollmentStatusChange
    extra = 0
    fields = ("created_at", "field", "from_value", "to_value", "reason", "author")
    readonly_fields = fields
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


class InstallmentInline(admin.TabularInline):
    model = Installment
    extra = 0
    fields = ("rank", "kind", "label", "due_date", "amount_due", "waived_at")
    readonly_fields = fields
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(StudentProfile)
class StudentProfileAdmin(ReadOnlyAdmin):
    list_display = ("reference", "user", "city", "created_at")
    search_fields = ("reference", "user__first_name", "user__last_name", "user__email")
    list_select_related = ("user",)


@admin.register(Enrollment)
class EnrollmentAdmin(ReadOnlyAdmin):
    list_display = ("student", "session", "cohort", "status", "participation_status", "confirmed_at")
    list_filter = ("status", "participation_status", "session")
    search_fields = ("student__reference", "student__user__last_name", "student__user__email")
    list_select_related = ("student__user", "session__course", "cohort")
    inlines = [InstallmentInline, EnrollmentChangeInline]


@admin.register(StudentDocument)
class StudentDocumentAdmin(ReadOnlyAdmin):
    list_display = ("title", "kind", "student", "lead", "shared_with_student", "uploaded_by", "removed_at")
    list_filter = ("kind", "shared_with_student")
    list_select_related = ("student__user", "lead", "uploaded_by")
    search_fields = ("title", "student__reference", "lead__reference")
    exclude = ("file",)
