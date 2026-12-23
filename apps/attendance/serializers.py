from rest_framework import serializers

from apps.admissions.serializers import PersonRefSerializer
from apps.schedules.models import Seance
from apps.schedules.serializers import ModuleRefSerializer
from apps.students.serializers import CohortRefSerializer, StudentRefSerializer

from .choices import AttendanceStatus
from .models import Attendance, AttendanceChange


class SeanceBriefSerializer(serializers.ModelSerializer):
    module = ModuleRefSerializer(read_only=True)

    class Meta:
        model = Seance
        fields = ["id", "title", "module", "starts_at", "ends_at", "status"]


class SheetEntrySerializer(serializers.Serializer):
    enrollment = serializers.IntegerField()
    student = StudentRefSerializer()
    enrollment_status = serializers.CharField()
    status = serializers.ChoiceField(choices=AttendanceStatus.choices, allow_null=True)
    comment = serializers.CharField(allow_blank=True)
    recorded_at = serializers.DateTimeField(allow_null=True)


class AttendanceSheetSerializer(serializers.Serializer):
    seance = SeanceBriefSerializer()
    can_record = serializers.BooleanField(
        help_text="Appel possible (séance commencée, ni annulée ni reportée)."
    )
    correction_requires_reason = serializers.BooleanField(
        help_text="Après le jour de la séance, toute correction exige `reason`."
    )
    entries = SheetEntrySerializer(many=True)


class AttendanceEntryInputSerializer(serializers.Serializer):
    enrollment = serializers.IntegerField()
    status = serializers.ChoiceField(choices=AttendanceStatus.choices)
    comment = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")


class AttendanceInputSerializer(serializers.Serializer):
    entries = AttendanceEntryInputSerializer(many=True, allow_empty=False)
    reason = serializers.CharField(required=False, allow_blank=True, default="")


class AttendanceChangeSerializer(serializers.ModelSerializer):
    author = PersonRefSerializer(read_only=True)

    class Meta:
        model = AttendanceChange
        fields = [
            "id",
            "from_status",
            "to_status",
            "from_comment",
            "to_comment",
            "reason",
            "author",
            "created_at",
        ]
        read_only_fields = fields


class AttendanceRecordSerializer(serializers.ModelSerializer):
    seance = SeanceBriefSerializer(read_only=True)
    recorded_by = PersonRefSerializer(read_only=True)
    changes = AttendanceChangeSerializer(many=True, read_only=True)

    class Meta:
        model = Attendance
        fields = ["id", "seance", "status", "comment", "recorded_by", "recorded_at", "changes"]
        read_only_fields = fields


class StudentAttendanceRecordSerializer(serializers.ModelSerializer):
    """Vue de l'apprenant : statut de chaque séance, sans commentaire interne."""

    seance = SeanceBriefSerializer(read_only=True)
    corrected = serializers.SerializerMethodField()

    class Meta:
        model = Attendance
        fields = ["id", "seance", "status", "corrected"]
        read_only_fields = fields

    def get_corrected(self, attendance) -> bool:
        return bool(attendance.changes.all())


class CountsSerializer(serializers.Serializer):
    present = serializers.IntegerField()
    late = serializers.IntegerField()
    excused = serializers.IntegerField()
    absent = serializers.IntegerField()


class AttendanceHistorySerializer(serializers.Serializer):
    enrollment = serializers.IntegerField()
    student = StudentRefSerializer()
    cohort = CohortRefSerializer(allow_null=True)
    rate = serializers.FloatField(
        allow_null=True,
        help_text="(présent + retard) / (présent + retard + absence non justifiée) ; null si non calculable.",
    )
    counts = CountsSerializer()
    records = AttendanceRecordSerializer(many=True)


class MyAttendanceSerializer(AttendanceHistorySerializer):
    student = None
    records = StudentAttendanceRecordSerializer(many=True)
