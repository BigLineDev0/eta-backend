"""Finances dans l'administration Django.

Moyens de paiement : référentiel modifiable (sans suppression : ils sont liés aux paiements).
Échéances, paiements, reçus, remboursements, relances : consultation seulement. Toute opération
passe par l'API (contrôles, motifs, journal d'audit).
"""

from django.contrib import admin

from apps.admissions.admin import ReadOnlyAdmin

from .models import Installment, Payment, PaymentAllocation, PaymentMethod, PaymentReminder, Receipt, Refund


@admin.register(PaymentMethod)
class PaymentMethodAdmin(admin.ModelAdmin):
    list_display = ("label", "code", "requires_reference", "is_active", "order")
    list_editable = ("is_active", "order")

    def has_delete_permission(self, request, obj=None):
        return False

    def get_readonly_fields(self, request, obj=None):
        return ("code",) if obj else ()


@admin.register(Installment)
class InstallmentAdmin(ReadOnlyAdmin):
    list_display = ("enrollment", "rank", "label", "due_date", "amount_due", "waived_at")
    list_filter = ("kind",)
    list_select_related = ("enrollment__student__user", "enrollment__session")
    search_fields = ("enrollment__student__reference", "enrollment__student__user__last_name")


class AllocationInline(admin.TabularInline):
    model = PaymentAllocation
    extra = 0
    fields = ("installment", "amount")
    readonly_fields = fields
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Payment)
class PaymentAdmin(ReadOnlyAdmin):
    list_display = ("reference", "enrollment", "amount", "paid_on", "method", "status", "recorded_by")
    list_filter = ("status", "method")
    list_select_related = ("enrollment__student__user", "method", "recorded_by")
    search_fields = ("reference", "external_reference", "enrollment__student__reference")
    exclude = ("proof",)
    inlines = [AllocationInline]


@admin.register(Receipt)
class ReceiptAdmin(ReadOnlyAdmin):
    list_display = ("number", "payment", "issued_at", "issued_by")
    list_select_related = ("payment", "issued_by")
    search_fields = ("number", "payment__reference")


@admin.register(Refund)
class RefundAdmin(ReadOnlyAdmin):
    list_display = ("payment", "amount", "status", "requested_by", "decided_by")
    list_filter = ("status",)
    list_select_related = ("payment", "requested_by", "decided_by")


@admin.register(PaymentReminder)
class PaymentReminderAdmin(ReadOnlyAdmin):
    list_display = ("enrollment", "channel", "outcome", "occurred_at", "author")
    list_filter = ("channel",)
    list_select_related = ("enrollment__student__user", "author")
