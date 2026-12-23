"""Sérialiseurs des admissions.

Formulaires publics : seuls les champs saisis par le visiteur sont acceptés ; statut, origine,
horodatage et version du consentement sont fixés par le serveur. La réponse ne renvoie que la
référence, sans rien révéler des demandes existantes (doublons).
"""

import re

from rest_framework import serializers

from apps.accounts.models import User
from apps.catalog.models import Course
from apps.catalog.selectors import open_sessions, public_courses
from apps.cohorts.models import Cohort, Session
from apps.cohorts.serializers import CourseRefSerializer
from common.choices import DeliveryMode

from .choices import (
    DECISIONS,
    FOLLOW_UP_TARGETS,
    MANUAL_ACTIVITY_KINDS,
    ActivityKind,
    ContactSubject,
    LeadStatus,
    LearnerLevel,
    LearnerSituation,
    OriginChannel,
)
from .models import ContactMessage, Lead, LeadActivity

SENEGAL_PHONE = re.compile(r"^(\+221|00221)?[37]\d{8}$")
INTERNATIONAL_PHONE = re.compile(r"^(\+|00)\d{8,15}$")


def validate_phone(value):
    """Mêmes règles que le formulaire du site (`utils/validators.js`)."""
    value = value.strip()
    if not value:
        return value
    digits = re.sub(r"[\s.-]", "", value)
    if not (SENEGAL_PHONE.match(digits) or INTERNATIONAL_PHONE.match(digits)):
        raise serializers.ValidationError("Numéro invalide. Exemple : 77 123 45 67 ou +221 77 123 45 67.")
    return value


def validate_consent(value):
    if value is not True:
        raise serializers.ValidationError("Votre accord est nécessaire pour traiter votre demande.")
    return value


# --- Formulaires publics ---


class ApplicationSerializer(serializers.Serializer):
    """Préinscription (ADM-001). `course` : identifiant public (slug) d'une formation publiée."""

    first_name = serializers.CharField(min_length=2, max_length=60)
    last_name = serializers.CharField(min_length=2, max_length=60)
    email = serializers.EmailField()
    phone = serializers.CharField(max_length=30, validators=[validate_phone])
    course = serializers.SlugRelatedField(
        slug_field="slug",
        queryset=Course.objects.none(),
        error_messages={"does_not_exist": "Cette formation n'est pas proposée à la préinscription."},
    )
    preferred_session = serializers.PrimaryKeyRelatedField(
        queryset=Session.objects.none(),
        required=False,
        allow_null=True,
        error_messages={"does_not_exist": "Cette session n'est pas ouverte à la préinscription."},
    )
    preferred_mode = serializers.ChoiceField(choices=DeliveryMode.choices, required=False, allow_blank=True)
    situation = serializers.ChoiceField(choices=LearnerSituation.choices)
    level = serializers.ChoiceField(choices=LearnerLevel.choices, required=False, allow_blank=True)
    origin_channel = serializers.ChoiceField(choices=OriginChannel.choices, required=False, allow_blank=True)
    message = serializers.CharField(max_length=1000, required=False, allow_blank=True)
    consent = serializers.BooleanField(validators=[validate_consent])

    def get_fields(self):
        fields = super().get_fields()
        fields["course"].queryset = public_courses()
        # Seules les sessions ouvertes à la préinscription peuvent être choisies.
        fields["preferred_session"].queryset = open_sessions()
        return fields

    def validate(self, attrs):
        attrs.pop("consent")
        return attrs


class ApplicationReceiptSerializer(serializers.Serializer):
    reference = serializers.CharField()
    acknowledgment_sent = serializers.BooleanField(
        help_text="L'accusé de réception a-t-il été remis au serveur d'envoi ?"
    )


class ContactSerializer(serializers.Serializer):
    full_name = serializers.CharField(min_length=2, max_length=120)
    email = serializers.EmailField()
    phone = serializers.CharField(
        max_length=30, required=False, allow_blank=True, validators=[validate_phone]
    )
    subject = serializers.ChoiceField(choices=ContactSubject.choices)
    message = serializers.CharField(min_length=10, max_length=2000)
    consent = serializers.BooleanField(validators=[validate_consent])

    def validate(self, attrs):
        attrs.pop("consent")
        return attrs


# --- Références imbriquées ---


class PersonRefSerializer(serializers.ModelSerializer):
    full_name = serializers.CharField(source="get_full_name", read_only=True)

    class Meta:
        model = User
        fields = ["id", "full_name"]


class SessionRefSerializer(serializers.ModelSerializer):
    class Meta:
        model = Session
        fields = ["id", "label", "start_date", "delivery_mode"]


class LeadRefSerializer(serializers.ModelSerializer):
    class Meta:
        model = Lead
        fields = ["id", "reference", "status"]


# --- Messages de contact ---


class ContactMessageSerializer(serializers.ModelSerializer):
    handled_by = PersonRefSerializer(read_only=True)
    lead = LeadRefSerializer(read_only=True)

    class Meta:
        model = ContactMessage
        fields = [
            "id", "full_name", "email", "phone", "subject", "message", "consent_at", "consent_version",
            "status", "handled_by", "handled_at", "lead", "created_at",
        ]  # fmt: skip
        read_only_fields = fields


class ContactToLeadSerializer(serializers.Serializer):
    """Compléments facultatifs ; par défaut, nom et coordonnées sont repris du message."""

    first_name = serializers.CharField(max_length=60, required=False)
    last_name = serializers.CharField(max_length=60, required=False, allow_blank=True)
    course = serializers.PrimaryKeyRelatedField(
        queryset=Course.objects.all(), required=False, allow_null=True
    )
    origin_channel = serializers.ChoiceField(choices=OriginChannel.choices, required=False, allow_blank=True)
    owner = serializers.PrimaryKeyRelatedField(
        queryset=User.objects.filter(kind="staff"), required=False, allow_null=True
    )


# --- Demandes ---


class LeadListSerializer(serializers.ModelSerializer):
    course = CourseRefSerializer(read_only=True)
    owner = PersonRefSerializer(read_only=True)
    possible_duplicate_of = LeadRefSerializer(read_only=True)
    full_name = serializers.CharField(read_only=True)

    class Meta:
        model = Lead
        fields = [
            "id", "reference", "status", "source", "origin_channel", "first_name", "last_name", "full_name",
            "email", "phone", "course", "owner", "next_follow_up_at", "possible_duplicate_of", "created_at",
        ]  # fmt: skip
        read_only_fields = fields


class LeadSerializer(serializers.ModelSerializer):
    """Détail, création manuelle et modification. Statut et décision : actions dédiées."""

    course = serializers.PrimaryKeyRelatedField(
        queryset=Course.objects.all(), required=False, allow_null=True, write_only=True
    )
    preferred_session = serializers.PrimaryKeyRelatedField(
        queryset=Session.objects.all(), required=False, allow_null=True, write_only=True
    )
    owner = serializers.PrimaryKeyRelatedField(
        queryset=User.objects.filter(kind="staff"), required=False, allow_null=True, write_only=True
    )
    phone = serializers.CharField(
        max_length=30, required=False, allow_blank=True, validators=[validate_phone]
    )
    course_detail = CourseRefSerializer(source="course", read_only=True)
    preferred_session_detail = SessionRefSerializer(source="preferred_session", read_only=True)
    owner_detail = PersonRefSerializer(source="owner", read_only=True)
    decided_by = PersonRefSerializer(read_only=True)
    created_by = PersonRefSerializer(read_only=True)
    possible_duplicate_of = LeadRefSerializer(read_only=True)
    contact_message = serializers.SerializerMethodField(
        help_text="Message de contact d'origine, le cas échéant."
    )
    full_name = serializers.CharField(read_only=True)

    class Meta:
        model = Lead
        fields = [
            "id", "reference", "status", "source", "origin_channel", "first_name", "last_name", "full_name",
            "email", "phone", "course", "course_detail", "preferred_session", "preferred_session_detail",
            "preferred_mode", "situation", "level", "message", "consent_at", "consent_version", "owner",
            "owner_detail", "next_follow_up_at", "decision_comment", "decided_by", "decided_at",
            "cancel_reason", "possible_duplicate_of", "contact_message", "enrollment", "created_by",
            "created_at", "updated_at",
        ]  # fmt: skip
        read_only_fields = [
            "reference", "status", "source", "consent_at", "consent_version", "decision_comment",
            "decided_at", "cancel_reason", "enrollment", "created_at", "updated_at",
        ]  # fmt: skip
        extra_kwargs = {"first_name": {"required": True}}
        validators = []  # contraintes vérifiées par le modèle (full_clean) dans le service

    def get_contact_message(self, lead) -> int | None:
        message = getattr(lead, "contact_message", None)
        return message.pk if message is not None else None

    def validate(self, attrs):
        email = attrs.get("email", getattr(self.instance, "email", ""))
        phone = attrs.get("phone", getattr(self.instance, "phone", ""))
        if not (email or phone):
            raise serializers.ValidationError(
                {"email": "Indiquez au moins une adresse e-mail ou un numéro de téléphone."}
            )
        return attrs


class StatusChangeSerializer(serializers.Serializer):
    status = serializers.ChoiceField(
        choices=[(code, LeadStatus(code).label) for code in sorted(FOLLOW_UP_TARGETS)],
        help_text="Suivi courant uniquement : les décisions passent par `decision/`, "
        "l'annulation par `cancel/`, la conversion par `convert/`.",
    )
    comment = serializers.CharField(max_length=2000, required=False, allow_blank=True, default="")


class DecisionSerializer(serializers.Serializer):
    decision = serializers.ChoiceField(choices=[(code, LeadStatus(code).label) for code in sorted(DECISIONS)])
    comment = serializers.CharField(
        max_length=2000,
        required=False,
        allow_blank=True,
        default="",
        help_text="Obligatoire pour un refus ou une mise en attente.",
    )


class CancelSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=2000)


class LeadActivitySerializer(serializers.ModelSerializer):
    author = PersonRefSerializer(read_only=True)

    class Meta:
        model = LeadActivity
        fields = [
            "id", "kind", "outcome", "text", "occurred_at", "author", "from_status", "to_status",
            "created_at",
        ]  # fmt: skip
        read_only_fields = fields


class LeadActivityCreateSerializer(serializers.Serializer):
    """Échange saisi par l'équipe ; les types `status_change` et `assignment` sont réservés au système."""

    kind = serializers.ChoiceField(
        choices=[(code, ActivityKind(code).label) for code in sorted(MANUAL_ACTIVITY_KINDS)]
    )
    occurred_at = serializers.DateTimeField(required=False, help_text="Par défaut : maintenant.")
    outcome = serializers.CharField(max_length=160, required=False, allow_blank=True, default="")
    text = serializers.CharField(max_length=2000, required=False, allow_blank=True, default="")


class LeadSummarySerializer(serializers.Serializer):
    total = serializers.IntegerField()
    by_status = serializers.DictField(child=serializers.IntegerField())


class ConvertSerializer(serializers.Serializer):
    session = serializers.PrimaryKeyRelatedField(queryset=Session.objects.select_related("course"))
    cohort = serializers.PrimaryKeyRelatedField(
        queryset=Cohort.objects.select_related("session"), required=False, allow_null=True
    )
    force_capacity = serializers.BooleanField(
        required=False, default=False, help_text="Dépasser la capacité (fonction admin, motif obligatoire)."
    )
    reason = serializers.CharField(required=False, allow_blank=True, default="")


class EnrollSerializer(serializers.Serializer):
    """« Accepter et inscrire » : la session choisie ; son groupe d'apprenants est attribué d'office."""

    session = serializers.PrimaryKeyRelatedField(queryset=Session.objects.select_related("course"))
    comment = serializers.CharField(
        required=False, allow_blank=True, default="", max_length=2000, help_text="Commentaire de la décision."
    )
    force_capacity = serializers.BooleanField(
        required=False, default=False, help_text="Dépasser la capacité (fonction admin, motif obligatoire)."
    )
    reason = serializers.CharField(required=False, allow_blank=True, default="")
