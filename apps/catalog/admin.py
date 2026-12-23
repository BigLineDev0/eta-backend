from django.contrib import admin

from .models import Category, CertificationCriteria, Course, Module


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ("label", "slug", "order")
    prepopulated_fields = {"slug": ("label",)}


class ModuleInline(admin.TabularInline):
    model = Module
    extra = 0
    fields = ("order", "title", "summary", "topics", "duration_label")


class CertificationCriteriaInline(admin.StackedInline):
    model = CertificationCriteria
    can_delete = False
    max_num = 1


@admin.register(Course)
class CourseAdmin(admin.ModelAdmin):
    """Le statut de publication ne change que par les actions de l'API (journalisées)."""

    list_display = ("title", "code", "category", "publication_status", "featured", "order")
    list_filter = ("publication_status", "category", "featured")
    search_fields = ("title", "code", "slug")
    prepopulated_fields = {"slug": ("title",)}
    readonly_fields = ("publication_status", "published_at", "created_by", "created_at", "updated_at")
    inlines = [ModuleInline, CertificationCriteriaInline]

    def has_delete_permission(self, request, obj=None):
        return False
