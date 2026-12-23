from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.accounts.models import phone_validator
from apps.communications.choices import ALWAYS_EMAILED_KINDS, NotificationKind

from .mail import EmailDelivery, delivery_configured
from .models import AcademySettings, EmailLog


class ChoiceItemSerializer(serializers.Serializer):
    id = serializers.CharField()
    label = serializers.CharField()


class ReasonSerializer(serializers.Serializer):
    """Motif d'une opération sensible (REGLES_METIER §9). Obligatoire ou non selon l'opération."""

    reason = serializers.CharField(required=False, allow_blank=True, default="")


class ScopeSerializer(serializers.Serializer):
    """Périmètre d'un indicateur (REGLES_METIER §10) : formation, session, promotion, ou nul."""

    course = serializers.IntegerField(allow_null=True)
    session = serializers.IntegerField(allow_null=True)
    cohort = serializers.IntegerField(allow_null=True)


class AcademySettingsSerializer(serializers.ModelSerializer):
    """Paramètres modifiables par l'administration. Les coordonnées restent vides tant qu'elles manquent."""

    due_soon_days = serializers.IntegerField(min_value=1, max_value=60)
    reminder_days_before = serializers.IntegerField(min_value=1, max_value=30)
    overdue_reminder_days = serializers.IntegerField(min_value=1, max_value=60)
    max_upload_mb = serializers.IntegerField(min_value=1, max_value=50)
    official_phone = serializers.CharField(max_length=32, allow_blank=True, validators=[phone_validator])
    secondary_phone = serializers.CharField(max_length=32, allow_blank=True, validators=[phone_validator])
    email_notification_kinds = serializers.ListField(
        child=serializers.ChoiceField(choices=NotificationKind.choices),
        max_length=len(NotificationKind.choices),
        help_text="Notifications de la plateforme aussi envoyées par e-mail (COM-005).",
    )
    email_configured = serializers.SerializerMethodField(
        help_text="Un serveur d'envoi et un expéditeur sont-ils configurés sur le serveur ?"
    )
    notification_kinds = serializers.SerializerMethodField(
        help_text="Types de notifications proposés pour l'envoi par e-mail."
    )

    class Meta:
        model = AcademySettings
        fields = [
            "official_email", "official_phone", "secondary_phone", "address", "opening_hours",
            "facebook_url", "instagram_url", "whatsapp_url", "youtube_url", "presentation_video_id",
            "due_soon_days", "payment_verification_required", "max_upload_mb",
            "email_lead_acknowledgment", "lead_alert_email", "email_admission_decisions",
            "email_enrollment_updates", "email_notification_kinds", "email_configured", "notification_kinds",
            "payment_reminders_enabled", "reminder_days_before", "overdue_reminder_days", "email_receipts",
            "email_certificates", "reminders_last_run_at", "updated_at",
        ]  # fmt: skip
        read_only_fields = ["reminders_last_run_at", "updated_at"]

    def get_email_configured(self, _settings) -> bool:
        return delivery_configured()

    @extend_schema_field(ChoiceItemSerializer(many=True))
    def get_notification_kinds(self, _settings):
        return [
            {"id": value, "label": label}
            for value, label in NotificationKind.choices
            if value not in ALWAYS_EMAILED_KINDS
        ]

    def validate_email_notification_kinds(self, value):
        # Ordre stable et sans doublon : le journal n'enregistre qu'un vrai changement. Les rappels de
        # paiement partent toujours par e-mail : ils ne sont pas proposés ici.
        return [
            kind
            for kind, _label in NotificationKind.choices
            if kind in value and kind not in ALWAYS_EMAILED_KINDS
        ]


class EmailLogSerializer(serializers.ModelSerializer):
    kind_label = serializers.CharField(source="get_kind_display", read_only=True)
    delivery = serializers.ChoiceField(choices=EmailDelivery.choices)

    class Meta:
        model = EmailLog
        fields = ["id", "kind", "kind_label", "to", "subject", "delivery", "error", "created_at"]


class TestEmailSerializer(serializers.Serializer):
    delivery = serializers.ChoiceField(choices=EmailDelivery.choices)
    to = serializers.EmailField()


class DeliverySerializer(serializers.Serializer):
    """Résultat d'un envoi par e-mail : jamais annoncé comme remis s'il ne l'a pas été."""

    delivery = serializers.ChoiceField(choices=EmailDelivery.choices)
    to = serializers.EmailField()
