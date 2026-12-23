"""Attestations dans l'administration Django : consultation seulement.

La délivrance et la révocation passent par l'API (critères, confirmation, motif, journal d'audit).
"""

from django.contrib import admin

from apps.admissions.admin import ReadOnlyAdmin

from .models import Certificate


@admin.register(Certificate)
class CertificateAdmin(ReadOnlyAdmin):
    list_display = ("number", "holder_name", "course_title", "status", "issued_at", "issued_by", "revoked_at")
    list_filter = ("status",)
    list_select_related = ("issued_by",)
    search_fields = ("number", "holder_name", "enrollment__student__reference")
