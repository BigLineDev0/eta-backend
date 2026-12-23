"""Administration technique des comptes.

Les opérations sensibles (création, fonctions, désactivation, mot de passe forcé) passent par
`services` et sont donc inscrites au journal d'audit. Aucun compte n'est supprimé : on le désactive.
"""

from django import forms
from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin
from django.contrib.auth.forms import AdminUserCreationForm, UserChangeForm
from django.contrib.auth.models import Group

from common.models import AuditSource

from . import services
from .choices import StaffFunction, UserKind
from .models import TrainerProfile, User

# Les fonctions sont une liste fixe gérée par le code (migrations) : on ne les crée ni ne les
# renomme depuis l'administration, sinon les droits associés ne correspondraient plus.
admin.site.unregister(Group)


class FunctionsFieldMixin(forms.Form):
    functions = forms.MultipleChoiceField(
        label="Fonctions",
        choices=StaffFunction.choices,
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text="Réservées aux comptes de l'équipe. Les droits sont l'union des fonctions cochées.",
    )

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("functions") and cleaned.get("kind") != UserKind.STAFF:
            self.add_error("functions", "Seuls les comptes de l'équipe peuvent recevoir des fonctions.")
        return cleaned


class UserAddForm(FunctionsFieldMixin, AdminUserCreationForm):
    class Meta:
        model = User
        fields = ("email", "first_name", "last_name", "kind", "phone")


class UserEditForm(FunctionsFieldMixin, UserChangeForm):
    audit_reason = forms.CharField(
        label="Motif",
        required=False,
        widget=forms.Textarea(attrs={"rows": 2}),
        help_text="Obligatoire pour désactiver le compte. Inscrit au journal d'audit.",
    )

    class Meta:
        model = User
        fields = (
            "email",
            "first_name",
            "last_name",
            "phone",
            "photo",
            "kind",
            "is_active",
            "is_staff",
            "is_superuser",
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.fields["functions"].initial = self.instance.functions

    def clean(self):
        cleaned = super().clean()
        deactivating = self.instance.is_active and cleaned.get("is_active") is False
        if deactivating and not (cleaned.get("audit_reason") or "").strip():
            self.add_error("audit_reason", "Indiquez le motif de la désactivation.")
        return cleaned


class TrainerProfileInline(admin.StackedInline):
    model = TrainerProfile
    can_delete = False
    extra = 0
    max_num = 1
    verbose_name_plural = "Profil formateur (comptes formateurs uniquement)"


@admin.register(User)
class UserAdmin(DjangoUserAdmin):
    form = UserEditForm
    add_form = UserAddForm
    inlines = [TrainerProfileInline]

    list_display = ("email", "last_name", "first_name", "kind", "functions_display", "is_active")
    list_filter = ("kind", "is_active", "groups", "is_staff")
    search_fields = ("email", "first_name", "last_name", "phone")
    ordering = ("last_name", "first_name")
    readonly_fields = (
        "must_set_password",
        "deactivated_at",
        "deactivated_by",
        "last_login",
        "created_at",
        "updated_at",
    )

    fieldsets = (
        (None, {"fields": ("email", "password")}),
        ("Identité", {"fields": ("first_name", "last_name", "phone", "photo")}),
        ("Espace et fonctions", {"fields": ("kind", "functions")}),
        (
            "Statut du compte",
            {
                "fields": (
                    "is_active",
                    "audit_reason",
                    "must_set_password",
                    "deactivated_at",
                    "deactivated_by",
                )
            },
        ),
        ("Administration technique", {"classes": ("collapse",), "fields": ("is_staff", "is_superuser")}),
        ("Dates", {"fields": ("last_login", "created_at", "updated_at")}),
    )
    add_fieldsets = (
        (
            None,
            {
                "classes": ("wide",),
                "fields": ("email", "first_name", "last_name", "phone", "kind", "functions"),
            },
        ),
        ("Mot de passe", {"classes": ("wide",), "fields": ("usable_password", "password1", "password2")}),
    )

    @admin.display(description="Fonctions")
    def functions_display(self, obj):
        return ", ".join(StaffFunction(code).label for code in obj.functions) or "—"

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related("groups")

    def get_readonly_fields(self, request, obj=None):
        fields = list(super().get_readonly_fields(request, obj))
        # Seul un superutilisateur peut accorder l'accès à l'administration technique.
        if not request.user.is_superuser:
            fields += ["is_staff", "is_superuser"]
        return fields

    def get_inline_instances(self, request, obj=None):
        if obj is None or obj.kind != UserKind.TRAINER:
            return []
        return super().get_inline_instances(request, obj)

    def has_delete_permission(self, request, obj=None):
        return False

    def save_model(self, request, obj, form, change):
        active_changed = change and "is_active" in form.changed_data
        if active_changed:
            # Le changement d'état passe par le service (motif, horodatage, journal).
            obj.is_active = not obj.is_active
        if not change and not obj.has_usable_password():
            obj.must_set_password = True
        super().save_model(request, obj, form, change)

        context = {"actor": request.user, "source": AuditSource.ADMIN, "request": request}
        if not change:
            services.record_account_created(user=obj, **context)
        elif active_changed:
            reason = form.cleaned_data.get("audit_reason", "")
            if obj.is_active:
                services.deactivate(user=obj, reason=reason, **context)
            else:
                services.reactivate(user=obj, reason=reason, **context)

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        services.set_functions(
            actor=request.user,
            user=form.instance,
            codes=form.cleaned_data.get("functions", []),
            reason=form.cleaned_data.get("audit_reason", ""),
            source=AuditSource.ADMIN,
            request=request,
        )

    def user_change_password(self, request, id, form_url=""):
        response = super().user_change_password(request, id, form_url)
        if request.method == "POST" and response.status_code == 302:
            services.record_forced_password_reset(
                actor=request.user, user=self.get_object(request, id), request=request
            )
        return response
