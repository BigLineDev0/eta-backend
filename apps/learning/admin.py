"""Pédagogie dans l'administration Django : consultation seulement.

Ressources, devoirs, rendus et notes se gèrent par l'API (périmètre, contrôles des fichiers,
historique des notes). Les fichiers privés ne sont pas exposés ici.
"""

from django.contrib import admin

from apps.admissions.admin import ReadOnlyAdmin

from .models import Assignment, BankQuestion, Grade, GradeChange, QuizQuestion, Resource, Submission


@admin.register(Resource)
class ResourceAdmin(ReadOnlyAdmin):
    list_display = ("title", "kind", "course", "cohort", "module", "is_published", "author")
    list_filter = ("kind", "is_published")
    list_select_related = ("course", "cohort", "module", "author")
    search_fields = ("title",)
    exclude = ("file",)


class QuizQuestionInline(admin.TabularInline):
    model = QuizQuestion
    extra = 0
    fields = ("order", "text", "points")
    readonly_fields = fields
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(BankQuestion)
class BankQuestionAdmin(ReadOnlyAdmin):
    list_display = ("theme", "text", "course", "points", "author", "updated_at")
    list_filter = ("course",)
    list_select_related = ("course", "author")
    search_fields = ("text", "theme")


@admin.register(Assignment)
class AssignmentAdmin(ReadOnlyAdmin):
    list_display = ("title", "cohort", "kind", "due_at", "status", "is_mandatory")
    list_filter = ("status", "kind", "is_mandatory")
    list_select_related = ("cohort",)
    search_fields = ("title", "cohort__name")
    inlines = [QuizQuestionInline]


@admin.register(Submission)
class SubmissionAdmin(ReadOnlyAdmin):
    list_display = ("assignment", "enrollment", "submitted_at", "is_late")
    list_filter = ("is_late",)
    list_select_related = ("assignment", "enrollment__student__user")
    search_fields = ("assignment__title", "enrollment__student__reference")
    exclude = ("file",)


class GradeChangeInline(admin.TabularInline):
    model = GradeChange
    extra = 0
    fields = ("created_at", "from_score", "to_score", "after_publication", "reason", "author")
    readonly_fields = fields
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Grade)
class GradeAdmin(ReadOnlyAdmin):
    list_display = ("submission", "score", "graded_by", "graded_at", "published_at")
    list_select_related = ("submission__assignment", "submission__enrollment__student__user", "graded_by")
    inlines = [GradeChangeInline]
