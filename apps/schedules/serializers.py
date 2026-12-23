"""Sérialiseurs des séances. Un apprenant ne reçoit ni le motif d'annulation ni l'auteur de l'appel."""

from rest_framework import serializers

from apps.accounts.models import TrainerProfile
from apps.admissions.serializers import PersonRefSerializer
from apps.catalog.models import Module
from apps.cohorts.models import Cohort, Room
from apps.cohorts.serializers import CourseRefSerializer
from apps.students.serializers import CohortRefSerializer
from common.choices import DeliveryMode

from .models import Seance


class TrainerRefSerializer(serializers.ModelSerializer):
    full_name = serializers.CharField(source="user.get_full_name", read_only=True)

    class Meta:
        model = TrainerProfile
        fields = ["id", "full_name"]


class ModuleRefSerializer(serializers.ModelSerializer):
    class Meta:
        model = Module
        fields = ["id", "order", "title"]


class RoomRefSerializer(serializers.ModelSerializer):
    class Meta:
        model = Room
        fields = ["id", "name"]


class SeanceSerializer(serializers.ModelSerializer):
    cohort = CohortRefSerializer(read_only=True)
    course = CourseRefSerializer(source="cohort.session.course", read_only=True)
    trainer = TrainerRefSerializer(read_only=True)
    module = ModuleRefSerializer(read_only=True)
    room = RoomRefSerializer(read_only=True)
    attendance_taken_by = PersonRefSerializer(read_only=True)
    postponed_to = serializers.PrimaryKeyRelatedField(read_only=True)

    class Meta:
        model = Seance
        fields = [
            "id", "cohort", "course", "trainer", "module", "title", "description", "starts_at", "ends_at",
            "delivery_mode", "room", "online_url", "status", "change_reason", "postponed_to",
            "attendance_taken_at", "attendance_taken_by", "created_at",
        ]  # fmt: skip
        read_only_fields = fields


class SeanceResultSerializer(SeanceSerializer):
    warnings = serializers.ListField(
        child=serializers.CharField(), read_only=True, help_text="Conflits de salle (non bloquants)."
    )

    class Meta(SeanceSerializer.Meta):
        fields = [*SeanceSerializer.Meta.fields, "warnings"]
        read_only_fields = fields


class StudentSeanceSerializer(SeanceSerializer):
    class Meta(SeanceSerializer.Meta):
        fields = [
            "id", "cohort", "course", "trainer", "module", "title", "description", "starts_at", "ends_at",
            "delivery_mode", "room", "online_url", "status", "postponed_to",
        ]  # fmt: skip
        read_only_fields = fields


class SeanceWriteSerializer(serializers.Serializer):
    cohort = serializers.PrimaryKeyRelatedField(queryset=Cohort.objects.select_related("session__course"))
    trainer = serializers.PrimaryKeyRelatedField(
        queryset=TrainerProfile.objects.current(), required=False, allow_null=True,
        help_text="Par défaut : le formateur principal de la promotion.",
    )  # fmt: skip
    module = serializers.PrimaryKeyRelatedField(
        queryset=Module.objects.all(), required=False, allow_null=True
    )
    title = serializers.CharField(max_length=160, required=False, allow_blank=True)
    description = serializers.CharField(required=False, allow_blank=True)
    starts_at = serializers.DateTimeField()
    ends_at = serializers.DateTimeField()
    delivery_mode = serializers.ChoiceField(choices=DeliveryMode.choices, required=False)
    room = serializers.PrimaryKeyRelatedField(queryset=Room.objects.all(), required=False, allow_null=True)
    online_url = serializers.URLField(required=False, allow_blank=True)

    def validate(self, attrs):
        starts = attrs.get("starts_at", getattr(self.instance, "starts_at", None))
        ends = attrs.get("ends_at", getattr(self.instance, "ends_at", None))
        if starts and ends and ends <= starts:
            raise serializers.ValidationError({"ends_at": "La fin de la séance doit suivre son début."})
        return attrs


class SeanceUpdateSerializer(SeanceWriteSerializer):
    cohort = None  # la promotion d'une séance ne change pas
    starts_at = serializers.DateTimeField(required=False)
    ends_at = serializers.DateTimeField(required=False)


class PostponeSerializer(serializers.Serializer):
    starts_at = serializers.DateTimeField()
    ends_at = serializers.DateTimeField()
    reason = serializers.CharField(max_length=2000)

    def validate(self, attrs):
        if attrs["ends_at"] <= attrs["starts_at"]:
            raise serializers.ValidationError({"ends_at": "La fin de la séance doit suivre son début."})
        return attrs


class GenerateSerializer(serializers.Serializer):
    """`{ cohort, from, to, dry_run }` : `from` est un mot réservé en Python, d'où sa déclaration."""

    cohort = serializers.PrimaryKeyRelatedField(
        queryset=Cohort.objects.select_related("session__course", "room")
    )
    locals()["from"] = serializers.DateField()
    to = serializers.DateField()
    dry_run = serializers.BooleanField(required=False, default=False)


class PlannedSlotSerializer(serializers.Serializer):
    starts_at = serializers.DateTimeField()
    ends_at = serializers.DateTimeField()
    warnings = serializers.ListField(child=serializers.CharField())


class SkippedSlotSerializer(serializers.Serializer):
    starts_at = serializers.DateTimeField()
    ends_at = serializers.DateTimeField()
    reason = serializers.CharField()


class GenerateResultSerializer(serializers.Serializer):
    dry_run = serializers.BooleanField()
    created = serializers.IntegerField()
    planned = PlannedSlotSerializer(many=True)
    skipped = SkippedSlotSerializer(many=True)
