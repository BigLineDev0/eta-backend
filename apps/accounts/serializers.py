"""Sérialiseurs des comptes. Le mot de passe et les jetons n'apparaissent dans aucune réponse."""

import re

from django.contrib.auth.password_validation import validate_password
from django.db import transaction
from rest_framework import serializers

from common.audit import record_audit
from common.mail import EmailDelivery
from common.models import AuditLog
from common.uploads import validate_image

from .choices import CREATABLE_ROLES, ROLE_CHANGE_CHOICES, Role, StaffFunction
from .models import TrainerProfile, User

# Lettres (accents compris), séparées par une espace, une apostrophe, un trait d'union ou un point.
NAME_PATTERN = re.compile(r"^[^\W\d_]+(?:[ '’.-]+[^\W\d_]+)*\.?$")


def clean_person_name(value: str, label: str) -> str:
    value = " ".join(value.split())
    if not value:
        raise serializers.ValidationError(f"Saisissez votre {label}.")
    if not NAME_PATTERN.match(value):
        raise serializers.ValidationError(
            f"Le {label} ne contient que des lettres, espaces, apostrophes, traits d'union ou points."
        )
    return value


class MeSerializer(serializers.ModelSerializer):
    """Profil de l'utilisateur connecté (`auth/me/`). Modifiables : nom et prénom (décision du 23/12/2026,
    journalisés), téléphone et photo. L'adresse e-mail reste corrigée par l'administration."""

    first_name = serializers.CharField(max_length=60, required=False)
    last_name = serializers.CharField(max_length=60, required=False)

    functions = serializers.ListField(child=serializers.CharField(), read_only=True)
    role = serializers.ChoiceField(choices=Role.choices, read_only=True, allow_null=True)
    permissions = serializers.SerializerMethodField()
    home = serializers.CharField(read_only=True)

    class Meta:
        model = User
        fields = [
            "id",
            "email",
            "first_name",
            "last_name",
            "phone",
            "photo",
            "kind",
            "role",
            "functions",
            "permissions",
            "home",
        ]
        read_only_fields = ["id", "email", "kind"]
        extra_kwargs = {"photo": {"allow_null": True, "help_text": "`null` retire la photo."}}

    def validate_first_name(self, value):
        return clean_person_name(value, "prénom")

    def validate_last_name(self, value):
        return clean_person_name(value, "nom")

    def update(self, user, validated_data):
        """Une photo remplacée ou retirée n'est pas conservée sur le serveur. Un changement de nom est
        journalisé ; une attestation déjà délivrée garde le nom imprimé à sa délivrance."""
        previous = user.photo.name if "photo" in validated_data else ""
        before = {"first_name": user.first_name, "last_name": user.last_name}
        user = super().update(user, validated_data)
        after = {"first_name": user.first_name, "last_name": user.last_name}
        if after != before:
            record_audit(
                actor=user,
                action="account.rename",
                target=user,
                before=before,
                after=after,
                request=self.context.get("request"),
            )
        if previous and previous != user.photo.name:
            storage = user.photo.storage
            transaction.on_commit(lambda: storage.delete(previous))
        return user

    def get_permissions(self, user) -> list[str]:
        return sorted(user.capabilities)

    def validate_photo(self, photo):
        return validate_image(photo, noun="La photo")


class LoginSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(trim_whitespace=False, style={"input_type": "password"})


class PasswordChangeSerializer(serializers.Serializer):
    current_password = serializers.CharField(trim_whitespace=False)
    new_password = serializers.CharField(trim_whitespace=False)

    def validate_current_password(self, value):
        if not self.context["request"].user.check_password(value):
            raise serializers.ValidationError("Mot de passe actuel incorrect.")
        return value

    def validate(self, attrs):
        validate_password_field(attrs["new_password"], self.context["request"].user)
        return attrs


class PasswordResetSerializer(serializers.Serializer):
    email = serializers.EmailField()


class PasswordResetConfirmSerializer(serializers.Serializer):
    uid = serializers.CharField()
    token = serializers.CharField()
    new_password = serializers.CharField(trim_whitespace=False)


def validate_password_field(password, user):
    """Validateurs de Django, erreurs rattachées au champ `new_password`."""
    from django.core.exceptions import ValidationError

    try:
        validate_password(password, user)
    except ValidationError as error:
        raise serializers.ValidationError({"new_password": list(error.messages)}) from error


# --- Gestion des comptes (accounts/users/) ---


class UserLimitedSerializer(serializers.ModelSerializer):
    """Consultation limitée (pédagogie, finances) : identité et rôle, rien d'autre."""

    functions = serializers.ListField(child=serializers.CharField(), read_only=True)
    role = serializers.ChoiceField(choices=Role.choices, read_only=True, allow_null=True)

    class Meta:
        model = User
        fields = ["id", "email", "first_name", "last_name", "kind", "role", "functions", "is_active"]
        read_only_fields = fields


class UserAdminSerializer(serializers.ModelSerializer):
    functions = serializers.ListField(child=serializers.CharField(), read_only=True)
    role = serializers.ChoiceField(choices=Role.choices, read_only=True, allow_null=True)
    deactivated_by = serializers.StringRelatedField()
    is_technical = serializers.BooleanField(
        source="is_superuser",
        read_only=True,
        help_text="Compte technique (superutilisateur Django) : géré depuis l'administration Django, "
        "ni désactivable ni modifiable ici.",
    )

    class Meta:
        model = User
        fields = [
            "id",
            "email",
            "first_name",
            "last_name",
            "phone",
            "photo",
            "kind",
            "role",
            "functions",
            "is_active",
            "is_technical",
            "must_set_password",
            "deactivated_at",
            "deactivated_by",
            "last_login",
            "created_at",
        ]
        read_only_fields = fields


INVITATION_EMAIL_HELP = (
    "Résultat de l'e-mail d'activation : remis au serveur d'envoi, aucun serveur configuré, ou échec."
)


class UserCreatedSerializer(UserAdminSerializer):
    """Compte créé, avec le résultat de l'e-mail d'activation (documentation de la réponse)."""

    invitation_email = serializers.ChoiceField(choices=EmailDelivery.choices, help_text=INVITATION_EMAIL_HELP)

    class Meta(UserAdminSerializer.Meta):
        fields = [*UserAdminSerializer.Meta.fields, "invitation_email"]
        read_only_fields = fields


class InvitationSentSerializer(serializers.Serializer):
    detail = serializers.CharField()
    invitation_email = serializers.ChoiceField(choices=EmailDelivery.choices, help_text=INVITATION_EMAIL_HELP)


class UserCreateSerializer(serializers.Serializer):
    email = serializers.EmailField()
    first_name = serializers.CharField(max_length=150)
    last_name = serializers.CharField(max_length=150)
    phone = serializers.CharField(max_length=32, required=False, allow_blank=True, default="")
    role = serializers.ChoiceField(choices=CREATABLE_ROLES)

    def validate_email(self, value):
        value = value.strip().lower()
        if User.objects.filter(email__iexact=value).exists():
            raise serializers.ValidationError("Un compte existe déjà avec cette adresse e-mail.")
        return value


class UserUpdateSerializer(serializers.Serializer):
    email = serializers.EmailField(required=False)
    first_name = serializers.CharField(max_length=150, required=False)
    last_name = serializers.CharField(max_length=150, required=False)
    phone = serializers.CharField(max_length=32, required=False, allow_blank=True)

    def validate_email(self, value):
        value = value.strip().lower()
        if User.objects.filter(email__iexact=value).exclude(pk=self.instance.pk).exists():
            raise serializers.ValidationError("Un compte existe déjà avec cette adresse e-mail.")
        return value


class RoleSerializer(serializers.Serializer):
    role = serializers.ChoiceField(choices=ROLE_CHANGE_CHOICES)
    reason = serializers.CharField(required=False, allow_blank=True, default="")


class InvitationLinkSerializer(serializers.Serializer):
    link = serializers.URLField(read_only=True)
    validity = serializers.CharField(read_only=True, help_text="Durée de validité, en clair.")


class FunctionsSerializer(serializers.Serializer):
    functions = serializers.ListField(child=serializers.ChoiceField(choices=StaffFunction.choices))
    reason = serializers.CharField(required=False, allow_blank=True, default="")


class AuditLogSerializer(serializers.ModelSerializer):
    actor = serializers.SerializerMethodField()

    class Meta:
        model = AuditLog
        fields = [
            "id",
            "created_at",
            "actor",
            "source",
            "action",
            "target_type",
            "target_id",
            "target_label",
            "before",
            "after",
            "reason",
        ]
        read_only_fields = fields

    def get_actor(self, entry) -> dict | None:
        if entry.actor is None:
            return None
        return {"id": entry.actor_id, "name": str(entry.actor)}


# --- Formateurs (accounts/trainers/) ---


class TrainerSerializer(serializers.ModelSerializer):
    user_id = serializers.IntegerField(source="user.id", read_only=True)
    email = serializers.EmailField(source="user.email", read_only=True)
    first_name = serializers.CharField(source="user.first_name", read_only=True)
    last_name = serializers.CharField(source="user.last_name", read_only=True)
    phone = serializers.CharField(source="user.phone", read_only=True)
    account_active = serializers.BooleanField(source="user.is_active", read_only=True)
    must_set_password = serializers.BooleanField(source="user.must_set_password", read_only=True)

    class Meta:
        model = TrainerProfile
        fields = [
            "id", "user_id", "email", "first_name", "last_name", "phone", "account_active",
            "must_set_password", "specialties", "skills", "bio", "availability_note", "status",
        ]  # fmt: skip


class TrainerCreateSerializer(serializers.Serializer):
    email = serializers.EmailField()
    first_name = serializers.CharField(max_length=150)
    last_name = serializers.CharField(max_length=150)
    phone = serializers.CharField(max_length=32, required=False, allow_blank=True, default="")
    specialties = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    skills = serializers.CharField(required=False, allow_blank=True, default="")
    bio = serializers.CharField(required=False, allow_blank=True, default="")
    availability_note = serializers.CharField(required=False, allow_blank=True, default="")

    def validate_email(self, value):
        value = value.strip().lower()
        if User.objects.filter(email__iexact=value).exists():
            raise serializers.ValidationError("Un compte existe déjà avec cette adresse e-mail.")
        return value
