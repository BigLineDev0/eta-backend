"""Annonces et notifications (API_DOCUMENTATION §13)."""

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.admissions.serializers import PersonRefSerializer
from apps.cohorts.models import Cohort
from apps.students.serializers import CohortRefSerializer

from .choices import Audience
from .messaging import MAX_MESSAGE_LENGTH
from .models import Announcement, Conversation, Message, Notification


class AnnouncementSerializer(serializers.ModelSerializer):
    cohort = CohortRefSerializer(read_only=True, allow_null=True)
    author = PersonRefSerializer(read_only=True)

    class Meta:
        model = Announcement
        fields = [
            "id",
            "cohort",
            "title",
            "body",
            "audience",
            "author",
            "status",
            "published_at",
            "edited_at",
        ]
        read_only_fields = fields


class AnnouncementCreateSerializer(serializers.Serializer):
    cohort = serializers.PrimaryKeyRelatedField(
        queryset=Cohort.objects.all(), required=False, allow_null=True, help_text="Vide : annonce générale."
    )
    title = serializers.CharField(max_length=120)
    body = serializers.CharField(max_length=5000)
    audience = serializers.ChoiceField(choices=Audience.choices, default=Audience.STUDENTS)
    publish = serializers.BooleanField(
        default=True, help_text="Faux : brouillon, visible de son seul auteur et sans notification."
    )


class AnnouncementUpdateSerializer(serializers.Serializer):
    cohort = serializers.PrimaryKeyRelatedField(
        queryset=Cohort.objects.all(), required=False, allow_null=True, help_text="Brouillon seulement."
    )
    title = serializers.CharField(max_length=120, required=False)
    body = serializers.CharField(max_length=5000, required=False)
    audience = serializers.ChoiceField(
        choices=Audience.choices, required=False, help_text="Brouillon seulement."
    )


class NotificationSerializer(serializers.ModelSerializer):
    is_read = serializers.SerializerMethodField()

    class Meta:
        model = Notification
        fields = ["id", "kind", "title", "body", "link", "target_type", "target_id", "created_at", "read_at",
                  "is_read"]  # fmt: skip
        read_only_fields = fields

    def get_is_read(self, notification) -> bool:
        return notification.read_at is not None


class ReadAllResultSerializer(serializers.Serializer):
    updated = serializers.IntegerField(help_text="Nombre de notifications marquées comme lues.")


# --- Messagerie (COM-006) ---


class ConversationSerializer(serializers.ModelSerializer):
    """Fil vu par un participant : `other` est son interlocuteur."""

    cohort = CohortRefSerializer(read_only=True)
    student = PersonRefSerializer(read_only=True)
    trainer = PersonRefSerializer(read_only=True)
    other = serializers.SerializerMethodField()
    unread = serializers.IntegerField(read_only=True, help_text="Messages reçus non lus.")
    last_message = serializers.CharField(
        source="last_body", read_only=True, allow_null=True, help_text="Début du dernier message."
    )
    reported = serializers.SerializerMethodField(help_text="Signalement en cours.")

    class Meta:
        model = Conversation
        fields = [
            "id",
            "cohort",
            "student",
            "trainer",
            "other",
            "last_message_at",
            "last_message",
            "unread",
            "reported",
        ]
        read_only_fields = fields

    @extend_schema_field(PersonRefSerializer)
    def get_other(self, obj):
        user = self.context["request"].user
        return PersonRefSerializer(obj.other(user)).data

    def get_reported(self, obj) -> bool:
        return obj.reported_at is not None and obj.resolved_at is None

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if data["last_message"] and len(data["last_message"]) > 120:
            data["last_message"] = data["last_message"][:119] + "…"
        return data


class ReportedConversationSerializer(serializers.ModelSerializer):
    """Fil signalé, vu par la pédagogie."""

    cohort = CohortRefSerializer(read_only=True)
    student = PersonRefSerializer(read_only=True)
    trainer = PersonRefSerializer(read_only=True)
    reported_by = PersonRefSerializer(read_only=True)
    resolved_by = PersonRefSerializer(read_only=True, allow_null=True)

    class Meta:
        model = Conversation
        fields = [
            "id",
            "cohort",
            "student",
            "trainer",
            "last_message_at",
            "reported_at",
            "reported_by",
            "report_reason",
            "resolved_at",
            "resolved_by",
        ]
        read_only_fields = fields


class ConversationStartSerializer(serializers.Serializer):
    cohort = serializers.PrimaryKeyRelatedField(queryset=Cohort.objects.all())
    person = serializers.IntegerField(help_text="Identifiant du compte de l'interlocuteur.")


class ContactSerializer(serializers.Serializer):
    cohort = CohortRefSerializer()
    person = PersonRefSerializer()
    conversation = serializers.IntegerField(allow_null=True, help_text="Fil existant, sinon nul.")


class MessageSerializer(serializers.ModelSerializer):
    author = PersonRefSerializer(read_only=True)

    class Meta:
        model = Message
        fields = ["id", "author", "body", "created_at", "read_at"]
        read_only_fields = fields


class MessageInputSerializer(serializers.Serializer):
    body = serializers.CharField(max_length=MAX_MESSAGE_LENGTH, trim_whitespace=True)


class ThreadSerializer(serializers.Serializer):
    conversation = serializers.IntegerField()
    access = serializers.ChoiceField(choices=["participant", "moderator"])
    can_write = serializers.BooleanField(help_text="Faux si la relation a pris fin, ou pour la pédagogie.")
    messages = MessageSerializer(many=True)


class ReasonInputSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=1000)


class NoteInputSerializer(serializers.Serializer):
    note = serializers.CharField(max_length=1000, required=False, allow_blank=True, default="")
